param(
    [switch]$SkipFrontend,
    [switch]$SkipBinaries,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$DesktopDir = Join-Path $RepoRoot "desktop"
$DesktopVenv = Join-Path $DesktopDir ".venv"
$PythonExe = Join-Path $DesktopVenv "Scripts\python.exe"
$PyInstallerExe = Join-Path $DesktopVenv "Scripts\pyinstaller.exe"

# 1. Build React Frontend SPA
if (-not $SkipFrontend) {
    Write-Host "[MiniMote] 1/5 Building frontend SPA..."
    Push-Location (Join-Path $RepoRoot "frontend")
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Frontend build failed." }
    Pop-Location
}

# 2. Ensure isolated Python 3.12 desktop build venv
if (-not (Test-Path $PythonExe)) {
    Write-Host "[MiniMote] 2/5 Creating Python 3.12 desktop venv..."
    uv venv $DesktopVenv --python 3.12
    if ($LASTEXITCODE -ne 0) { throw "Failed to create desktop venv." }
    uv pip install --python $PythonExe -r (Join-Path $DesktopDir "requirements-desktop.txt")
    if ($LASTEXITCODE -ne 0) { throw "Failed to install desktop dependencies." }
} else {
    Write-Host "[MiniMote] 2/5 Desktop venv already ready."
}

# 3. Generate Warm Espresso .ico & tray PNG
Write-Host "[MiniMote] 3/5 Generating app icon..."
& $PythonExe (Join-Path $DesktopDir "assets\generate_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }

# 4. Fetch Vulkan llama.cpp, whisper.cpp, and ffmpeg binaries
if (-not $SkipBinaries) {
    Write-Host "[MiniMote] 4/5 Fetching native Vulkan AI binaries..."
    & (Join-Path $DesktopDir "scripts\fetch_binaries.ps1")
}

# 5. Bundle standalone .exe with PyInstaller
Write-Host "[MiniMote] 5/5 Packaging dist\MiniMote\MiniMote.exe ..."
Push-Location $RepoRoot
& $PyInstallerExe --noconfirm --clean (Join-Path $DesktopDir "minimote.spec")
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "PyInstaller packaging failed." }
Pop-Location

$ExePath = Join-Path $RepoRoot "dist\MiniMote\MiniMote.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found at $ExePath"
}
Write-Host "[MiniMote] Built executable: $ExePath"

# 6. Compile Inno Setup installer (MiniMote-Setup.exe)
if (-not $SkipInstaller) {
    $Iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $Iscc) {
        $Candidates = @(
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        $Iscc = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $Iscc) {
        Write-Warning "Inno Setup 6 (ISCC.exe) not found. Install with: winget install JRSoftware.InnoSetup"
    } else {
        Write-Host "[MiniMote] Compiling installer with $Iscc ..."
        & $Iscc (Join-Path $DesktopDir "installer\minimote.iss")
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed." }
        $SetupExe = Join-Path $RepoRoot "dist\installer\MiniMote-Setup.exe"
        Write-Host "[MiniMote] Installer ready: $SetupExe"
    }
}
