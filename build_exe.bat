@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  py -m venv .venv
)

".venv\Scripts\python.exe" -m pip install -r requirements_web.txt
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onefile --name "羽时约" --icon "badminton_avatar.ico" launcher.py
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --name "机器码计算工具" machine_code_tool.py
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onefile --name "授权证书生成工具" --icon "badminton_avatar.ico" license_tool.py
copy /Y "reservation_ui.html" "dist\reservation_ui.html" >nul
copy /Y "badminton_avatar.ico" "dist\badminton_avatar.ico" >nul
xcopy /E /I /Y "ui_dist" "dist\ui_dist" >nul

echo.
echo Build finished. EXE path:
echo %~dp0dist\羽时约.exe
pause
