@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\vc.exe" call setup.bat
if errorlevel 1 exit /b 1
".venv\Scripts\vc.exe" demo
pause
