@echo off
rem Builds SysMonitorHiFi.exe on a Windows machine with Python 3.9+ installed.
rem Set PYTHON to use a specific interpreter (default: the "py" launcher).
if "%PYTHON%"=="" set PYTHON=py
cd /d "%~dp0"
%PYTHON% -m pip install pyqt5 psutil nvidia-ml-py pyinstaller || exit /b 1
%PYTHON% -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name SysMonitorHiFi --hidden-import pynvml --icon "%~dp0icon.ico" ^
    --add-data "%~dp0fonts;fonts" ^
    --exclude-module tkinter --exclude-module numpy --exclude-module PIL ^
    --distpath . --workpath "%TEMP%\sysmonitor-hifi-build" --specpath "%TEMP%\sysmonitor-hifi-build" ^
    sysmonitor_hifi.py || exit /b 1
