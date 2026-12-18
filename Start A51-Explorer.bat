@echo off
cd /d "%~dp0"
python -c "import PySide6.QtWidgets, numpy"
if errorlevel 1 (
  echo.
  echo Python 3 with PySide6 and numpy is needed. Install Python, then run:
  echo   python -m pip install -r requirements.txt
  pause
  exit /b 1
)
start "" pythonw explorer.py
