@echo off
rem Stops clipmind and its window. Your clips, settings and keys stay in the data folder.
cd /d "%~dp0"
docker compose down
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\window.ps1" -Action close -Root "%~dp0." >nul 2>nul
if not "%~1"=="nopause" pause
