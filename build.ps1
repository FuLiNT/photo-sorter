# Builds dist\PhotoSorter\PhotoSorter.exe and a zip of it for a GitHub release.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$venv = Join-Path $env:LOCALAPPDATA "PhotoSorter\build-venv"   # short path: avoids long-path errors
if (-not (Test-Path "$venv\Scripts\python.exe")) { python -m venv $venv }
$python = "$venv\Scripts\python.exe"
& $python -m pip install -q -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw "Package install failed" }
& $python -m PyInstaller --noconfirm --clean --windowed --name PhotoSorter `
    --collect-all winrt app.py
if ($LASTEXITCODE) { throw "Build failed" }
Copy-Item get_model.ps1, README.md -Destination dist\PhotoSorter
if (Test-Path LICENSE) { Copy-Item LICENSE -Destination dist\PhotoSorter }
Compress-Archive -Path dist\PhotoSorter -DestinationPath dist\PhotoSorter-windows.zip -Force
Write-Host "Done: dist\PhotoSorter-windows.zip"
