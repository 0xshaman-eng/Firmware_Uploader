; Inno Setup script for Firmware Flasher GUI
; Builds a single distributable installer .exe that:
;   - copies the pre-built, self-contained app (from dist\) to Program Files
;   - creates Start Menu + optional Desktop shortcuts
;   - registers an uninstaller in Add/Remove Programs
;
; Build with:  ISCC.exe installer.iss
; Output:      installer_output\FirmwareFlasherGUI-Setup.exe

#define MyAppName "Firmware Flasher GUI"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "USB DEV BOARD"
#define MyAppExeName "Firmware Flasher GUI.exe"

[Setup]
AppId={{8F2B6C1E-4B2A-4B7B-9F0D-6B9C2B7D5A31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=installer_output
OutputBaseFilename=FirmwareFlasherGUI-Setup
SetupIconFile=app\resources\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
