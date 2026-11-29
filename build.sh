#!/bin/sh
# Builds ./SysMonitorHiFi - one self-contained Linux executable (no sandbox,
# no install needed).
#
# Needs only python3 with the venv module. PyInstaller goes into a private
# build venv outside the project. PyQt5 / psutil / pynvml are taken from the
# system if installed (e.g. apt install python3-pyqt5 python3-psutil),
# otherwise downloaded from PyPI into that venv.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD="${XDG_CACHE_HOME:-$HOME/.cache}/sysmonitor-hifi-build"
VENV="$BUILD/venv"

command -v python3 >/dev/null || { echo "python3 is required"; exit 1; }
if [ ! -x "$VENV/bin/python" ]; then
    python3 -m venv --system-site-packages "$VENV" || {
        echo "Could not create a virtualenv. On Debian/Ubuntu run:"
        echo "    sudo apt install python3-venv"
        exit 1
    }
fi
need() {    # need <import name> <pip package>
    "$VENV/bin/python" -c "import $1" 2>/dev/null || "$VENV/bin/pip" install -q "$2"
}
need PyInstaller pyinstaller
need PyQt5.QtWidgets PyQt5
need psutil psutil
need pynvml nvidia-ml-py

cd "$DIR"
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --onefile --windowed \
    --name SysMonitorHiFi --hidden-import pynvml \
    --add-data "$DIR/fonts:fonts" \
    --exclude-module tkinter --exclude-module numpy --exclude-module PIL \
    --exclude-module PyQt5.QtWebEngineWidgets --exclude-module PyQt5.QtQml \
    --exclude-module PyQt5.QtQuick --exclude-module PyQt5.QtSql \
    --exclude-module PyQt5.QtMultimedia --exclude-module PyQt5.QtBluetooth \
    --distpath "$BUILD/dist" --workpath "$BUILD/work" --specpath "$BUILD" \
    "$DIR/sysmonitor_hifi.py"
# move into place afterwards so a running copy does not block the build
mv -f "$BUILD/dist/SysMonitorHiFi" "$DIR/SysMonitorHiFi"
echo "Built: $DIR/SysMonitorHiFi"
