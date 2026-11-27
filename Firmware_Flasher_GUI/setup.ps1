# setup.ps1
# Prepares an isolated Python virtual environment for Firmware Flasher GUI
# and installs the required dependencies (PySide6, pyserial).
#
# Safe to re-run: reuses the existing .venv if present and just makes sure
# dependencies are up to date.

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir     = Join-Path $ProjectRoot ".venv"
$VenvPython  = Join-Path $VenvDir "Scripts\python.exe"
$Requirements = Join-Path $ProjectRoot "requirements.txt"

function Write-Step($msg) {
    Write-Host ""
    Write-Host "==> $msg" -ForegroundColor Cyan
}

function Write-Ok($msg) {
    Write-Host "    [OK] $msg" -ForegroundColor Green
}

function Write-Fail($msg) {
    Write-Host "    [FAIL] $msg" -ForegroundColor Red
}

# ---------------------------------------------------------------------------
# 1. Locate a usable Python interpreter (need 3.9+; PySide6 6.7 requires 3.9+)
# ---------------------------------------------------------------------------
Write-Step "Checking for Python"

$MinMajor = 3
$MinMinor = 9

function Get-PythonCandidates {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $candidates += @{ Cmd = "py"; Args = @("-3") }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $candidates += @{ Cmd = "python"; Args = @() }
    }
    return $candidates
}

$PythonCmd  = $null
$PythonArgs = @()

foreach ($candidate in Get-PythonCandidates) {
    try {
        $verOutput = & $candidate.Cmd @($candidate.Args) "--version" 2>&1
        if ($LASTEXITCODE -ne 0) { continue }
        if ($verOutput -match "Python (\d+)\.(\d+)\.(\d+)") {
            $maj = [int]$Matches[1]; $min = [int]$Matches[2]
            if ($maj -gt $MinMajor -or ($maj -eq $MinMajor -and $min -ge $MinMinor)) {
                $PythonCmd  = $candidate.Cmd
                $PythonArgs = $candidate.Args
                Write-Ok "Found $verOutput via '$($candidate.Cmd)'"
                break
            } else {
                Write-Host "    Found $verOutput via '$($candidate.Cmd)' - too old (need $MinMajor.$MinMinor+)" -ForegroundColor Yellow
            }
        }
    } catch {
        continue
    }
}

if (-not $PythonCmd) {
    Write-Fail "No suitable Python ($MinMajor.$MinMinor+) found on this system."
    Write-Host ""
    Write-Host "Install Python from https://www.python.org/downloads/ (check 'Add python.exe to PATH' during install)," -ForegroundColor Yellow
    Write-Host "then re-run this script." -ForegroundColor Yellow
    exit 1
}

# ---------------------------------------------------------------------------
# 2. Create the virtual environment if it doesn't already exist
# ---------------------------------------------------------------------------
Write-Step "Setting up virtual environment (.venv)"

if (Test-Path $VenvPython) {
    Write-Ok "Virtual environment already exists at $VenvDir"
} else {
    & $PythonCmd @PythonArgs "-m" "venv" $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
        Write-Fail "Failed to create virtual environment."
        exit 1
    }
    Write-Ok "Created virtual environment at $VenvDir"
}

# ---------------------------------------------------------------------------
# 3. Upgrade pip and install dependencies from requirements.txt
# ---------------------------------------------------------------------------
Write-Step "Installing dependencies (PySide6, pyserial)"

if (-not (Test-Path $Requirements)) {
    Write-Fail "requirements.txt not found at $Requirements"
    exit 1
}

& $VenvPython "-m" "pip" "install" "--upgrade" "pip" "--quiet"
if ($LASTEXITCODE -ne 0) {
    Write-Fail "Failed to upgrade pip."
    exit 1
}

& $VenvPython "-m" "pip" "install" "-r" $Requirements
if ($LASTEXITCODE -ne 0) {
    Write-Fail "Failed to install dependencies from requirements.txt."
    exit 1
}
Write-Ok "Dependencies installed."

# ---------------------------------------------------------------------------
# 4. Verify the dependencies actually import correctly
# ---------------------------------------------------------------------------
Write-Step "Verifying installation"

$verifyScript = @"
import sys
mods = {'PySide6': 'PySide6.QtWidgets', 'pyserial': 'serial'}
failed = []
for name, mod in mods.items():
    try:
        __import__(mod)
        print(f'    [OK] {name} import successful')
    except Exception as e:
        print(f'    [FAIL] {name} failed to import: {e}')
        failed.append(name)
sys.exit(1 if failed else 0)
"@

$tmpFile = Join-Path $env:TEMP "verify_deps_$([guid]::NewGuid().ToString('N')).py"
Set-Content -Path $tmpFile -Value $verifyScript -Encoding UTF8
try {
    & $VenvPython $tmpFile
    $verifyExit = $LASTEXITCODE
} finally {
    Remove-Item $tmpFile -ErrorAction SilentlyContinue
}

if ($verifyExit -ne 0) {
    Write-Fail "One or more dependencies failed verification."
    exit 1
}

Write-Host ""
Write-Host "Setup complete. Virtual environment ready at: $VenvDir" -ForegroundColor Green
