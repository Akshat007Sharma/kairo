# Builds dist\Kairo-windows.zip (a Kairo folder with Kairo.exe) and its SHA-256 checksum.
# Run from the project folder:
#   .venv\Scripts\python -m pip install pyinstaller pip-audit
#   powershell -ExecutionPolicy Bypass -File build.ps1
# The offline Piper voice is left out to keep the download small; the online voice is the default.
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

# 1. Refuse to build if a library we ship has a known security hole.
& "$here\.venv\Scripts\pip-audit" -r "$here\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "pip-audit found known vulnerabilities. Update requirements.txt first." }

# 2. Build outside OneDrive (OneDrive locks fresh files while syncing, which breaks the zip step).
$work = Join-Path $env:TEMP "kairo-build"
New-Item -ItemType Directory -Force "$here\dist" | Out-Null
& "$here\.venv\Scripts\pyinstaller" --noconfirm --clean --windowed --name Kairo --icon "$here\kairo_logo_blue.ico" `
  --add-data "$here\config.json;." --add-data "$here\kairo_icon.png;." --add-data "$here\kairo_logo_blue.ico;." `
  --add-data "$here\guide\mac;guide\mac" `
  --collect-all winrt --exclude-module piper --exclude-module onnxruntime --exclude-module piper_phonemize `
  --distpath "$work\dist" --workpath "$work\build" --specpath "$work\build" "$here\kairo.py"
Compress-Archive -Path "$work\dist\Kairo" -DestinationPath "$here\dist\Kairo-windows.zip" -Force

# 3. Checksum, to publish next to the download so people can check their copy is the real one.
$hash = (Get-FileHash "$here\dist\Kairo-windows.zip" -Algorithm SHA256).Hash
"$hash  Kairo-windows.zip" | Out-File -Encoding ascii "$here\dist\Kairo-windows.zip.sha256"
Write-Host "Done: dist\Kairo-windows.zip"
Write-Host "SHA-256: $hash"
