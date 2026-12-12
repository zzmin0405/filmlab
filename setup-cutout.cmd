@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.cmd before adding the optional cutout feature.
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install onnxruntime==1.31.1
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" cutout.py --prepare
