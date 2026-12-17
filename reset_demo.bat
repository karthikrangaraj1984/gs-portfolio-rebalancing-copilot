@echo off
cd /d "%~dp0"
rem Deletes every proposal and audit event so the demo starts clean.
.venv\Scripts\python.exe -m rebal.cli reset
