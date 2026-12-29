$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$BinRoot = Join-Path $RepoRoot "desktop\bin"
$LlamaDir = Join-Path $BinRoot "llama"
$WhisperDir = Join-Path $BinRoot "whisper"
$FfmpegDir = Join-Path $BinRoot "ffmpeg"
$TempDir = Join-Path $RepoRoot "desktop\.tmp_binaries"

New-Item -ItemType Directory -Force -Path $LlamaDir, $WhisperDir, $FfmpegDir, $TempDir | Out-Null

$Headers = @{
    "User-Agent" = "MiniMote-Desktop-Builder/1.0"
    "Accept"     = "application/vnd.github+json"
}

function Download-And-ExtractZip {
    param(
        [string]$Url,
        [string]$ZipPath,
        [string]$DestDir
    )
    Write-Host "[MiniMote] Downloading $Url ..."
    Invoke-WebRequest -Uri $Url -OutFile $ZipPath -Headers $Headers -UseBasicParsing
    $ExtractTmp = "$ZipPath.extract"
    if (Test-Path $ExtractTmp) { Remove-Item -Recurse -Force $ExtractTmp }
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractTmp -Force

    # Copy all exe/dll files into DestDir (flattening nested Release/bin folders)
    Get-ChildItem -Path $ExtractTmp -Recurse -File | Where-Object {
        $_.Extension -in ".exe", ".dll"
    } | ForEach-Object {
        Copy-Item -Path $_.FullName -Destination (Join-Path $DestDir $_.Name) -Force
    }
    Remove-Item -Recurse -Force $ExtractTmp
}

# 1. llama.cpp (Windows x64 Vulkan) — scan recent releases because latest tag may lack binaries
$LlamaExe = Join-Path $LlamaDir "llama-server.exe"
if (-not (Test-Path $LlamaExe)) {
    Write-Host "[MiniMote] Querying recent ggml-org/llama.cpp releases..."
    $LlamaRels = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10" -Headers $Headers
    $LlamaAsset = $null
    foreach ($rel in $LlamaRels) {
        $LlamaAsset = $rel.assets | Where-Object { $_.name -match "win-vulkan-x64\.zip$" } | Select-Object -First 1
        if ($LlamaAsset) { break }
    }
    if (-not $LlamaAsset) {
        foreach ($rel in $LlamaRels) {
            $LlamaAsset = $rel.assets | Where-Object { $_.name -match "win-cpu-x64\.zip$" } | Select-Object -First 1
            if ($LlamaAsset) { break }
        }
        Write-Warning "Vulkan llama.cpp asset not found; falling back to $($LlamaAsset.name)"
    }
    if (-not $LlamaAsset) {
        throw "Could not find Windows x64 llama.cpp release asset."
    }
    $LlamaZip = Join-Path $TempDir $LlamaAsset.name
    Download-And-ExtractZip -Url $LlamaAsset.browser_download_url -ZipPath $LlamaZip -DestDir $LlamaDir
    Get-ChildItem -Path $LlamaDir -Filter "*.exe" | Where-Object { $_.Name -ne "llama-server.exe" } | Remove-Item -Force
    Write-Host "[MiniMote] Extracted llama.cpp ($($LlamaAsset.name)) -> $LlamaDir"
} else {
    Write-Host "[MiniMote] llama-server.exe already present."
}

# 2. whisper.cpp (Windows x64 — prefer real Vulkan GPU binary from jerryshell/whisper.cpp-windows-vulkan-bin, fallback to official BLAS/CPU)
$WhisperExe = Join-Path $WhisperDir "whisper-cli.exe"
$WhisperServerExe = Join-Path $WhisperDir "whisper-server.exe"
$WhisperVkDll = Join-Path $WhisperDir "ggml-vulkan.dll"
if (-not (Test-Path $WhisperExe) -or -not (Test-Path $WhisperServerExe) -or -not (Test-Path $WhisperVkDll)) {
    $WhisperDownloaded = $false
    try {
        Write-Host "[MiniMote] Querying jerryshell/whisper.cpp-windows-vulkan-bin latest release..."
        $VkRel = Invoke-RestMethod -Uri "https://api.github.com/repos/jerryshell/whisper.cpp-windows-vulkan-bin/releases/latest" -Headers $Headers
        $VkAsset = $VkRel.assets | Where-Object { $_.name -match "\.zip$" } | Select-Object -First 1
        if ($VkAsset) {
            if (Test-Path $WhisperDir) { Remove-Item -Recurse -Force $WhisperDir }
            New-Item -ItemType Directory -Force -Path $WhisperDir | Out-Null
            $WhisperZip = Join-Path $TempDir $VkAsset.name
            Download-And-ExtractZip -Url $VkAsset.browser_download_url -ZipPath $WhisperZip -DestDir $WhisperDir
            Get-ChildItem -Path $WhisperDir -Filter "*.exe" | Where-Object { $_.Name -notin @("whisper-cli.exe", "whisper-server.exe") } | Remove-Item -Force
            Write-Host "[MiniMote] Extracted Vulkan whisper.cpp ($($VkAsset.name)) -> $WhisperDir"
            $WhisperDownloaded = (Test-Path $WhisperExe)
        }
    } catch {
        Write-Warning "Vulkan whisper.cpp download failed ($($_.Exception.Message)); falling back to official ggml-org/whisper.cpp..."
    }

    if (-not $WhisperDownloaded) {
        Write-Host "[MiniMote] Querying recent ggml-org/whisper.cpp releases..."
        $WhisperRels = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=10" -Headers $Headers
        $WhisperAsset = $null
        foreach ($rel in $WhisperRels) {
            $WhisperAsset = $rel.assets | Where-Object {
                $_.name -match "vulkan.*x64\.zip$"
            } | Select-Object -First 1
            if ($WhisperAsset) { break }
        }
        if (-not $WhisperAsset) {
            foreach ($rel in $WhisperRels) {
                $WhisperAsset = $rel.assets | Where-Object {
                    $_.name -match "whisper-blas-bin-x64\.zip$" -or $_.name -match "whisper-bin-x64\.zip$"
                } | Sort-Object {
                    if ($_.name -match "blas") { 0 } else { 1 }
                } | Select-Object -First 1
                if ($WhisperAsset) { break }
            }
        }
        if (-not $WhisperAsset) {
            throw "Could not find Windows x64 whisper.cpp release asset."
        }
        $WhisperZip = Join-Path $TempDir $WhisperAsset.name
        Download-And-ExtractZip -Url $WhisperAsset.browser_download_url -ZipPath $WhisperZip -DestDir $WhisperDir
        Get-ChildItem -Path $WhisperDir -Filter "*.exe" | Where-Object { $_.Name -notin @("whisper-cli.exe", "whisper-server.exe") } | Remove-Item -Force
        Write-Host "[MiniMote] Extracted whisper.cpp ($($WhisperAsset.name)) -> $WhisperDir"
    }
} else {
    Write-Host "[MiniMote] Vulkan whisper-cli.exe + whisper-server.exe + ggml-vulkan.dll already present."
}

# 3. ffmpeg.exe (copy from local install if available)
$FfmpegDest = Join-Path $FfmpegDir "ffmpeg.exe"
if (-not (Test-Path $FfmpegDest)) {
    $LocalFf = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($LocalFf -and (Test-Path $LocalFf.Source)) {
        Write-Host "[MiniMote] Copying ffmpeg.exe from $($LocalFf.Source) ..."
        Copy-Item -Path $LocalFf.Source -Destination $FfmpegDest -Force
    } else {
        Write-Warning "ffmpeg.exe not found on PATH; downloading essentials build..."
        $FfZip = Join-Path $TempDir "ffmpeg-release-essentials.zip"
        Download-And-ExtractZip -Url "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -ZipPath $FfZip -DestDir $FfmpegDir
    }
} else {
    Write-Host "[MiniMote] ffmpeg.exe already present."
}

# Clean temp zips
if (Test-Path $TempDir) {
    Remove-Item -Recurse -Force $TempDir
}

# Verify binaries (redirect stderr via cmd so PowerShell doesn't treat help text as fatal)
Write-Host ""
Write-Host "[MiniMote] Verifying bundled binaries..."
Write-Host "--- llama-server --list-devices ---"
cmd /c "`"$LlamaExe`" --list-devices 2>&1" | Select-Object -First 20
Write-Host "--- whisper-cli --help ---"
if (Test-Path $WhisperExe) {
    cmd /c "`"$WhisperExe`" --help 2>&1" | Select-Object -First 5
} elseif (Test-Path (Join-Path $WhisperDir "main.exe")) {
    cmd /c "`"$(Join-Path $WhisperDir 'main.exe')`" --help 2>&1" | Select-Object -First 5
}
Write-Host "--- ffmpeg -version ---"
cmd /c "`"$FfmpegDest`" -version 2>&1" | Select-Object -First 1
Write-Host "[MiniMote] Done."
