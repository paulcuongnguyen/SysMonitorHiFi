#!/bin/sh
# Adds SysMonitor HiFi to the application menu (current user only).
# Pass --autostart to also start it when you log in.
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -x "$DIR/SysMonitorHiFi" ] || { echo "Run ./build.sh first"; exit 1; }
entry() {
    mkdir -p "$1"
    cat > "$1/sysmonitor-hifi.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=SysMonitor HiFi
Comment=Vintage HiFi style CPU / RAM / VRAM monitor
Exec="$DIR/SysMonitorHiFi"
Icon=$DIR/icon.png
Categories=System;Monitor;
Terminal=false
DESKTOP
    echo "Installed: $1/sysmonitor-hifi.desktop"
}
entry "${XDG_DATA_HOME:-$HOME/.local/share}/applications"
[ "$1" = "--autostart" ] && entry "${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
exit 0
