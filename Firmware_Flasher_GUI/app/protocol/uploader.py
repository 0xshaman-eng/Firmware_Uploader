#!/usr/bin/env python3
"""
firmware_uploader.py

Uploads a firmware image (.hex or .bin) to the STM32H7 bootloader over USB CDC
(Virtual COM Port), following the wire protocol defined in firmware_protocol.h /
firmware_protocol.c and implemented in the bootloader's Firmware_Update_Protocol()
state machine.

NOTE: This started as a UART version of this script and was ported to USB CDC.
The wire protocol, packet formats, and CRC are transport-agnostic and unchanged --
only the port-opening logic and sync timing were adjusted for USB CDC. See the
"USB CDC PORTING NOTES" comments below for exactly what changed and why.

Protocol summary
-----------------
Opcodes:
    STARTUP = 0xAA   (host -> device, sync byte to enter update mode)
    HEADER  = 0x01
    DATA    = 0x02
    FOOTER  = 0x03
    ACK     = 0x0A
    NACK    = 0x15
    DEBUG   = 0x0D   (device -> host only)

Packets (all little-endian, no padding -- matches __attribute__((packed))):

    HeaderPacket  (41 bytes): opcode(1) file_size(u32) sha256(32) crc32(u32)
                              CRC32 computed over first 37 bytes.
    DataPacket   (265 bytes): opcode(1) seq_number(u16) length(u16) data(256) crc32(u32)
                              CRC32 computed over first 261 bytes.
    FooterPacket   (8 bytes): opcode(1) total_packets(u16) reserved(1)=0 crc32(u32)
                              CRC32 computed over first 4 bytes.

    ACKPacket   (4 bytes, device->host): opcode(1) acked_opcode(1) seq_number(u16)
    NACKPacket  (5 bytes, device->host): opcode(1) nacked_opcode(1) seq_number(u16) error_code(1)

CRC32 algorithm: CRC-32/MPEG-2 (poly 0x04C11DB7, init 0xFFFFFFFF, no input/output
reflection, no final XOR) -- matches the STM32 hardware CRC peripheral configured
with DefaultPolynomialUse=ENABLE, DefaultInitValueUse=ENABLE, no inversion,
byte input format.

Requirements:
    pip install pyserial

Usage:
    python3 firmware_uploader.py --port COM11 --file app.bin
    python3 firmware_uploader.py --port COM11 --file app.hex --sync-seconds 20

USB CDC PORTING NOTES:
  - --baud is now meaningless (USB CDC has no real baud rate) but kept as a
    harmless no-op argument so existing habits/scripts calling this tool
    don't need to change. pyserial still requires *some* number to open the
    port; the device ignores it entirely.
  - --sync-seconds default raised from 5.0 to 20.0 to match the bootloader's
    widened STARTUP-byte wait window (MASTER_STATE_READY now waits 20s, not
    5s, specifically to give USB enumeration + human reaction time enough
    slack -- a UART connection didn't need this margin, USB does).
  - Port opening now retries until the port becomes available, instead of
    failing immediately if the board hasn't finished USB-enumerating yet.
    This means you can start this script BEFORE or AFTER resetting the
    board -- order no longer matters, removing the old "race the reset"
    timing problem entirely.
"""

import argparse
import hashlib
import struct
import sys
import time

try:
    import serial
except ImportError:
    print("ERROR: pyserial is required. Install it with: pip install pyserial")
    sys.exit(1)

# --------------------------------------------------------------------------
# Protocol constants (from firmware_protocol.h)
# --------------------------------------------------------------------------
OPCODE_STARTUP = 0xAA
OPCODE_HEADER = 0x01
OPCODE_DATA = 0x02
OPCODE_FOOTER = 0x03
OPCODE_ACK = 0x0A
OPCODE_NACK = 0x15
OPCODE_DEBUG = 0x0D

DATA_CHUNK_SIZE = 256

ERROR_CODE_NAMES = {
    0x01: "ERROR_HEADER_UART_RX",
    0x02: "ERROR_HEADER_CRC",
    0x03: "ERROR_HEADER_ERASE",
    0x10: "ERROR_DATA_NOT_READY",
    0x11: "ERROR_DATA_UART_RX",
    0x12: "ERROR_DATA_SEQ_NUM",
    0x13: "ERROR_DATA_CRC",
    0x14: "ERROR_DATA_LENGTH",
    0x15: "ERROR_DATA_FLASH_WRITE",
    0x20: "ERROR_FOOTER_NOT_READY",
    0x21: "ERROR_FOOTER_UART_RX",
    0x22: "ERROR_FOOTER_CRC",
    0x23: "ERROR_FOOTER_PACKET_COUNT",
    0x24: "ERROR_FOOTER_MEM_MAPPED",
    0x25: "ERROR_FOOTER_SHA256",
    0x26: "ERROR_FOOTER_FLASH_WRITE",
    0x27: "ERROR_FOOTER_ERASE",
}

# Default baud rate -- meaningless for USB CDC (kept only because pyserial's
# Serial() constructor requires a value; the device ignores it entirely).
DEFAULT_BAUD = 3686400

# How long to retry opening the port before giving up (covers the time
# between you starting this script and the board finishing USB enumeration).
PORT_OPEN_RETRY_TIMEOUT_S = 60
PORT_OPEN_RETRY_INTERVAL_S = 0.2

# Default STARTUP sync window -- matches the bootloader's widened 20s wait
# (was 5s in the original UART version; USB enumeration + human reaction
# time needs more slack than a UART connection did).
DEFAULT_SYNC_SECONDS = 20.0


# --------------------------------------------------------------------------
# CRC-32/MPEG-2 -- matches the STM32 hardware CRC peripheral configuration
# (poly 0x04C11DB7, init 0xFFFFFFFF, no reflect in/out, no final xor)
# --------------------------------------------------------------------------
def crc32_mpeg2(data: bytes, crc: int = 0xFFFFFFFF) -> int:
    for byte in data:
        crc ^= (byte << 24) & 0xFFFFFFFF
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
    return crc & 0xFFFFFFFF


# --------------------------------------------------------------------------
# Minimal Intel HEX parser (no external dependency required)
# --------------------------------------------------------------------------
def parse_intel_hex(path: str) -> bytes:
    """Parse an Intel HEX file into a flat binary image.

    Handles record types 00 (data), 01 (EOF), 02 (extended segment address),
    04 (extended linear address). Gaps between records are filled with 0xFF
    (typical erased-flash value).
    """
    mem = {}
    extended_addr = 0

    with open(path, "r") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            if not line.startswith(":"):
                raise ValueError(f"Line {lineno}: does not start with ':'")

            raw = bytes.fromhex(line[1:])
            byte_count = raw[0]
            address = (raw[1] << 8) | raw[2]
            record_type = raw[3]
            data = raw[4:4 + byte_count]
            checksum = raw[4 + byte_count]

            calc_checksum = (-(sum(raw[:4 + byte_count]))) & 0xFF
            if calc_checksum != checksum:
                raise ValueError(f"Line {lineno}: checksum mismatch")

            if record_type == 0x00:  # Data
                base = extended_addr + address
                for i, b in enumerate(data):
                    mem[base + i] = b
            elif record_type == 0x01:  # EOF
                break
            elif record_type == 0x02:  # Extended Segment Address
                extended_addr = ((data[0] << 8) | data[1]) << 4
            elif record_type == 0x04:  # Extended Linear Address
                extended_addr = ((data[0] << 8) | data[1]) << 16
            elif record_type in (0x03, 0x05):  # Start segment/linear address
                pass
            else:
                raise ValueError(f"Line {lineno}: unsupported record type {record_type:#x}")

    if not mem:
        raise ValueError("No data records found in HEX file")

    lo = min(mem)
    hi = max(mem)
    image = bytearray([0xFF] * (hi - lo + 1))
    for addr, b in mem.items():
        image[addr - lo] = b

    print(f"Parsed Intel HEX: {len(image)} bytes (address range 0x{lo:08X}-0x{hi:08X})")
    return bytes(image)


def load_firmware(path: str) -> bytes:
    if path.lower().endswith(".hex"):
        return parse_intel_hex(path)
    with open(path, "rb") as f:
        return f.read()


# --------------------------------------------------------------------------
# Uploader
# --------------------------------------------------------------------------
class UploadError(Exception):
    pass


class FirmwareUploader:
    def __init__(self, port: str, baud: int = DEFAULT_BAUD, timeout: float = 5.0,
                 retries: int = 5, verbose: bool = True):
        self.retries = retries
        self.verbose = verbose
        self.ser = self._open_port_with_retry(port, baud, timeout)
        # Give the port a moment to settle
        time.sleep(0.2)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

    def _open_port_with_retry(self, port: str, baud: int, timeout: float) -> "serial.Serial":
        """Retries opening the port until it succeeds, instead of failing
        immediately. USB CDC ports only exist once the board has finished
        enumerating -- if you haven't reset the board yet, or it's mid
        re-enumeration, a plain serial.Serial() call would throw right away.
        This lets you run the script first, then reset the board at your
        own pace."""
        print(f"Waiting for {port} to become available "
              f"(reset the board now if you haven't)...")
        start = time.time()
        while time.time() - start < PORT_OPEN_RETRY_TIMEOUT_S:
            try:
                ser = serial.Serial(port, baudrate=baud, timeout=timeout)
                print(f"{port} opened successfully.")
                return ser
            except serial.SerialException:
                time.sleep(PORT_OPEN_RETRY_INTERVAL_S)
        raise UploadError(
            f"Timed out waiting for {port} to become available. "
            f"Is the board plugged in via CN13 and powered/reset?"
        )

    def close(self):
        self.ser.close()

    def log(self, msg: str):
        if self.verbose:
            print(msg)

    # ---- low level -----------------------------------------------------
    def _read_exact(self, n: int) -> bytes:
        data = self.ser.read(n)
        if len(data) != n:
            raise UploadError(f"Timed out waiting for {n} bytes (got {len(data)})")
        return data

    def _read_reply(self):
        """Read one reply from the device: ACK, NACK, or DEBUG.

        Returns a tuple: ("ACK", acked_opcode, seq_number)
                       or ("NACK", nacked_opcode, seq_number, error_code)
                       or ("DEBUG", message_string)
        """
        opcode_b = self.ser.read(1)
        if len(opcode_b) != 1:
            raise UploadError("Timed out waiting for device reply")
        opcode = opcode_b[0]

        if opcode == OPCODE_ACK:
            rest = self._read_exact(3)
            acked_opcode, seq_number = struct.unpack("<BH", rest)
            return ("ACK", acked_opcode, seq_number)

        if opcode == OPCODE_NACK:
            rest = self._read_exact(4)
            nacked_opcode, seq_number, error_code = struct.unpack("<BHB", rest)
            return ("NACK", nacked_opcode, seq_number, error_code)

        if opcode == OPCODE_DEBUG:
            chars = bytearray()
            while True:
                b = self.ser.read(1)
                if len(b) != 1:
                    raise UploadError("Timed out reading DEBUG message")
                if b[0] == 0x00:
                    break
                chars.append(b[0])
            msg = chars.decode(errors="replace")
            self.log(f"[DEVICE DEBUG] {msg}")
            return ("DEBUG", msg)

        raise UploadError(f"Unexpected opcode 0x{opcode:02X} from device")

    def _wait_for_ack(self, expected_acked_opcode: int, expected_seq: int = 0):
        """Reads replies until ACK/NACK for the given opcode arrives.
        DEBUG messages are logged and skipped. Raises UploadError on NACK
        or on any other unexpected condition."""
        while True:
            reply = self._read_reply()
            if reply[0] == "DEBUG":
                continue
            if reply[0] == "ACK":
                _, acked_opcode, seq_number = reply
                if acked_opcode != expected_acked_opcode or seq_number != expected_seq:
                    raise UploadError(
                        f"Unexpected ACK (opcode=0x{acked_opcode:02X} seq={seq_number}), "
                        f"expected opcode=0x{expected_acked_opcode:02X} seq={expected_seq}"
                    )
                return
            if reply[0] == "NACK":
                _, nacked_opcode, seq_number, error_code = reply
                error_name = ERROR_CODE_NAMES.get(error_code, f"0x{error_code:02X}")
                raise UploadError(
                    f"Device NACK'd opcode=0x{nacked_opcode:02X} seq={seq_number} "
                    f"error={error_name}"
                )

    # ---- sync ------------------------------------------------------------
    def sync(self, attempt_seconds: float = DEFAULT_SYNC_SECONDS) -> bool:
        """Send the STARTUP byte and wait for the "Bootloader Online" banner.
        The device only listens for this during a 20s window right after
        boot (widened from the original UART version's 5s -- USB enumeration
        plus human reaction time needs more slack), so this repeatedly sends
        0xAA while listening for the text reply."""
        self.log("Syncing with bootloader (sending STARTUP byte)...")
        deadline = time.time() + attempt_seconds
        self.ser.timeout = 0.2
        banner = bytearray()
        while time.time() < deadline:
            self.ser.write(bytes([OPCODE_STARTUP]))
            chunk = self.ser.read(256)
            if chunk:
                banner.extend(chunk)
                if b"Bootloader Online" in banner:
                    self.log(banner.decode(errors="replace").strip())
                    return True
        return False

    # ---- packet senders ---------------------------------------------------
    def send_header(self, file_size: int, sha256_hash: bytes):
        body = struct.pack("<BI32s", OPCODE_HEADER, file_size, sha256_hash)
        crc = crc32_mpeg2(body)
        packet = body + struct.pack("<I", crc)
        assert len(packet) == 41

        for attempt in range(1, self.retries + 1):
            self.log(f"Sending HEADER (size={file_size}, attempt {attempt})...")
            self.ser.reset_input_buffer()
            self.ser.timeout = 30.0  # device may erase many sectors before ACKing
            self.ser.write(packet)
            try:
                self._wait_for_ack(OPCODE_HEADER, 0)
                self.log("HEADER acknowledged.")
                return
            except UploadError as e:
                self.log(f"HEADER failed: {e}")
                if attempt == self.retries:
                    raise

    def send_data_chunk(self, seq_number: int, chunk: bytes):
        length = len(chunk)
        padded = chunk + b"\x00" * (DATA_CHUNK_SIZE - length)
        body = struct.pack("<BHH256s", OPCODE_DATA, seq_number, length, padded)
        crc = crc32_mpeg2(body)
        packet = body + struct.pack("<I", crc)
        assert len(packet) == 265

        for attempt in range(1, self.retries + 1):
            self.ser.reset_input_buffer()
            self.ser.timeout = 5.0
            self.ser.write(packet)
            try:
                self._wait_for_ack(OPCODE_DATA, seq_number)
                return
            except UploadError as e:
                self.log(f"DATA seq={seq_number} failed (attempt {attempt}): {e}")
                if attempt == self.retries:
                    raise

    def send_footer(self, total_packets: int):
        body = struct.pack("<BHB", OPCODE_FOOTER, total_packets, 0)
        crc = crc32_mpeg2(body)
        packet = body + struct.pack("<I", crc)
        assert len(packet) == 8

        for attempt in range(1, self.retries + 1):
            self.log(f"Sending FOOTER (total_packets={total_packets}, attempt {attempt})...")
            self.ser.reset_input_buffer()
            self.ser.timeout = 60.0  # device SHA-256-verifies the whole image before ACKing
            self.ser.write(packet)
            try:
                self._wait_for_ack(OPCODE_FOOTER, 0)
                self.log("FOOTER acknowledged -- firmware verified by device.")
                return
            except UploadError as e:
                self.log(f"FOOTER failed: {e}")
                if attempt == self.retries:
                    raise

    # ---- full upload -------------------------------------------------------
    def upload(self, firmware: bytes, do_sync: bool = True):
        if do_sync:
            if not self.sync():
                raise UploadError(
                    "Did not receive 'Bootloader Online' banner. "
                    "Reset the board and retry within its sync window."
                )

        file_size = len(firmware)
        sha256_hash = hashlib.sha256(firmware).digest()

        self.send_header(file_size, sha256_hash)

        total_packets = (file_size + DATA_CHUNK_SIZE - 1) // DATA_CHUNK_SIZE
        for seq in range(total_packets):
            start = seq * DATA_CHUNK_SIZE
            end = min(start + DATA_CHUNK_SIZE, file_size)
            chunk = firmware[start:end]
            self.send_data_chunk(seq, chunk)
            if self.verbose:
                pct = (end / file_size) * 100
                print(f"\r  Uploaded {end}/{file_size} bytes ({pct:5.1f}%)", end="", flush=True)
        if self.verbose:
            print()

        self.send_footer(total_packets)
        self.log("Firmware update complete. Device will reset and boot the new image.")


# --------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Upload firmware to STM32H7 bootloader over USB CDC")
    parser.add_argument("--port", required=True, help="Serial port, e.g. /dev/ttyUSB0 or COM5")
    parser.add_argument("--file", required=True, help="Firmware file (.hex or .bin)")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD,
                         help="Ignored for USB CDC (kept for compatibility with the old "
                              "UART invocation); pyserial requires some value to open the port")
    parser.add_argument("--retries", type=int, default=5, help="Retries per packet on NACK/timeout")
    parser.add_argument("--sync-seconds", type=float, default=DEFAULT_SYNC_SECONDS,
                         help=f"How long to keep sending the STARTUP byte while syncing "
                              f"(default: {DEFAULT_SYNC_SECONDS}, matches the bootloader's "
                              f"widened wait window)")
    parser.add_argument("--no-sync", action="store_true",
                         help="Skip the STARTUP sync handshake (device already in update mode)")
    args = parser.parse_args()

    firmware = load_firmware(args.file)
    print(f"Firmware image: {len(firmware)} bytes, SHA-256={hashlib.sha256(firmware).hexdigest()}")

    uploader = FirmwareUploader(args.port, baud=args.baud, retries=args.retries)
    try:
        if not args.no_sync:
            if not uploader.sync(attempt_seconds=args.sync_seconds):
                raise UploadError(
                    "Did not receive 'Bootloader Online' banner. "
                    "Reset the board and retry within its sync window."
                )
            uploader.upload(firmware, do_sync=False)
        else:
            uploader.upload(firmware, do_sync=False)
    except UploadError as e:
        print(f"\nUPLOAD FAILED: {e}")
        sys.exit(1)
    finally:
        uploader.close()


if __name__ == "__main__":
    main()
