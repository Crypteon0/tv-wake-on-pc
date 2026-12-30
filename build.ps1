<#
.SYNOPSIS
    Builds a standalone Windows executable (dist\TVWakeOnPC.exe) using PyInstaller.
#>
$ErrorActionPreference = "Stop"

python -m pip install --upgrade pip pyinstaller -r requirements.txt

python -m PyInstaller `
    --noconfirm `
    --onefile `
    --windowed `
    --name "TVWakeOnPC" `
    --paths "src" `
    run.py

Write-Host "`nBuilt dist\TVWakeOnPC.exe successfully!" -ForegroundColor Green
