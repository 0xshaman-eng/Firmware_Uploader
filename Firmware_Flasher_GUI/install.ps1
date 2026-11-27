# install.ps1
# Runs setup.ps1 (creating the virtual environment / installing dependencies
# if needed) and then launches Firmware Flasher GUI from source.

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SetupScript = Join-Path $ProjectRoot "setup.ps1"
$VenvPython  = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$RunScript   = Join-Path $ProjectRoot "run.py"

Write-Host "==> Running setup" -ForegroundColor Cyan
& $SetupScript
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Setup failed - cannot launch the application." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "Virtual environment python.exe not found at $VenvPython" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $RunScript)) {
    Write-Host "run.py not found at $RunScript" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "==> Launching Firmware Flasher GUI" -ForegroundColor Cyan
& $VenvPython $RunScript
exit $LASTEXITCODE
