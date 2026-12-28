@echo off
cd /d "%~dp0"
title VC agent - keep this window open
if not exist ".venv\Scripts\vc.exe" call setup.bat
if errorlevel 1 exit /b 1
echo.
echo  Your browser will open in a moment. Keep this window open while you work.
echo.
".venv\Scripts\vc.exe" start
pause
