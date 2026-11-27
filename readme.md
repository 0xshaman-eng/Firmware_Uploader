# STM32 Uploader Tools

This repository contains two tools for resetting and flashing firmware onto the STM32 development board over a serial (COM) port.

## Repository Structure

```text
├── Auto Reset Test Python Scrpt/   # Command-line script for automated reset & firmware upload
└── Firmware_Flasher_GUI/           # Desktop GUI application with automated dependency setup
```

---

## 1. Auto Reset Test Python Script (`Auto Reset Test Python Scrpt`)

A lightweight Python script designed for automated/hands-free firmware updates.

* **How it works:**
  1. Sends a specific trigger data sequence over the COM port to the running board application.
  2. When the board receives this sequence, it automatically triggers a software reset into bootloader mode.
  3. Once the board resets, the script automatically uploads the firmware.

---

## 2. Firmware Flasher GUI (`Firmware_Flasher_GUI`)

A user-friendly graphical desktop application for flashing `.bin` and `.hex` firmware files manually.

* **Automatic Setup:** Includes installation scripts (`install.bat` / `setup.bat`) and a Windows installer (`FirmwareFlasherGUI-Setup.exe`) that automatically set up and download all required dependencies (`PySide6`, `pyserial`).
* **How it works:**
  1. Select your board's **COM port** and browse for your **firmware file** (`.bin` or `.hex`).
  2. Click **Connect**, then press the physical **Reset** button on the board when prompted.
  3. Once connected, click **START PROGRAMMING** to upload the firmware and monitor real-time progress.

> See `Firmware_Flasher_GUI/README.md` for full setup instructions, screenshots, and troubleshooting details.