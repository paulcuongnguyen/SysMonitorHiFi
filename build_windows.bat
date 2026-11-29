@echo off
rem Builds SysMonitorHiFi.exe on a Windows machine with Python 3.9+ installed.
cd /d "%~dp0"
py -m pip install pyqt5 psutil nvidia-ml-py pyinstaller || exit /b 1
py -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name SysMonitorHiFi --hidden-import pynvml --icon "%~dp0icon.ico" ^
    --add-data "%~dp0fonts;fonts" ^
    --exclude-module tkinter --exclude-module numpy --exclude-module PIL ^
    --distpath . --workpath "%TEMP%\sysmonitor-hifi-build" --specpath "%TEMP%\sysmonitor-hifi-build" ^
    sysmonitor_hifi.py
