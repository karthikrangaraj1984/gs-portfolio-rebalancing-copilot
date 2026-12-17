# One-time setup on Windows: virtual environment, packages, and an empty proposals database (the synthetic book is already in data/seed).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m rebal.cli init
Write-Host "Done. Run .\run_app.bat to open the web app, or .\run_agent.bat to chat with the copilot in this window."
