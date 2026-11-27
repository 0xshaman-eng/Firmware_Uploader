# BioTab Firmware Uploader (`upload_firmware.py`)

Host-side Python utility for preparing and uploading STM32H750B application firmware to the **BioTab Bootloader** over **USB-C (CDC Virtual COM Port)** or **BLE / UART (USART3)**.

## Overview

`upload_firmware.py` automates the end-to-end firmware update workflow from your PC:

1. **Trims Intel HEX Files (`:0200000490006A`):** Automatically strips internal flash records above `:0200000490006A` (`0x08000000` bootloader region), keeps everything from `:0200000490006A` (`0x90000000` external QSPI Bank 1) onward, and saves a clean `<filename>_qspi.hex` copy.
2. **Auto-Resets the Application:** Sends the 5-byte trigger sequence (`55 AA 1B 00 F0`) over the selected COM port to reboot the running application into bootloader mode.
3. **Syncs with the Bootloader:** Waits for USB re-enumeration, sends the `0xAA` sync byte, and verifies the `Bootloader Online` response.
4. **Transfers & Verifies Firmware:** Streams 256-byte data packets with STM32 hardware-matched CRC-32 (`0x04C11DB7`) and full-image SHA-256 verification.

## Prerequisites & Installation

* **Python:** 3.10 or newer (includes `tkinter` on Windows for the File Explorer picker)
* **Serial Library:** `pyserial`

Install `pyserial` from PowerShell or Command Prompt:

```powershell
pip install pyserial
```

## Exact Commands to Run

### 1. Interactive Mode (Recommended)

Run the script with no arguments to pick an active COM port from a detected list and browse for your `.hex` or `.bin` firmware file in File Explorer:

```powershell
python upload_firmware.py
```

### 2. Direct One-Line Upload (No Prompts)

Pass `--port` and `--hex` directly to skip the interactive menus:

```powershell
python upload_firmware.py --port COM7 --hex "D:\STM32_USBC_Port\BioTab\Applications\Blue_LED_Blink\STM32CubeIDE\Debug\STM32H750B-DK.hex"
```

### 3. Upload Without Saving an Extra `_qspi.hex` File

Add `--no-save-trimmed` to trim the `.hex` in memory without creating a separate `<filename>_qspi.hex` file on disk:

```powershell
python upload_firmware.py --port COM7 --hex "D:\STM32_USBC_Port\BioTab\Applications\Blue_LED_Blink\STM32CubeIDE\Debug\STM32H750B-DK.hex" --no-save-trimmed
```

### 4. Upload After a Manual Power Cycle (Skip Auto-Reset)

If the board is already sitting in the bootloader's power-up listen window, skip sending the `55 AA 1B 00 F0` application reset sequence:

```powershell
python upload_firmware.py --port COM7 --hex "D:\STM32_USBC_Port\BioTab\Applications\Blue_LED_Blink\STM32CubeIDE\Debug\STM32H750B-DK.hex" --reset-hex none
```

## Screenshots & Walkthrough

> **Note:** Save your screenshots inside a `docs/images/` folder in this repository using the filenames below (or update the image links to match your filenames).

### Step 1: COM Port & Firmware File Selection

Running `python upload_firmware.py` scans available COM ports and prompts you to select a port and browse for your `.hex` or `.bin` file:

![COM Port and Firmware File Selection](docs/images/step1_select_port_and_file.png)

### Step 2: HEX Trimming, Auto-Reset & Upload Progress

The script trims everything above `:0200000490006A`, resets the MCU, syncs with `Bootloader Online`, erases Bank 2, and transfers all 256-byte packets with live progress:

![HEX Trimming and Firmware Upload Progress](docs/images/step2_upload_complete.png)

## Command-Line Options

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--port` | Interactive menu (`COM7`) | Target serial/USB CDC port (e.g., `COM7`, `/dev/ttyACM0`). |
| `--hex` | File Explorer dialog | Path to input `.hex` or `.bin` firmware file. |
| `--no-save-trimmed` | Off (saves `_qspi.hex`) | Do not write a separate `<name>_qspi.hex` copy to disk when trimming. |
| `--baud` | `3686400` | UART baud rate for BLE/USART3 links (ignored by USB CDC). |
| `--reset-hex` | `55aa1b00f0` | Hex reset bytes sent to trigger the running application to reboot into the bootloader. Set to `none` to skip. |
| `--reset-delay` | `0.8` | Seconds to wait after sending the reset trigger for MCU reboot and USB re-enumeration. |
| `--timeout` | `10.0` | Maximum seconds to keep retrying the `0xAA` sync handshake after reset. |
| `--retry-interval` | `0.15` | Pause in seconds between `0xAA` sync attempts. |

## How the Script Works Under the Hood

1. **Intel HEX Trimming (`:0200000490006A`):**
   * Searches the `.hex` file for `:0200000490006A` (the Intel HEX Extended Linear Address record for `0x90000000`).
   * Discards all lines above `:0200000490006A` (internal flash `0x08000000` records) and retains `:0200000490006A` plus all lines beneath it.
   * Extracts contiguous bytes strictly within `0x90000000`–`0x93FFFFFF` (QSPI Bank 1) so Bank 2 (`0x94000000`) and bootloader config sectors (`0x97FFE000`–`0x97FFF000`) are never touched.
2. **Packet Framing & Checksums:**
   * **Header Packet (`0x01`, 41 bytes):** `[Opcode (1B) | FileSize (4B) | SHA-256 (32B) | CRC-32 (4B)]`
   * **Data Packet (`0x02`, 265 bytes):** `[Opcode (1B) | SeqNum (2B) | Length (2B) | Data (256B, 0xFF-padded) | CRC-32 (4B)]`
   * **Footer Packet (`0x03`, 8 bytes):** `[Opcode (1B) | TotalPackets (2B) | Reserved (1B) | CRC-32 (4B)]`
   * **CRC-32 Algorithm:** Matches the STM32 hardware CRC peripheral (`poly = 0x04C11DB7`, `init = 0xFFFFFFFF`, MSB-first, no reflection, no final XOR).

## Troubleshooting

* **`Marker ':0200000490006A' not found`:** Confirm your `.hex` file was compiled for external QSPI starting at `0x90000000`.
* **Timed out waiting for `Bootloader Online`:** Close any serial monitors (PuTTY, Tera Term, STM32CubeIDE console) holding `COM7`, or power-cycle the board and run with `--reset-hex none`.
* **NACK error received:** The script prints the exact bootloader error code and name (such as `ERROR_HEADER_CRC`, `ERROR_DATA_CRC`, or `ERROR_FOOTER_SHA256`) and retries failed data packets up to 3 times automatically.