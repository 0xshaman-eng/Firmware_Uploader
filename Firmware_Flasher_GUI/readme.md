# Firmware Flasher GUI

A Windows desktop application built with Python (`PySide6` and `pyserial`) for flashing `.bin` and `.hex` firmware files onto a USB development board over a serial (COM) port.

![Firmware Flasher GUI Overview](docs/media/app-overview.png)
*Main application window showing port selection, firmware loader, chunk progress table, and live console.*

## Features

* **Guided Serial Connection:** Automatically waits for the board to enumerate over a COM port after a hardware reset (supporting up to a ~60-second enumeration window).
* **Firmware File Management:** Supports both `.bin` and `.hex` formats and remembers previously flashed files in a quick-select dropdown.
* **Real-Time Progress Tracking:** Displays granular upload status across a chunk table, a top-level progress bar, and a live diagnostic log console.
* **Safe Disconnect Handling:** Allows disconnecting at any time; if triggered mid-flash, the tool finishes the active chunk cleanly before halting.
* **Zero-Dependency End-User Installer:** Ships as a standalone Windows executable (`FirmwareFlasherGUI-Setup.exe`) with Python and all libraries bundled.

## System Requirements

* **End Users (Installer):** Windows 10 or Windows 11 (x64) and a USB-C connection to the target development board. No Python installation required.
* **Developers (Source):** Windows with Python 3.9 or higher added to `PATH`.

## Installation (End Users)

1. Run `installer_output\FirmwareFlasherGUI-Setup.exe`.
2. Follow the setup wizard, optionally check the Desktop shortcut box, and click **Install**.
3. The application launches automatically upon completion and can be reopened later from the Start Menu or Desktop shortcut.

> **Uninstalling:** Use Windows **Add/Remove Programs** (search for *Firmware Flasher GUI*) or select **Uninstall Firmware Flasher GUI** in the Start Menu.

## How to Use

1. **Connect Hardware:** Plug the development board into your PC via USB-C (using CN13/CN14 or the ST-Link port, depending on your board revision).
2. **Launch the App:** Open **Firmware Flasher GUI**.
3. **Select COM Port:** Choose your board's COM port from the top dropdown. Click the **⟳** refresh button next to the dropdown if the port does not appear immediately.
4. **Select Firmware:** Click **Browse** to load a `.bin` or `.hex` file, or pick a previously used file from the history dropdown.
5. **Connect to Board:** Click **Connect**. The bottom log console will display:
   > `Waiting for COMx (reset the board now if you haven't)...`

   Press the physical **Reset** button on your board. Enumeration may take up to 60 seconds; once ready, the log will confirm `opened successfully`.
6. **Flash Firmware:** Click **START PROGRAMMING** once enabled. Monitor the chunk table, progress bar, and console output until completion.
7. **Verify or Retry:** When finished, the console reports either success or a specific error message. If an error occurs, reset the board and click **Connect** to try again.

## Troubleshooting

| Issue | Resolution |
| :--- | :--- |
| **COM port is missing** | Verify the USB cable and board power, then click the **⟳** refresh button next to the port selector. |
| **Stuck on *"Waiting for COM…"* ** | Press the board's reset button and allow up to 60 seconds for USB enumeration. If it still hangs, unplug and reconnect the board. |
| **Upload fails mid-transfer** | Leave the board plugged in, press the board's reset button, and restart the connection and upload process from Step 5. |

## Developer Setup & Build Guide

### Running from Source

The repository includes automated PowerShell and batch scripts that manage a local `.venv` virtual environment and install `PySide6` and `pyserial`:

* **Setup & Launch (`install.bat`):** Double-click `install.bat` (which invokes `install.ps1` with execution policy bypassed for that session). On first run, it creates `.venv`, installs dependencies, and launches `run.py`. Subsequent runs reuse `.venv` and start immediately.
* **Environment Setup Only (`setup.bat`):** Double-click `setup.bat` (invoking `setup.ps1`) to create or update `.venv` and verify imports without launching the GUI.

### Project Structure

```text
├── run.py                      # Application entry point (initializes QApplication & MainWindow)
├── requirements.txt            # Python dependencies (PySide6>=6.7, pyserial>=3.5)
├── install.bat / install.ps1   # One-click environment setup + GUI launcher
├── setup.bat / setup.ps1       # Isolated .venv creation & dependency verification script
├── FirmwareFlasherGUI.spec     # PyInstaller build configuration
├── installer.iss               # Inno Setup script for generating the Windows installer
├── docs/
│   └── media/
│       └── app-overview.png    # Main window screenshot for README.md
└── app/
    └── resources/              # Application icons (icon.png, icon.ico) and UI assets
```

### Rebuilding the Windows Installer

1. **Bundle the executable with PyInstaller:**
   ```powershell
   pyinstaller FirmwareFlasherGUI.spec
   ```
   This packages `run.py` and `app/resources` into a standalone executable inside `dist\`.

2. **Compile the installer with Inno Setup:**
   ```powershell
   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
   ```
   This generates the final distributable setup wizard at `installer_output\FirmwareFlasherGUI-Setup.exe`.