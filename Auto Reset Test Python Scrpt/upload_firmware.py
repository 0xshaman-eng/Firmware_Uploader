#!/usr/bin/env python3
import argparse
import hashlib
import struct
import sys
import time
import tkinter as tk
from tkinter import filedialog
from pathlib import Path
import serial
import serial.tools.list_ports

# Default target settings
DEFAULT_PORT = "COM7"
DEFAULT_HEX_PATH = r"D:\STM32_USBC_Port\BioTab\Applications\Blue_LED_Blink\STM32CubeIDE\Debug\STM32H750B-DK.hex"
DEFAULT_BAUD = 3686400

# Handshake & memory map constants
DEFAULT_RESET_SEQ = bytes((0x55, 0xAA, 0x1B, 0x00, 0xF0))
BOOTLOADER_SYNC = b"\xAA"
HEX_QSPI_MARKER = ":0200000490006A"
QSPI_BANK1_START = 0x90000000
QSPI_BANK1_END = 0x94000000  # Bank 2 staging starts at 0x94000000

# Protocol constants from Core/Inc/firmware_protocol.h
OPCODE_HEADER = 0x01
OPCODE_DATA = 0x02
OPCODE_FOOTER = 0x03
OPCODE_ACK = 0x0A
OPCODE_NACK = 0x15
OPCODE_DEBUG = 0x0D

DATA_CHUNK_SIZE = 256

ERROR_NAMES = {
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


def stm32_crc32(data: bytes) -> int:
    """
    Matches STM32 hardware CRC-32 peripheral:
    Polynomial: 0x04C11DB7, Init: 0xFFFFFFFF, MSB-first, no reflection, no final XOR.
    """
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                crc = (crc << 1) & 0xFFFFFFFF
    return crc


def select_com_port(default_port: str) -> str:
    """Lists available COM ports and lets the user pick one interactively."""
    ports = sorted(serial.tools.list_ports.comports(), key=lambda p: p.device)
    print("\n--- Available COM Ports ---")
    if ports:
        for idx, p in enumerate(ports, start=1):
            print(f"  [{idx}] {p.device} - {p.description}")
    else:
        print("  (No active COM ports detected)")

    choice = input(
        f"\nSelect port number or type COM name [Enter for {default_port}]: "
    ).strip()

    if not choice:
        return default_port
    if choice.isdigit() and 1 <= int(choice) <= len(ports):
        return ports[int(choice) - 1].device
    if choice.isdigit():
        return f"COM{choice}"
    return choice.upper()


def select_firmware_file(default_path: str) -> Path:
    """Opens a Windows file dialog to pick a .hex or .bin firmware file."""
    initial_file = Path(default_path)
    initial_dir = (
        str(initial_file.parent)
        if initial_file.parent.exists()
        else str(Path.cwd())
    )

    print("\n--- Select Firmware File ---")
    print(f"Default: {default_path}")
    choice = input(
        "Press [Enter] to browse in File Explorer, or type 'd' to use default: "
    ).strip().lower()

    if choice == "d":
        return initial_file

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    selected = filedialog.askopenfilename(
        title="Select STM32 Application Firmware (.hex or .bin)",
        initialdir=initial_dir,
        filetypes=[
            ("Firmware files", "*.hex *.bin"),
            ("Intel HEX files", "*.hex"),
            ("Binary files", "*.bin"),
            ("All files", "*.*"),
        ],
    )
    root.destroy()

    if not selected:
        raise SystemExit("No firmware file selected. Exiting.")
    return Path(selected)


def parse_hex_bytes(hex_str: str) -> bytes:
    cleaned = hex_str.replace("0x", "").replace(",", " ").strip().lower()
    if cleaned in ("", "none", "skip", "off", "null"):
        return b""
    return bytes.fromhex(cleaned)


def trim_hex_from_marker(hex_path: Path, save_trimmed: bool = True) -> list[str]:
    """
    Removes all lines above ':0200000490006A' and keeps ':0200000490006A'
    and everything below it. Optionally saves '<name>_qspi.hex'.
    """
    raw_lines = hex_path.read_text(encoding="utf-8").splitlines(keepends=True)

    marker_idx = None
    for idx, line in enumerate(raw_lines):
        if line.strip().upper() == HEX_QSPI_MARKER:
            marker_idx = idx
            break

    if marker_idx is None:
        raise ValueError(
            f"Marker '{HEX_QSPI_MARKER}' not found in {hex_path}"
        )

    trimmed_lines = raw_lines[marker_idx:]
    print(f"Trimmed {marker_idx} line(s) above {HEX_QSPI_MARKER}.")

    if save_trimmed and marker_idx > 0:
        trimmed_path = hex_path.with_name(f"{hex_path.stem}_qspi.hex")
        trimmed_path.write_text("".join(trimmed_lines), encoding="utf-8")
        print(f"Saved trimmed HEX -> {trimmed_path}")

    return trimmed_lines


def intel_hex_to_qspi_bin(hex_path: Path, save_trimmed: bool = True) -> bytes:
    """
    Trims everything above ':0200000490006A' and converts the remaining
    QSPI Bank 1 records (0x90000000 - 0x93FFFFFF) into a contiguous binary image.
    """
    trimmed_lines = trim_hex_from_marker(hex_path, save_trimmed=save_trimmed)
    memory: dict[int, int] = {}
    upper_addr = 0

    for line_num, raw_line in enumerate(trimmed_lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ValueError(f"Invalid Intel HEX line {line_num}: {line}")

        record = bytes.fromhex(line[1:])
        byte_count = record[0]
        addr_offset = (record[1] << 8) | record[2]
        record_type = record[3]
        data = record[4 : 4 + byte_count]
        checksum = record[4 + byte_count]

        if ((sum(record[:-1]) + checksum) & 0xFF) != 0:
            raise ValueError(f"Checksum mismatch on line {line_num}")

        if record_type == 0x00:  # Data record
            base = upper_addr + addr_offset
            for i, b in enumerate(data):
                abs_addr = base + i
                if QSPI_BANK1_START <= abs_addr < QSPI_BANK1_END:
                    memory[abs_addr] = b
        elif record_type == 0x01:  # End Of File
            break
        elif record_type == 0x02:  # Extended Segment Address
            upper_addr = ((data[0] << 8) | data[1]) << 4
        elif record_type == 0x04:  # Extended Linear Address
            upper_addr = ((data[0] << 8) | data[1]) << 16

    if not memory:
        raise ValueError(
            f"No QSPI data (>= 0x{QSPI_BANK1_START:08X}) found in {hex_path}"
        )

    min_addr = min(memory.keys())
    max_addr = max(memory.keys())
    if min_addr != QSPI_BANK1_START:
        print(
            f"Warning: Lowest QSPI address is 0x{min_addr:08X} "
            f"(expected 0x{QSPI_BANK1_START:08X}). Padding start with 0xFF."
        )

    image_len = (max_addr - QSPI_BANK1_START) + 1
    binary = bytearray(b"\xFF" * image_len)
    for addr, val in memory.items():
        binary[addr - QSPI_BANK1_START] = val

    return bytes(binary)


def load_firmware(fw_path: Path, save_trimmed: bool = True) -> bytes:
    if fw_path.suffix.lower() == ".bin":
        return fw_path.read_bytes()
    return intel_hex_to_qspi_bin(fw_path, save_trimmed=save_trimmed)


def send_reset(port: str, baud: int, reset_seq: bytes, settle_delay: float) -> None:
    if not reset_seq:
        print("Reset sequence skipped.")
        return

    print(f"\nOpening {port} to send reset sequence: {reset_seq.hex(' ').upper()}")
    try:
        with serial.Serial(port, baudrate=baud, timeout=0.2) as ser:
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            ser.write(reset_seq)
            ser.flush()
    except serial.SerialException as exc:
        print(f"Could not open {port} for reset ({exc}). Proceeding to sync...")
        return

    print(f"Reset sent. Waiting {settle_delay:.2f}s for MCU reset / USB re-enumeration...")
    time.sleep(settle_delay)


def sync_bootloader(
    port: str,
    baud: int,
    sync_timeout: float,
    retry_interval: float,
) -> serial.Serial | None:
    deadline = time.monotonic() + sync_timeout
    attempt = 0
    captured = bytearray()

    while time.monotonic() < deadline:
        attempt += 1
        ser = None
        try:
            ser = serial.Serial(port, baudrate=baud, timeout=0.25)
            ser.reset_input_buffer()
            print(f"[Attempt {attempt}] Sending 0xAA on {port}...")
            ser.write(BOOTLOADER_SYNC)
            ser.flush()

            attempt_end = min(deadline, time.monotonic() + 0.6)
            while time.monotonic() < attempt_end:
                chunk = ser.read(256)
                if chunk:
                    captured.extend(chunk)
                    text = captured.decode("utf-8", errors="replace")
                    if "Bootloader Online" in text:
                        print("\nBootloader Online!")
                        print(text.strip())
                        ser.timeout = 0.5
                        return ser
            ser.close()
        except serial.SerialException as exc:
            if ser and ser.is_open:
                ser.close()
            print(f"[Attempt {attempt}] Port not ready yet ({exc}), retrying...")

        time.sleep(retry_interval)

    print("\nTimed out waiting for 'Bootloader Online'.")
    if captured:
        print("Received bytes:", captured.hex(" ").upper())
        print("Received text:", repr(captured.decode("utf-8", errors="replace")))
    return None


def read_exact(ser: serial.Serial, count: int, deadline: float) -> bytes | None:
    buf = bytearray()
    while len(buf) < count and time.monotonic() < deadline:
        chunk = ser.read(count - len(buf))
        if chunk:
            buf.extend(chunk)
    return bytes(buf) if len(buf) == count else None


def wait_for_response(
    ser: serial.Serial,
    expected_opcode: int,
    expected_seq: int = 0,
    timeout: float = 5.0,
) -> bool:
    """
    Reads ACKPacket_t (4B), NACKPacket_t (5B), or OPCODE_DEBUG (1B + null-terminated string).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        first = ser.read(1)
        if not first:
            continue

        code = first[0]
        if code == OPCODE_ACK:
            rest = read_exact(ser, 3, deadline)
            if rest is None:
                print("\nIncomplete ACK packet received.")
                return False
            acked_op, seq_num = struct.unpack("<BH", rest)
            if acked_op != expected_opcode or seq_num != expected_seq:
                print(
                    f"\nUnexpected ACK (got opcode=0x{acked_op:02X}, seq={seq_num}; "
                    f"expected opcode=0x{expected_opcode:02X}, seq={expected_seq})"
                )
                return False
            return True

        elif code == OPCODE_NACK:
            rest = read_exact(ser, 4, deadline)
            if rest is None:
                print("\nIncomplete NACK packet received.")
                return False
            nacked_op, seq_num, err_code = struct.unpack("<BHB", rest)
            err_name = ERROR_NAMES.get(err_code, "UNKNOWN_ERROR")
            print(
                f"\nReceived NACK: opcode=0x{nacked_op:02X}, seq={seq_num}, "
                f"error=0x{err_code:02X} ({err_name})"
            )
            return False

        elif code == OPCODE_DEBUG:
            msg_bytes = bytearray()
            while time.monotonic() < deadline and len(msg_bytes) < 256:
                ch = ser.read(1)
                if not ch:
                    continue
                if ch == b"\x00":
                    break
                msg_bytes.extend(ch)
            msg = msg_bytes.decode("utf-8", errors="replace").strip()
            if msg:
                print(f"\n[BL DEBUG] {msg}")

        else:
            if 32 <= code <= 126:
                print(chr(code), end="", flush=True)

    print(f"\nTimed out waiting for ACK (opcode=0x{expected_opcode:02X}, seq={expected_seq}).")
    return False


def build_header_packet(file_size: int, sha256_digest: bytes) -> bytes:
    body = struct.pack("<BI32s", OPCODE_HEADER, file_size, sha256_digest)
    crc = stm32_crc32(body)
    return body + struct.pack("<I", crc)


def build_data_packet(seq_number: int, chunk: bytes) -> bytes:
    length = len(chunk)
    padded_data = chunk + (b"\xFF" * (DATA_CHUNK_SIZE - length))
    body = struct.pack("<BHH256s", OPCODE_DATA, seq_number, length, padded_data)
    crc = stm32_crc32(body)
    return body + struct.pack("<I", crc)


def build_footer_packet(total_packets: int) -> bytes:
    body = struct.pack("<BHB", OPCODE_FOOTER, total_packets, 0x00)
    crc = stm32_crc32(body)
    return body + struct.pack("<I", crc)


def upload_firmware(ser: serial.Serial, firmware: bytes) -> bool:
    total_size = len(firmware)
    sha256_digest = hashlib.sha256(firmware).digest()
    total_chunks = (total_size + DATA_CHUNK_SIZE - 1) // DATA_CHUNK_SIZE

    print(f"\nImage size : {total_size} bytes ({total_chunks} packets of {DATA_CHUNK_SIZE}B)")
    print(f"SHA-256    : {sha256_digest.hex()}")

    print("Sending header packet (erasing Bank 2 flash, please wait)...")
    ser.write(build_header_packet(total_size, sha256_digest))
    ser.flush()
    if not wait_for_response(ser, OPCODE_HEADER, expected_seq=0, timeout=30.0):
        print("Header packet failed.")
        return False

    for seq in range(total_chunks):
        offset = seq * DATA_CHUNK_SIZE
        chunk = firmware[offset : offset + DATA_CHUNK_SIZE]
        pkt = build_data_packet(seq, chunk)

        for retry in range(3):
            ser.write(pkt)
            ser.flush()
            if wait_for_response(ser, OPCODE_DATA, expected_seq=seq, timeout=5.0):
                break
            print(f"Retrying packet {seq + 1}/{total_chunks} (attempt {retry + 2}/3)...")
        else:
            print(f"\nFailed transferring packet {seq}.")
            return False

        pct = ((seq + 1) * 100) // total_chunks
        print(f"\rUploading: [{seq + 1}/{total_chunks}] {pct}%", end="", flush=True)

    print()

    print("Sending footer packet (verifying SHA-256 and copying Bank 2 -> Bank 1)...")
    ser.write(build_footer_packet(total_chunks))
    ser.flush()
    if not wait_for_response(ser, OPCODE_FOOTER, expected_seq=0, timeout=45.0):
        print("Footer verification or Bank 1 copy failed.")
        return False

    print("Upload complete! Bootloader is resetting into the new application.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Trim HEX at :0200000490006A, auto-reset, sync, and upload firmware."
    )
    parser.add_argument("--port", help="COM port (skips interactive port prompt)")
    parser.add_argument("--hex", help="Path to .hex/.bin file (skips file dialog)")
    parser.add_argument(
        "--no-save-trimmed",
        action="store_true",
        help="Do not save a separate <name>_qspi.hex file when trimming",
    )
    parser.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help=f"Baud rate (default: {DEFAULT_BAUD}; ignored by USB CDC)",
    )
    parser.add_argument(
        "--reset-hex",
        default=DEFAULT_RESET_SEQ.hex(),
        help="Hex reset bytes to send first (default: 55aa1b00f0)",
    )
    parser.add_argument(
        "--reset-delay",
        type=float,
        default=0.8,
        help="Seconds to wait after reset before sending 0xAA (default: 0.8)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="Total seconds to keep trying 0xAA after reset (default: 10.0)",
    )
    parser.add_argument(
        "--retry-interval",
        type=float,
        default=0.15,
        help="Pause between 0xAA attempts in seconds (default: 0.15)",
    )
    args = parser.parse_args()

    port = args.port if args.port else select_com_port(DEFAULT_PORT)
    fw_path = Path(args.hex) if args.hex else select_firmware_file(DEFAULT_HEX_PATH)

    if not fw_path.is_file():
        print(f"Error: Firmware file not found at {fw_path}")
        return 1

    print(f"\nSelected Port : {port}")
    print(f"Selected File : {fw_path}")

    try:
        firmware_bin = load_firmware(fw_path, save_trimmed=not args.no_save_trimmed)
    except Exception as exc:
        print(f"Error loading firmware file: {exc}")
        return 1

    reset_seq = parse_hex_bytes(args.reset_hex)
    send_reset(
        port=port,
        baud=args.baud,
        reset_seq=reset_seq,
        settle_delay=args.reset_delay,
    )

    ser = sync_bootloader(
        port=port,
        baud=args.baud,
        sync_timeout=args.timeout,
        retry_interval=args.retry_interval,
    )
    if ser is None:
        return 1

    try:
        success = upload_firmware(ser, firmware_bin)
        return 0 if success else 1
    finally:
        if ser.is_open:
            ser.close()


if __name__ == "__main__":
    sys.exit(main())