#!/bin/sh
# Cross-builds ./SysMonitorHiFi.exe (Windows 10/11, 64-bit) from Linux using
# Wine. Windows Python + PyQt5 + PyInstaller live in a private Wine prefix
# under ~/.cache, separate from your own ~/.wine.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD="${XDG_CACHE_HOME:-$HOME/.cache}/sysmonitor-hifi-build"
export WINEPREFIX="$BUILD/wine" WINEARCH=win64 WINEDEBUG=-all
export WINEDLLOVERRIDES="mscoree,mshtml="
PY="$BUILD/win/py/tools/python.exe"
if [ ! -f "$PY" ]; then
    mkdir -p "$BUILD/win/py"
    curl -sL -o "$BUILD/win/python.zip" https://www.nuget.org/api/v2/package/python/3.12.8
    (cd "$BUILD/win/py" && unzip -qo ../python.zip 'tools/*')
    wineboot -i >/dev/null 2>&1; wineserver -w
    wine "$PY" -m pip install -q --no-warn-script-location \
        pyqt5 psutil nvidia-ml-py pyinstaller
fi
cd "$DIR"
wine "$PY" -m PyInstaller --noconfirm --clean --onefile --windowed \
    --name SysMonitorHiFi --hidden-import pynvml --icon "Z:$DIR/icon.ico" \
    --add-data "Z:$DIR/fonts;fonts" \
    --exclude-module tkinter --exclude-module numpy --exclude-module PIL \
    --distpath . --workpath "Z:$BUILD/win/work" --specpath "Z:$BUILD/win" \
    sysmonitor_hifi.py
wineserver -w
echo "Built: $DIR/SysMonitorHiFi.exe"
