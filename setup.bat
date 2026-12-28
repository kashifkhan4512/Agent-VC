@echo off
cd /d "%~dp0"
python -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install -q -c constraints.txt -e ".[dev]" || goto :fail
".venv\Scripts\python.exe" -m pytest -q || goto :fail
echo Setup complete. Run start-demo.bat
exit /b 0
:fail
echo Setup failed. Read the message above.
pause
exit /b 1
