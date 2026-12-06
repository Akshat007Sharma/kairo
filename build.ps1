# Builds dist\Kairo-windows.zip (a Kairo folder with Kairo.exe). Run from the project folder:
#   .venv\Scripts\python -m pip install pyinstaller
#   powershell -ExecutionPolicy Bypass -File build.ps1
# The offline Piper voice is left out to keep the download small; the online voice is the default.
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
& "$here\.venv\Scripts\pyinstaller" --noconfirm --clean --windowed --name Kairo --icon "$here\kairo_logo_blue.ico" `
  --add-data "$here\config.json;." --add-data "$here\kairo_icon.png;." --add-data "$here\kairo_logo_blue.ico;." `
  --exclude-module piper --exclude-module onnxruntime --exclude-module piper_phonemize `
  --distpath "$here\dist" --workpath "$here\build" --specpath "$here\build" "$here\kairo.py"
Compress-Archive -Path "$here\dist\Kairo" -DestinationPath "$here\dist\Kairo-windows.zip" -Force
Write-Host "Done: dist\Kairo-windows.zip"
