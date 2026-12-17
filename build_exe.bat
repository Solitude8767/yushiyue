@echo off
setlocal
cd /d "%~dp0"
if not defined YU_PYTHON set "YU_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%YU_PYTHON%" (
  echo Set YU_PYTHON to your Python 3.14 virtual environment or follow README.md.
  exit /b 2
)
"%YU_PYTHON%" -m pip check
if errorlevel 1 exit /b 1
"%YU_PYTHON%" -m pytest
if errorlevel 1 exit /b 1
"%YU_PYTHON%" -X utf8 build.py --window-test %*
if errorlevel 1 exit /b 1
echo Windows build and offline checks passed.
exit /b 0
