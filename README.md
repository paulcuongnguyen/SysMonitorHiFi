# SysMonitor HiFi

A system monitor that looks like a vintage silver-face HiFi rack.

![SysMonitor HiFi](preview.png)

- **CPU spectrum analyzer** – one LED column per logical core, with peak hold.
- **RAM level meter** – analog needle; the scale ends at your installed RAM.
- **VRAM level meter** – analog needle; the scale ends at your GPU's memory.
- Each unit has a numeric readout and an OVERLOAD lamp that lights at 90 %.
- **Control strip** – two illuminated rocker switches: *Always on top* and
  *Autostart* (start at login). They glow red-orange when on.

It lives in the **system tray** rather than the taskbar, the window is
**resizable and keeps its proportions**, it **remembers its size and
position**, and only one copy runs at a time.

## Using it

| Action | Result |
| --- | --- |
| Left-click the tray icon | Show / hide the window |
| Click a rocker switch | Turn *Always on top* / *Autostart* on or off |
| Right-click the tray icon or the window | Menu: Show/Hide, Always on top, Start at login, Quit |
| Close button or `Esc` | Hide to the tray (keeps running) |
| `Q` | Quit |
| Hover the tray icon | Live CPU / RAM / VRAM figures |

## Installation

Ready-made executables for Linux and Windows are on the
[Releases page](https://github.com/paulcuongnguyen/SysMonitorHiFi/releases/latest).
They are built automatically by GitHub Actions (the Linux one on Ubuntu 22.04,
so it runs on that release and newer distributions). On Linux, download
`SysMonitorHiFi`, then `chmod +x SysMonitorHiFi` and run it.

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

Optional – add it to the application menu:

```bash
./install.sh
```

Starting at login is controlled by the *Autostart* switch on the rack.
Both the menu entry and the autostart entry point at the executable where
it is, so if you move it, run `install.sh` again and flick the switch off
and on.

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

## Automatic builds

`.github/workflows/build.yml` builds and smoke-tests both executables on
GitHub's servers on every push. Pushing a version tag also publishes them
as a release:

```bash
git tag v1.2.0
git push origin v1.2.0
```

## Notes

- Settings are stored in `~/.config/SysMonitorHiFi/` on Linux and in the
  registry under `HKCU\Software\SysMonitorHiFi` on Windows. Autostart is
  `~/.config/autostart/sysmonitor-hifi.desktop` on Linux and a per-user
  `Run` registry entry on Windows.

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
| `install.sh` | Add a Linux menu entry |
| `.github/workflows/build.yml` | Automatic builds and releases on GitHub |
| `fonts/`, `icon.png`, `icon.ico` | Bundled resources |
