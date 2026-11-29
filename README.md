# SysMonitor HiFi

A system monitor that looks like a vintage silver-face HiFi rack.

![SysMonitor HiFi](preview.png)

- **CPU spectrum analyzer** – one LED column per logical core, with peak hold.
- **RAM level meter** – analog needle; the scale ends at your installed RAM.
- **VRAM level meter** – analog needle; the scale ends at your GPU's memory.
- Each unit has a numeric readout and an OVERLOAD lamp that lights at 90 %.

It lives in the **system tray** rather than the taskbar, the window is
**resizable and keeps its proportions**, and only one copy runs at a time.

## Using it

| Action | Result |
| --- | --- |
| Left-click the tray icon | Show / hide the window |
| Right-click the tray icon or the window | Menu: Show/Hide, Always on top, Quit |
| Close button or `Esc` | Hide to the tray (keeps running) |
| `Q` | Quit |
| Hover the tray icon | Live CPU / RAM / VRAM figures |

## Installation

Ready-made executables for Linux and Windows are on the
[Releases page](https://github.com/paulcuongnguyen/SysMonitorHiFi/releases/latest).
The Linux one was built on Kubuntu 24.04; on Linux, download `SysMonitorHiFi`,
then `chmod +x SysMonitorHiFi` and run it.

### Linux – build the executable

You need `python3` with the `venv` module. On Debian / Ubuntu / Kubuntu:

```bash
sudo apt install python3 python3-venv python3-pyqt5 python3-psutil
```

Then:

```bash
git clone https://github.com/paulcuongnguyen/SysMonitorHiFi.git
cd SysMonitorHiFi
./build.sh
./SysMonitorHiFi
```

`build.sh` produces a single file, `SysMonitorHiFi`, with Python and Qt
inside it. PyQt5, psutil and the NVIDIA bindings are taken from the system
if installed and otherwise downloaded from PyPI, so the `python3-pyqt5` and
`python3-psutil` packages above are optional. Build tools are kept in
`~/.cache/sysmonitor-hifi-build`, not in the project.

Optional – add it to the application menu (and start at login):

```bash
./install.sh              # menu entry only
./install.sh --autostart  # menu entry + start at login
```

The menu entry points at the executable where it is, so re-run `install.sh`
if you move the folder.

> The executable is tied to the system it was built on: it runs there and on
> newer distributions, but may not start on older ones (older glibc). Build
> on the oldest system you want to support, or just run `build.sh` on each
> machine.

### Windows 10 / 11

**From a release:** download `SysMonitorHiFi.exe` from the
[Releases page](https://github.com/paulcuongnguyen/SysMonitorHiFi/releases/latest)
and double-click it. The
file is unsigned, so SmartScreen may show "Windows protected your PC" –
choose *More info* → *Run anyway*.

**Build it yourself on Windows** (needs [Python 3.9+](https://www.python.org/downloads/)):

```bat
build_windows.bat
```

**Cross-build from Linux** (needs `wine`, `curl` and `unzip`):

```bash
./build_windows.sh
```

### Run from source (any platform)

```bash
pip install PyQt5 psutil nvidia-ml-py
python3 sysmonitor_hifi.py
```

## VRAM support

| Platform | GPU | How it is read |
| --- | --- | --- |
| Linux | NVIDIA | NVML (`pynvml`), falling back to `nvidia-smi` |
| Linux | AMD | `/sys/class/drm/*/device/mem_info_vram_*` |
| Linux | Intel | not supported – the meter shows NO SIGNAL |
| Windows | NVIDIA | NVML |
| Windows | AMD / Intel / other | DXGI for the size, "GPU Adapter Memory" performance counters for usage |

With several GPUs, the one with the most memory is shown. On Windows,
integrated GPUs with almost no dedicated memory are measured by their
shared memory instead.

## Notes

- On Linux under X11 the window manager enforces the aspect ratio while you
  drag. Elsewhere (e.g. Wayland) the window snaps back to the right shape
  when you let go.
- A one-file executable unpacks itself on each start, so launch takes about
  a second longer than running the script.
- The `fonts/` folder contains DejaVu fonts, bundled so the faceplates look
  the same everywhere. They are distributed under the
  [DejaVu Fonts License](https://dejavu-fonts.github.io/License.html).

## License

[MIT](LICENSE). The bundled DejaVu fonts keep their own license (see Notes).

## Files

| File | Purpose |
| --- | --- |
| `sysmonitor_hifi.py` | The whole application |
| `build.sh` | Build the Linux executable |
| `build_windows.sh` / `build_windows.bat` | Build the Windows executable (from Linux via Wine / on Windows) |
| `install.sh` | Add a Linux menu entry, optionally autostart |
| `fonts/`, `icon.png`, `icon.ico` | Bundled resources |
