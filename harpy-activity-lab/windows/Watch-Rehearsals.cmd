@echo off
setlocal
cd /d "%~dp0\..\.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -I -B "harpy-activity-lab\rehearse.py" --watch
) else (
  py -3.12 -I -B "harpy-activity-lab\rehearse.py" --watch
)
if errorlevel 1 pause
