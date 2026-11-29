#!/usr/bin/env python3
"""SysMonitor HiFi - a system monitor dressed as a vintage silver-face HiFi rack.

  Unit 1: CPU "spectrum analyzer" - one LED column per logical core.
  Unit 2: analog meter for RAM   (scale ends at installed RAM).
  Unit 3: analog meter for VRAM  (scale ends at total GPU memory).

  Unit 4: rocker switches for "always on top" and "start at login".

The window keeps its aspect ratio when resized, remembers its size and
position, and lives in the system tray instead of the taskbar (closing it
hides it; quit from the tray menu).

Requires: python3, PyQt5, psutil.  VRAM via pynvml / nvidia-smi (NVIDIA)
or sysfs (AMD).
"""
import ctypes
import ctypes.util
import glob
import math
import os
import random
import subprocess
import sys

import psutil
from PyQt5.QtCore import (QElapsedTimer, QPointF, QRectF, QSettings, QSize, Qt,
                          QTimer)
from PyQt5.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QImage, QLinearGradient,
                         QPainter, QPainterPath, QPen, QPixmap,
                         QRadialGradient)
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (QAction, QApplication, QMenu, QSystemTrayIcon,
                             QWidget)

GIB = 1024 ** 3

# ---- design-space layout (everything is drawn in these units, then scaled) --
W = 520
RAIL = 22
UNIT_X = RAIL + 2
UNIT_W = W - 2 * UNIT_X
CPU_H = 300
METER_H = 262
CTRL_H = 60          # thin control unit with the rocker switches
GAP = 10
TOP = 16
H = TOP + CPU_H + GAP + METER_H + GAP + METER_H + GAP + CTRL_H + TOP
STRIP_TOP = 30       # faceplate strip above each display window
STRIP_BOTTOM = 44    # faceplate strip below each display window
WIN_MARGIN = 40      # faceplate left/right of each display window

NSEG = 20            # LED segments per CPU column
SWEEP = 48.0         # meter needle sweep, degrees either side of vertical
OVERLOAD = 0.90

LED_GREEN = QColor("#3dff73")
LED_AMBER = QColor("#ffc52e")
LED_RED = QColor("#ff3d2e")
INK = QColor("#1c1a17")
INK_RED = QColor("#b3261a")


# ------------------------------------------------------------------ probes --
class GpuProbe:
    """Finds the GPU with the most memory and reads its used VRAM (bytes)."""

    def __init__(self):
        self.name = ""
        self.total = 0
        self._read = None
        self._every = 0.5
        for setup in (self._nvml, self._sysfs, self._windows, self._smi):
            try:
                if setup():
                    break
            except Exception:
                continue

    @property
    def available(self):
        return self._read is not None and self.total > 0

    @property
    def interval(self):
        return self._every

    def used(self):
        try:
            return float(self._read())
        except Exception:
            return 0.0

    def _nvml(self):
        import pynvml
        pynvml.nvmlInit()
        best = None
        for i in range(pynvml.nvmlDeviceGetCount()):
            h = pynvml.nvmlDeviceGetHandleByIndex(i)
            total = pynvml.nvmlDeviceGetMemoryInfo(h).total
            if best is None or total > best[1]:
                best = (h, total)
        if best is None:
            return False
        handle, self.total = best
        name = pynvml.nvmlDeviceGetName(handle)
        self.name = name.decode() if isinstance(name, bytes) else name
        self._read = lambda: pynvml.nvmlDeviceGetMemoryInfo(handle).used
        return True

    def _sysfs(self):
        best = None
        for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):
            total = int(open(path).read())
            if best is None or total > best[1]:
                best = (path, total)
        if best is None or best[1] <= 0:
            return False
        path, self.total = best
        used_path = path.replace("vram_total", "vram_used")
        self.name = "GPU"
        self._read = lambda: int(open(used_path).read())
        return True

    def _windows(self):
        """Any GPU vendor on Windows 10/11: size from DXGI, usage from the
        'GPU Adapter Memory' performance counters (what Task Manager shows)."""
        if sys.platform != "win32":
            return False
        adapters = [a for a in _dxgi_adapters() if a.VendorId != 0x1414]
        if not adapters:                       # 0x1414 = software renderer
            return False
        best = max(adapters, key=lambda a: a.DedicatedVideoMemory)
        # integrated GPUs have next to no dedicated memory; they use shared RAM
        shared = best.DedicatedVideoMemory < 512 * 1024 ** 2
        total = best.SharedSystemMemory if shared else best.DedicatedVideoMemory
        if total <= 0:
            return False
        counter = _PdhGpuMemory(
            "Shared Usage" if shared else "Dedicated Usage",
            "0x%08x_0x%08x" % (best.LuidHigh & 0xFFFFFFFF, best.LuidLow))
        self.name, self.total = best.Description.strip(), total
        self._read = counter.read
        self._every = 1.0
        return True

    def _smi(self):
        def query(fields):
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=" + fields,
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return [x.strip() for x in out.strip().splitlines()[0].split(",")]

        name, total = query("name,memory.total")
        self.name = name
        self.total = int(total) * 1024 ** 2
        self._read = lambda: int(query("memory.used")[0]) * 1024 ** 2
        self._every = 2.0   # spawning a process is slow; poll gently
        return True


# -- Windows GPU memory (vendor independent) ---------------------------------
class _DxgiAdapterDesc(ctypes.Structure):          # DXGI_ADAPTER_DESC
    _fields_ = [("Description", ctypes.c_wchar * 128),
                ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
                ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("LuidLow", ctypes.c_uint32), ("LuidHigh", ctypes.c_int32)]


def _dxgi_adapters():
    """List the graphics adapters through DXGI's COM interface."""
    import uuid
    vp = ctypes.c_void_p

    def method(obj, index, *argtypes):             # call slot `index` of a vtable
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(vp)))[0]
        return ctypes.WINFUNCTYPE(ctypes.c_long, vp, *argtypes)(vtable[index])

    iid = (ctypes.c_ubyte * 16)(                   # IID_IDXGIFactory
        *uuid.UUID("7b7166ec-21c7-44ae-b21a-c9ae321ae369").bytes_le)
    create = ctypes.windll.dxgi.CreateDXGIFactory
    create.argtypes = [vp, ctypes.POINTER(vp)]
    create.restype = ctypes.c_long
    factory = vp()
    if create(iid, ctypes.byref(factory)) != 0 or not factory:
        return []
    found, index = [], 0
    while index < 16:
        adapter = vp()
        enum = method(factory, 7, ctypes.c_uint, ctypes.POINTER(vp))  # EnumAdapters
        if enum(factory, index, ctypes.byref(adapter)) != 0 or not adapter:
            break
        desc = _DxgiAdapterDesc()
        get_desc = method(adapter, 8, ctypes.POINTER(_DxgiAdapterDesc))  # GetDesc
        if get_desc(adapter, ctypes.byref(desc)) == 0:
            found.append(desc)
        method(adapter, 2)(adapter)                # Release
        index += 1
    method(factory, 2)(factory)
    return found


class _PdhValue(ctypes.Structure):                 # PDH_FMT_COUNTERVALUE
    _fields_ = [("CStatus", ctypes.c_uint32), ("largeValue", ctypes.c_longlong)]


class _PdhItem(ctypes.Structure):                  # PDH_FMT_COUNTERVALUE_ITEM_W
    _fields_ = [("szName", ctypes.c_wchar_p), ("value", _PdhValue)]


class _PdhGpuMemory:
    """Reads one '\\GPU Adapter Memory(*)\\<counter>' value, in bytes, for the
    adapter whose LUID appears in the counter instance name."""

    def __init__(self, counter, luid_tag):
        vp, dw = ctypes.c_void_p, ctypes.c_uint32
        self.tag = luid_tag
        self.pdh = pdh = ctypes.windll.pdh
        pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, vp, ctypes.POINTER(vp)]
        pdh.PdhAddEnglishCounterW.argtypes = [vp, ctypes.c_wchar_p, vp,
                                              ctypes.POINTER(vp)]
        pdh.PdhCollectQueryData.argtypes = [vp]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            vp, dw, ctypes.POINTER(dw), ctypes.POINTER(dw), vp]
        self.query, self.counter = vp(), vp()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query)):
            raise OSError("PdhOpenQuery failed")
        path = "\\GPU Adapter Memory(*)\\" + counter
        if pdh.PdhAddEnglishCounterW(self.query, path, None,
                                     ctypes.byref(self.counter)):
            raise OSError("GPU memory counters unavailable")
        self.read()                                # fail now rather than later

    def read(self):
        dw = ctypes.c_uint32
        if self.pdh.PdhCollectQueryData(self.query):
            raise OSError("PdhCollectQueryData failed")
        size, count = dw(0), dw(0)
        get = self.pdh.PdhGetFormattedCounterArrayW
        get(self.counter, 0x400, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:                         # 0x400 = PDH_FMT_LARGE
            raise OSError("no GPU memory counter instances")
        buf = ctypes.create_string_buffer(size.value)
        if get(self.counter, 0x400, ctypes.byref(size), ctypes.byref(count), buf):
            raise OSError("PdhGetFormattedCounterArray failed")
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        largest = 0
        for i in range(count.value):
            if self.tag in (items[i].szName or "").lower():
                return items[i].value.largeValue
            largest = max(largest, items[i].value.largeValue)
        return largest                             # LUID not listed: best guess


def cpu_name():
    name = ""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        else:
            for line in open("/proc/cpuinfo"):
                if line.startswith("model name"):
                    name = line.split(":", 1)[1]
                    break
    except OSError:
        return ""
    name = name.split("@")[0].split(" with ")[0].split(" w/ ")[0]
    for junk in ("(R)", "(TM)", "(tm)", "CPU", "Processor"):
        name = name.replace(junk, " ")
    return " ".join(w for w in name.split() if not w.endswith("-Core")).upper()


def load_fonts():
    """Register the bundled DejaVu fonts so every platform looks the same."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for path in glob.glob(os.path.join(base, "fonts", "*.ttf")):
        QFontDatabase.addApplicationFont(path)


# ----------------------------------------------------------------- autostart --
def launch_command():
    """Command line that starts this app again (frozen executable or script)."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def _autostart_file():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "autostart", "sysmonitor-hifi.desktop")


_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled():
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as key:
                winreg.QueryValueEx(key, "SysMonitorHiFi")
            return True
        except OSError:
            return False
    return os.path.exists(_autostart_file())


def set_autostart(on):
    """Start at login: an XDG autostart entry on Linux, the per-user Run
    registry key on Windows. Returns True on success."""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                if on:
                    winreg.SetValueEx(key, "SysMonitorHiFi", 0, winreg.REG_SZ,
                                      subprocess.list2cmdline(launch_command()))
                else:
                    winreg.DeleteValue(key, "SysMonitorHiFi")
            return True
        path = _autostart_file()
        if not on:
            if os.path.exists(path):
                os.remove(path)
            return True

        def quote(arg):                      # desktop-entry Exec quoting
            for ch in '\\"`$':
                arg = arg.replace(ch, "\\" + ch)
            return '"%s"' % arg.replace("%", "%%")

        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=SysMonitor HiFi\n"
                    "Comment=Vintage HiFi style CPU / RAM / VRAM monitor\n"
                    "Exec=%s\nIcon=utilities-system-monitor\nTerminal=false\n"
                    % " ".join(quote(a) for a in launch_command()))
        return True
    except OSError:
        return False


# --------------------------------------------------------- X11 window hints --
class _XSizeHints(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_long)] + [(n, ctypes.c_int) for n in (
        "x", "y", "width", "height", "min_width", "min_height", "max_width",
        "max_height", "width_inc", "height_inc", "min_aspect_x", "min_aspect_y",
        "max_aspect_x", "max_aspect_y", "base_width", "base_height",
        "win_gravity")]


class _XClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
                ("_pad", ctypes.c_long * 24)]       # XEvent is a larger union


@ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
def _x_ignore_error(_dpy, _event):
    return 0        # Xlib's default handler would exit the whole process


def x11_window_hints(wid, aspect_w, aspect_h, add=(), remove=()):
    """Ask the window manager to lock the aspect ratio during interactive
    resizing, and to add / remove _NET_WM_STATE flags (e.g. SKIP_TASKBAR,
    ABOVE). Qt has no API for the first and recreates the window for the
    second, so talk to Xlib directly. No-op off X11."""
    if QApplication.platformName() != "xcb":
        return False
    try:
        x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        vp, ul = ctypes.c_void_p, ctypes.c_ulong
        x.XOpenDisplay.restype = vp
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XInternAtom.restype = ul
        x.XInternAtom.argtypes = [vp, ctypes.c_char_p, ctypes.c_int]
        x.XDefaultRootWindow.restype = ul
        x.XDefaultRootWindow.argtypes = [vp]
        x.XGetWMNormalHints.argtypes = [vp, ul, ctypes.POINTER(_XSizeHints),
                                        ctypes.POINTER(ctypes.c_long)]
        x.XSetWMNormalHints.argtypes = [vp, ul, ctypes.POINTER(_XSizeHints)]
        x.XSendEvent.argtypes = [vp, ul, ctypes.c_int, ctypes.c_long, vp]
        x.XFlush.argtypes = [vp]
        x.XCloseDisplay.argtypes = [vp]

        x.XSetErrorHandler(_x_ignore_error)
        dpy = x.XOpenDisplay(None)
        if not dpy:
            return False
        hints, supplied = _XSizeHints(), ctypes.c_long()
        x.XGetWMNormalHints(dpy, wid, ctypes.byref(hints), ctypes.byref(supplied))
        hints.flags |= 1 << 7                                   # PAspect
        hints.min_aspect_x = hints.max_aspect_x = aspect_w
        hints.min_aspect_y = hints.max_aspect_y = aspect_h
        x.XSetWMNormalHints(dpy, wid, ctypes.byref(hints))

        for action, names in ((1, add), (0, remove)):           # ADD / REMOVE
            for name in names:
                ev = _XClientMessage()
                ev.type, ev.format, ev.window = 33, 32, wid     # ClientMessage
                ev.message_type = x.XInternAtom(dpy, b"_NET_WM_STATE", 0)
                ev.data[0] = action
                ev.data[1] = x.XInternAtom(
                    dpy, ("_NET_WM_STATE_" + name).encode(), 0)
                ev.data[3] = 1                                  # from an application
                x.XSendEvent(dpy, x.XDefaultRootWindow(dpy), 0,
                             (1 << 20) | (1 << 19), ctypes.byref(ev))
        x.XFlush(dpy)
        x.XCloseDisplay(dpy)
        return True
    except Exception:
        return False


# ----------------------------------------------------------------- helpers --
def font(px, bold=False, spacing=0.0, family="DejaVu Sans Condensed"):
    f = QFont(family)
    f.setPixelSize(int(px))
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def text(p, x, y, s, f, color, align=Qt.AlignCenter):
    """Draw s anchored at (x, y): centred, or left/right aligned on x."""
    p.setFont(f)
    p.setPen(color)
    big = 2000
    if align & Qt.AlignLeft:
        r = QRectF(x, y - big / 2, big, big)
    elif align & Qt.AlignRight:
        r = QRectF(x - big, y - big / 2, big, big)
    else:
        r = QRectF(x - big / 2, y - big / 2, big, big)
    p.drawText(r, int(align | Qt.AlignVCenter), s)


def engraved(p, x, y, s, f, align=Qt.AlignLeft, color=QColor("#2e2c29")):
    text(p, x, y + 1, s, f, QColor(255, 255, 255, 190), align)
    text(p, x, y, s, f, color, align)


def brushed_texture(w, h, seed):
    """Horizontal brushed-metal streaks: narrow noise stretched sideways."""
    rnd = random.Random(seed)
    src = QImage(12, h, QImage.Format_ARGB32)
    for y in range(h):
        row = rnd.gauss(0, 9)
        for x in range(12):
            v = row + rnd.gauss(0, 7)
            a = max(0, min(60, int(abs(v))))
            src.setPixelColor(x, y, QColor(255, 255, 255, a) if v > 0
                              else QColor(0, 0, 0, a))
    return src.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def nice_step(mx):
    for s in (0.125, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512):
        if mx / s <= 8:
            return s
    return mx / 8


def fmt(v):
    return ("%.1f" % v).rstrip("0").rstrip(".")


def seg_color(i):
    frac = i / NSEG
    return LED_GREEN if frac < 0.6 else LED_AMBER if frac < 0.8 else LED_RED


# ------------------------------------------------------------------ widget --
class HiFiRack(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SysMonitor HiFi")
        self.setMinimumSize(W // 2, H // 2)

        self.ncpu = psutil.cpu_count() or 1
        self.cpu_model = cpu_name()
        self.ram_total = psutil.virtual_memory().total
        self.gpu = GpuProbe()
        psutil.cpu_percent(percpu=True)   # prime the counters

        # live state
        self.cpu_target = [0.0] * self.ncpu
        self.cpu_level = [0.0] * self.ncpu
        self.cpu_peak = [0.0] * self.ncpu
        self.cpu_peak_age = [0.0] * self.ncpu
        self.cpu_avg = 0.0
        self.ram_used = 0.0
        self.vram_used = 0.0
        self.needle = {"ram": [0.0, 0.0], "vram": [0.0, 0.0]}  # pos, velocity
        self._t_cpu = self._t_mem = self._t_gpu = 99.0
        self._last_sig = None

        # geometry (design units)
        y = TOP
        self.u_cpu = QRectF(UNIT_X, y, UNIT_W, CPU_H)
        y += CPU_H + GAP
        self.u_ram = QRectF(UNIT_X, y, UNIT_W, METER_H)
        y += METER_H + GAP
        self.u_vram = QRectF(UNIT_X, y, UNIT_W, METER_H)
        y += METER_H + GAP
        self.u_ctrl = QRectF(UNIT_X, y, UNIT_W, CTRL_H)

        self.settings = QSettings("SysMonitorHiFi", "SysMonitorHiFi")
        self.persist = True              # main() turns this off for screenshots
        self.tray = None
        self._tray_tip = ""
        self._told_about_tray = False
        self._on_top = self.settings.value("on_top", False, type=bool)
        self._autostart = autostart_enabled()
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.timeout.connect(self.save_window)
        self.setMouseTracking(True)
        self._snap_by_height = False
        self._snap = QTimer(self)
        self._snap.setSingleShot(True)
        self._snap.timeout.connect(self.snap_ratio)
        self.build_menu()

        self._static = None
        self._textures = {}
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self.tick)
        self._timer.start(16)

    # ------------------------------------------------------------ geometry --
    @staticmethod
    def window_rect(unit):
        return QRectF(unit.left() + WIN_MARGIN, unit.top() + STRIP_TOP,
                      unit.width() - 2 * WIN_MARGIN,
                      unit.height() - STRIP_TOP - STRIP_BOTTOM)

    @staticmethod
    def readout_rect(unit):
        return QRectF(unit.right() - WIN_MARGIN - 112,
                      unit.bottom() - STRIP_BOTTOM / 2 - 12, 112, 24)

    def switch_rect(self, index):
        """Bezel of rocker switch 0 (always on top) or 1 (autostart)."""
        u = self.u_ctrl
        right = u.right() - WIN_MARGIN - (1 - index) * 110
        return QRectF(right - 32, u.center().y() - 22, 32, 44)

    def switch_at(self, pos):
        s, ox, oy = self.view()
        pt = QPointF((pos.x() - ox) / s, (pos.y() - oy) / s)
        for i in (0, 1):
            if self.switch_rect(i).adjusted(-3, -3, 3, 3).contains(pt):
                return i
        return None

    def bars_geometry(self):
        g = self.window_rect(self.u_cpu)
        area = QRectF(g.left() + 36, g.top() + 14,
                      g.width() - 36 - 14, g.height() - 14 - 24)
        cw = area.width() / self.ncpu
        sw = max(1.5, min(26.0, cw * 0.70))
        pitch = area.height() / NSEG
        return area, cw, sw, pitch, pitch * 0.66

    def seg_rect(self, col, seg):
        area, cw, sw, pitch, sh = self.bars_geometry()
        x = area.left() + col * cw + (cw - sw) / 2
        y = area.bottom() - (seg + 1) * pitch + (pitch - sh) / 2
        return QRectF(x, y, sw, sh)

    @staticmethod
    def meter_geometry(g):
        r_arc = 204.0
        return g.center().x(), g.top() + 46 + r_arc, r_arc

    @staticmethod
    def polar(cx, py, r, frac):
        a = math.radians(-SWEEP + 2 * SWEEP * frac)
        return QPointF(cx + r * math.sin(a), py - r * math.cos(a))

    def view(self):
        s = min(self.width() / W, self.height() / H)
        return s, (self.width() - W * s) / 2, (self.height() - H * s) / 2

    # ------------------------------------------------------------- sampling --
    def tick(self):
        dt = min(0.05, self._clock.restart() / 1000.0)
        self._t_cpu += dt
        self._t_mem += dt
        self._t_gpu += dt

        if self._t_cpu >= 0.25:
            self._t_cpu = 0.0
            per = psutil.cpu_percent(percpu=True)
            self.cpu_target = [v / 100.0 for v in per[:self.ncpu]]
            self.cpu_avg = sum(per) / max(1, len(per))
        if self._t_mem >= 0.5:
            self._t_mem = 0.0
            vm = psutil.virtual_memory()
            self.ram_used = vm.total - vm.available
            self.update_tray_tip()
        if self.gpu.available and self._t_gpu >= self.gpu.interval:
            self._t_gpu = 0.0
            self.vram_used = self.gpu.used()

        # LED ballistics: fast attack, slower release, peak hold
        for i in range(self.ncpu):
            tgt, lvl = self.cpu_target[i], self.cpu_level[i]
            lvl += (tgt - lvl) * min(1.0, dt * (14.0 if tgt > lvl else 5.0))
            self.cpu_level[i] = lvl
            if lvl >= self.cpu_peak[i]:
                self.cpu_peak[i], self.cpu_peak_age[i] = lvl, 0.0
            else:
                self.cpu_peak_age[i] += dt
                if self.cpu_peak_age[i] > 1.2:
                    self.cpu_peak[i] = max(lvl, self.cpu_peak[i] - dt * 0.6)

        # needle ballistics: slightly under-damped spring, like a real movement
        targets = {
            "ram": self.ram_used / self.ram_total if self.ram_total else 0.0,
            "vram": self.vram_used / self.gpu.total if self.gpu.available else 0.0,
        }
        for key, st in self.needle.items():
            acc = 70.0 * (min(1.03, targets[key]) - st[0]) - 9.5 * st[1]
            st[1] += acc * dt
            st[0] += st[1] * dt

        sig = (tuple(self.lit(v) for v in self.cpu_level),
               tuple(self.lit(v) for v in self.cpu_peak),
               round(self.needle["ram"][0], 4), round(self.needle["vram"][0], 4),
               round(self.cpu_avg), round(self.ram_used / GIB, 1),
               round(self.vram_used / GIB, 1))
        if sig != self._last_sig:      # repaint only when something moved
            self._last_sig = sig
            self.update()

    @staticmethod
    def lit(level):
        return 0 if level < 0.012 else max(1, min(NSEG, round(level * NSEG)))

    # ------------------------------------------------------------- painting --
    def resizeEvent(self, ev):
        self._static = None
        # The window manager enforces the ratio on X11 (see x11_window_hints).
        # Where it does not, snap back once the user stops dragging.
        w, h = self.width(), self.height()
        if abs(w * H - h * W) > 2 * H:
            old = ev.oldSize()
            self._snap_by_height = (old.isValid() and abs(h - old.height())
                                    > abs(w - old.width()))
            self._snap.start(180)
        # Qt rewrites the size hints (dropping the aspect) when it resizes
        QTimer.singleShot(300, self.apply_wm_hints)
        self._save.start(800)

    def moveEvent(self, _):
        self._save.start(800)

    def save_window(self):
        if self.persist and not (self.isMaximized() or self.isFullScreen()):
            self.settings.setValue("geometry", self.saveGeometry())

    def restore_window(self, default_size):
        """Size and position from the last run, else the given default."""
        geometry = self.settings.value("geometry")
        if not (geometry and self.restoreGeometry(geometry)):
            self.resize(default_size)
        self.resize(self.width(), round(self.width() * H / W))

    def mousePressEvent(self, ev):
        index = self.switch_at(ev.pos()) if ev.button() == Qt.LeftButton else None
        if index == 0:
            self.act_top.setChecked(not self._on_top)
        elif index == 1:
            self.act_auto.setChecked(not self._autostart)

    def mouseMoveEvent(self, ev):
        self.setCursor(Qt.PointingHandCursor if self.switch_at(ev.pos())
                       is not None else Qt.ArrowCursor)

    def snap_ratio(self):
        if self.isMaximized() or self.isFullScreen():
            return
        w, h = self.width(), self.height()
        if self._snap_by_height:
            w = round(h * W / H)
        else:
            h = round(w * H / W)
        self.resize(w, h)

    if sys.platform == "win32":
        def nativeEvent(self, etype, message):
            """Windows: constrain the drag rectangle to the rack's ratio."""
            from ctypes import wintypes
            if bytes(etype) != b"windows_generic_MSG":
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            if msg.message != 0x0214:                          # WM_SIZING
                return False, 0
            user32 = ctypes.windll.user32
            outer, client = wintypes.RECT(), wintypes.RECT()
            user32.GetWindowRect(msg.hWnd, ctypes.byref(outer))
            user32.GetClientRect(msg.hWnd, ctypes.byref(client))
            frame_w = (outer.right - outer.left) - client.right
            frame_h = (outer.bottom - outer.top) - client.bottom
            r = wintypes.RECT.from_address(msg.lParam)
            cw, ch = r.right - r.left - frame_w, r.bottom - r.top - frame_h
            edge = msg.wParam
            if edge in (3, 6):                                 # top / bottom edge
                r.right = r.left + round(ch * W / H) + frame_w
            elif edge in (4, 5):                               # top corners
                r.top = r.bottom - round(cw * H / W) - frame_h
            else:                                              # sides, bottom corners
                r.bottom = r.top + round(cw * H / W) + frame_h
            return True, 1

    def showEvent(self, _):
        # hints must be (re)applied each time the native window is mapped
        for delay in (0, 250):
            QTimer.singleShot(delay, self.apply_wm_hints)

    def apply_wm_hints(self):
        handle = self.windowHandle()
        if not self.isVisible() or handle is None:
            return
        add = ["SKIP_TASKBAR", "SKIP_PAGER"] if self.tray is not None else []
        remove = []
        (add if self._on_top else remove).append("ABOVE")
        x11_window_hints(int(handle.winId()), W, H, add, remove)

    def paintEvent(self, _):
        if self._static is None:
            self._static = self.build_static()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._static)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        s, ox, oy = self.view()
        p.translate(ox, oy)
        p.scale(s, s)
        self.draw_bars(p)
        self.draw_needle(p, self.u_ram, self.needle["ram"][0])
        self.draw_needle(p, self.u_vram, self.needle["vram"][0])

        self.draw_readout(p, self.u_cpu, "%3.0f %%" % self.cpu_avg)
        self.draw_readout(p, self.u_ram, "%.1f GB" % (self.ram_used / GIB))
        self.draw_readout(p, self.u_vram, "%.1f GB" % (self.vram_used / GIB)
                          if self.gpu.available else "-- --")
        self.draw_led(p, self.u_cpu, self.cpu_avg / 100 >= OVERLOAD)
        self.draw_led(p, self.u_ram, self.needle["ram"][0] >= OVERLOAD)
        self.draw_led(p, self.u_vram, self.needle["vram"][0] >= OVERLOAD)
        self.draw_switch(p, self.switch_rect(0), self._on_top)
        self.draw_switch(p, self.switch_rect(1), self._autostart)
        p.end()

    # -- static layer: everything that never moves, cached in a pixmap --------
    def build_static(self):
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor("#0b0a09"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        s, ox, oy = self.view()
        p.translate(ox, oy)
        p.scale(s, s)

        self.draw_rack(p)

        cores = "%d CORES" % self.ncpu
        self.draw_faceplate(p, self.u_cpu, 1, "CPU SPECTRUM ANALYZER",
                            (cores + "  ·  " + self.cpu_model) if self.cpu_model
                            else cores, "LOAD")
        self.draw_bars_static(p)

        self.draw_faceplate(p, self.u_ram, 2, "RAM LEVEL METER",
                            "SYSTEM MEMORY  ·  %s GB" % fmt(self.ram_total / GIB),
                            "USED")
        self.draw_meter_face(p, self.u_ram, self.ram_total / GIB, "RAM")

        gpu_note = ((self.gpu.name.upper().replace("NVIDIA ", "") + "  ·  %s GB"
                     % fmt(self.gpu.total / GIB)) if self.gpu.available
                    else "NO GPU MEMORY SENSOR")
        self.draw_faceplate(p, self.u_vram, 3, "VRAM LEVEL METER", gpu_note,
                            "USED")
        self.draw_meter_face(p, self.u_vram,
                             self.gpu.total / GIB if self.gpu.available else 0,
                             "VRAM")
        self.draw_control_strip(p)
        p.end()
        return pm

    def texture(self, seed, w, h):
        key = (seed, w, h)
        if key not in self._textures:
            self._textures[key] = brushed_texture(w * 2, h * 2, seed)
        return self._textures[key]

    def draw_rack(self, p):
        p.fillRect(QRectF(0, 0, W, H), QColor("#131211"))
        for x in (0, W - RAIL):
            r = QRectF(x, 0, RAIL, H)
            g = QLinearGradient(r.topLeft(), r.topRight())
            for pos, col in ((0, "#8f8e8a"), (0.25, "#e4e3df"), (0.55, "#c2c1bc"),
                             (1, "#84837f")):
                g.setColorAt(pos, QColor(col))
            p.fillRect(r, g)
            inner = x + RAIL - 7 if x == 0 else x + 2     # black channel strip
            p.fillRect(QRectF(inner, 0, 5, H), QColor("#151413"))
        for y in (0, H - 7):                              # top / bottom caps
            g = QLinearGradient(0, y, 0, y + 7)
            g.setColorAt(0, QColor("#e2e1dd"))
            g.setColorAt(1, QColor("#8c8b87"))
            p.fillRect(QRectF(0, y, W, 7), g)

    def draw_faceplate(self, p, u, seed, title, note, readout_label):
        p.save()
        self.draw_plate(p, u, seed)

        g_win = self.window_rect(u)
        ty = u.top() + STRIP_TOP / 2
        title_font, note_font = font(11, True, 1.6), font(8, False, 0.8)
        engraved(p, g_win.left(), ty, title, title_font)
        room = g_win.width() - QFontMetricsF(title_font).horizontalAdvance(title) - 18
        note = QFontMetricsF(note_font).elidedText(note, Qt.ElideRight, room)
        engraved(p, g_win.right(), ty, note, note_font, Qt.AlignRight,
                 QColor("#45423e"))

        by = u.bottom() - STRIP_BOTTOM / 2
        engraved(p, g_win.left() + 16, by, "OVERLOAD", font(8, False, 1.2),
                 color=QColor("#45423e"))
        ro = self.readout_rect(u)
        engraved(p, ro.left() - 8, by, readout_label, font(8, False, 1.2),
                 Qt.AlignRight, QColor("#45423e"))
        self.draw_recess(p, ro, 2.0)
        p.fillRect(ro, QColor("#140806"))
        self.draw_recess(p, g_win, 3.0)
        p.restore()

    def draw_control_strip(self, p):
        u = self.u_ctrl
        p.save()
        self.draw_plate(p, u, 4)
        cy = u.center().y()
        left = u.left() + WIN_MARGIN
        engraved(p, left, cy - 7, "SYSMONITOR HiFi", font(13, True, 2.2))
        engraved(p, left, cy + 9, "SYSTEM PERFORMANCE MONITOR",
                 font(7, False, 1.5), color=QColor("#45423e"))
        small = font(8, False, 1.2)
        for index, (line1, line2) in enumerate((("ALWAYS", "ON TOP"),
                                                ("AUTO", "START"))):
            r = self.switch_rect(index)
            engraved(p, r.left() - 9, cy - 6, line1, small, Qt.AlignRight,
                     QColor("#45423e"))
            engraved(p, r.left() - 9, cy + 6, line2, small, Qt.AlignRight,
                     QColor("#45423e"))
        p.restore()

    def draw_plate(self, p, u, seed):
        """Brushed-aluminium faceplate with bevel and four rack screws."""
        p.setPen(Qt.NoPen)
        for i, a in enumerate((70, 45, 22)):               # shadow on the shelf
            p.setBrush(QColor(0, 0, 0, a))
            p.drawRoundedRect(u.adjusted(-1, 2 + i * 2, 1, 3 + i * 2), 3, 3)

        path = QPainterPath()
        path.addRoundedRect(u, 2.5, 2.5)
        g = QLinearGradient(u.topLeft(), u.bottomLeft())
        for pos, col in ((0, "#ecebe7"), (0.08, "#dddcd7"), (0.6, "#cfcec9"),
                         (1, "#b9b8b3")):
            g.setColorAt(pos, QColor(col))
        p.fillPath(path, g)
        p.setClipPath(path)
        p.drawImage(u, self.texture(seed, int(u.width()), int(u.height())))
        p.setClipping(False)

        p.setPen(QPen(QColor(255, 255, 255, 210), 1))      # bevel
        p.drawLine(QPointF(u.left() + 2, u.top() + 0.5),
                   QPointF(u.right() - 2, u.top() + 0.5))
        p.setPen(QPen(QColor(0, 0, 0, 110), 1))
        p.drawLine(QPointF(u.left() + 2, u.bottom() - 0.5),
                   QPointF(u.right() - 2, u.bottom() - 0.5))

        for sx in (u.left() + 16, u.right() - 16):         # rack screws
            for sy in (u.top() + 16, u.bottom() - 16):
                self.draw_screw(p, sx, sy, seed * 7 + sx + sy)

    @staticmethod
    def draw_recess(p, r, depth):
        """Bevel that makes r look sunk into the faceplate."""
        o = r.adjusted(-depth, -depth, depth, depth)
        g = QLinearGradient(o.topLeft(), o.bottomLeft())
        g.setColorAt(0, QColor(40, 38, 35, 230))
        g.setColorAt(1, QColor(255, 255, 255, 230))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(o, 2, 2)
        p.setBrush(QColor("#0a0908"))
        p.drawRect(r.adjusted(-depth + 1.2, -depth + 1.2,
                              depth - 1.2, depth - 1.2))

    @staticmethod
    def draw_screw(p, x, y, seed):
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawEllipse(QPointF(x, y + 1), 5.6, 5.6)
        g = QRadialGradient(QPointF(x - 1.5, y - 2), 8)
        g.setColorAt(0, QColor("#fbfbf9"))
        g.setColorAt(0.6, QColor("#b5b4af"))
        g.setColorAt(1, QColor("#77766f"))
        p.setBrush(g)
        p.drawEllipse(QPointF(x, y), 5, 5)
        a = random.Random(seed).uniform(0, math.pi)
        dx, dy = math.cos(a) * 3.6, math.sin(a) * 3.6
        p.setPen(QPen(QColor("#3a3936"), 1.3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x - dx, y - dy), QPointF(x + dx, y + dy))
        p.restore()

    @staticmethod
    def draw_glass(p, g):
        """Inner shadow + faint reflection for a display window."""
        sh = QLinearGradient(g.topLeft(), QPointF(g.left(), g.top() + 14))
        sh.setColorAt(0, QColor(0, 0, 0, 120))
        sh.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(g.left(), g.top(), g.width(), 14), sh)
        sh = QLinearGradient(g.topLeft(), QPointF(g.left() + 8, g.top()))
        sh.setColorAt(0, QColor(0, 0, 0, 80))
        sh.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(g.left(), g.top(), 8, g.height()), sh)
        gl = QLinearGradient(g.topLeft(), QPointF(g.left(), g.top() + g.height() * 0.5))
        gl.setColorAt(0, QColor(255, 255, 255, 26))
        gl.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(g, gl)

    # -- CPU analyzer -----------------------------------------------------------
    def draw_bars_static(self, p):
        g = self.window_rect(self.u_cpu)
        bg = QLinearGradient(g.topLeft(), g.bottomLeft())
        bg.setColorAt(0, QColor("#0d1110"))
        bg.setColorAt(1, QColor("#070908"))
        p.fillRect(g, bg)

        area, cw, sw, pitch, sh = self.bars_geometry()
        dim = QColor("#7f9a90")
        f = font(8, False, 0.4)
        for pct in (100, 75, 50, 25, 0):
            y = area.bottom() - pct / 100 * area.height()
            y = min(max(y, area.top() + 3), area.bottom() - 3)
            text(p, area.left() - 9, y, str(pct), f, dim, Qt.AlignRight)
            p.setPen(QPen(QColor(127, 154, 144, 110), 1))
            p.drawLine(QPointF(area.left() - 6, y), QPointF(area.left() - 2, y))
        text(p, g.left() + 8, g.bottom() - 11, "%", f, dim, Qt.AlignLeft)

        p.setPen(Qt.NoPen)
        for c in range(self.ncpu):
            for s in range(NSEG):
                col = seg_color(s)
                p.setBrush(QColor(col.red() // 7 + 6, col.green() // 7 + 6,
                                  col.blue() // 7 + 6))
                p.drawRect(self.seg_rect(c, s))

        every = max(1, math.ceil(15 / cw))                 # channel numbers
        for c in range(self.ncpu):
            if c % every == 0 or c == self.ncpu - 1 and every == 1:
                text(p, area.left() + (c + 0.5) * cw, g.bottom() - 11,
                     str(c + 1), f, dim)
        self.draw_glass(p, g)

    def draw_bars(self, p):
        p.setPen(Qt.NoPen)
        for c in range(self.ncpu):
            n = self.lit(self.cpu_level[c])
            pk = self.lit(self.cpu_peak[c])
            segs = list(range(n))
            if pk > n:
                segs.append(pk - 1)
            for s in segs:
                r = self.seg_rect(c, s)
                col = seg_color(s)
                p.setBrush(QColor(col.red(), col.green(), col.blue(), 46))
                p.drawRect(r.adjusted(-2, -2, 2, 2))       # glow
                p.setBrush(col)
                p.drawRect(r)
                p.setBrush(QColor(255, 255, 255, 80))
                p.drawRect(QRectF(r.left(), r.top(), r.width(), r.height() * 0.35))

    # -- analog meters ----------------------------------------------------------
    def draw_meter_face(self, p, u, max_val, label):
        g = self.window_rect(u)
        cx, py, r_arc = self.meter_geometry(g)
        p.save()
        p.setClipRect(g)

        face = QRadialGradient(QPointF(cx, g.bottom() + 30), g.width() * 0.85)
        for pos, col in ((0, "#fff8dc"), (0.45, "#f6e9bd"), (0.8, "#e6d49c"),
                         (1, "#cdb97f")):
            face.setColorAt(pos, QColor(col))
        p.fillRect(g, face)

        def arc(radius, f0, f1, pen):
            a0 = -SWEEP + 2 * SWEEP * f0
            a1 = -SWEEP + 2 * SWEEP * f1
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(cx - radius, py - radius, 2 * radius, 2 * radius),
                      int(round((90 - a0) * 16)), int(round(-(a1 - a0) * 16)))

        def tick(frac, r0, r1, width, color=INK):
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(self.polar(cx, py, r0, frac), self.polar(cx, py, r1, frac))

        # main scale: black line, red band over the last stretch
        arc(r_arc, 0, 1, QPen(INK, 1.6, Qt.SolidLine, Qt.FlatCap))
        arc(r_arc + 4.2, OVERLOAD, 1, QPen(INK_RED, 7, Qt.SolidLine, Qt.FlatCap))

        if max_val > 0:
            step = nice_step(max_val)
            minor = step / 4
            n_minor = int(max_val / minor + 1e-6)
            for i in range(n_minor + 1):
                v = i * minor
                frac = v / max_val
                red = frac >= OVERLOAD - 1e-6
                if i % 4 == 0:
                    tick(frac, r_arc - 1, r_arc + 13, 1.8, INK_RED if red else INK)
                elif i % 2 == 0:
                    tick(frac, r_arc, r_arc + 9, 1.1, INK_RED if red else INK)
                else:
                    tick(frac, r_arc, r_arc + 6, 0.8, INK_RED if red else INK)
            tick(1.0, r_arc - 1, r_arc + 13, 1.8, INK_RED)   # full-scale mark

            last = int(max_val / step + 1e-6) * step
            labels = [k * step for k in range(int(last / step + 0.5) + 1)]
            if max_val - last > 1e-6:
                if max_val - last < 0.45 * step:
                    labels.pop()          # too close to full scale to fit both
                labels.append(max_val)
            f = font(12, True)
            for v in labels:
                frac = v / max_val
                pt = self.polar(cx, py, r_arc + 25, frac)
                text(p, pt.x(), pt.y(), fmt(v), f,
                     INK_RED if frac >= OVERLOAD - 1e-6 else INK)
        else:
            text(p, cx, g.top() + 21, "NO SIGNAL", font(12, True, 2), INK_RED)

        # inner percentage scale
        r_in = r_arc - 17
        grey = QColor("#6a5f45")
        arc(r_in, 0, 1, QPen(grey, 0.9, Qt.SolidLine, Qt.FlatCap))
        f = font(8, False)
        for i in range(11):
            frac = i / 10
            tick(frac, r_in - (5 if i % 5 == 0 else 3), r_in, 0.9, grey)
            if i % 2 == 0:
                pt = self.polar(cx, py, r_in - 13, frac)
                text(p, pt.x(), pt.y(), str(i * 10), f, grey)
        text(p, cx, py - r_in + 30, "%", font(9, True), grey)

        text(p, g.left() + 16, g.bottom() - 18, label, font(16, True, 1.5), INK,
             Qt.AlignLeft)
        text(p, g.right() - 16, g.bottom() - 18, "GB", font(16, True, 1.5), INK,
             Qt.AlignRight)
        self.draw_glass(p, g)
        p.restore()

    def draw_needle(self, p, u, pos):
        g = self.window_rect(u)
        cx, py, r_arc = self.meter_geometry(g)
        pos = max(-0.025, min(1.03, pos))
        p.save()
        p.setClipRect(g)
        base = self.polar(cx, py, 30, pos)
        tip = self.polar(cx, py, r_arc + 12, pos)
        off = QPointF(3.0, 4.0)
        p.setPen(QPen(QColor(60, 40, 0, 55), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(base + off, tip + off)                    # shadow on the face
        p.setPen(QPen(QColor("#141210"), 1.7, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(base, tip)

        # cover over the pivot, as on a real moving-coil meter
        cover = QPainterPath()
        cover.addEllipse(QPointF(cx, g.bottom() + 6), 62, 34)
        cg = QLinearGradient(0, g.bottom() - 28, 0, g.bottom())
        cg.setColorAt(0, QColor("#3b3a37"))
        cg.setColorAt(0.25, QColor("#232220"))
        cg.setColorAt(1, QColor("#0e0d0c"))
        p.fillPath(cover, cg)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#8d8c87"))
        p.drawEllipse(QPointF(cx, g.bottom() - 9), 3.2, 3.2)  # zero-adjust screw
        p.setPen(QPen(QColor("#1a1917"), 1))
        p.drawLine(QPointF(cx - 2.2, g.bottom() - 9), QPointF(cx + 2.2, g.bottom() - 9))

        refl = QLinearGradient(g.topLeft(), QPointF(g.left() + g.width() * 0.55,
                                                    g.top() + g.height() * 0.9))
        refl.setColorAt(0, QColor(255, 255, 255, 40))        # glass over the needle
        refl.setColorAt(0.45, QColor(255, 255, 255, 8))
        refl.setColorAt(0.46, QColor(255, 255, 255, 0))
        p.fillRect(g, refl)
        p.restore()

    # -- small parts ------------------------------------------------------------
    @staticmethod
    def draw_switch(p, r, on):
        """Illuminated rocker switch: O (off) on top, I (on) at the bottom."""
        p.save()
        p.setPen(Qt.NoPen)
        c = r.center()
        if on:                                   # light spilling on the plate
            halo = QRadialGradient(c, 46)
            halo.setColorAt(0, QColor(255, 110, 30, 130))
            halo.setColorAt(0.5, QColor(255, 70, 20, 45))
            halo.setColorAt(1, QColor(255, 60, 20, 0))
            p.setBrush(halo)
            p.drawEllipse(c, 46, 46)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(r.adjusted(-1, 0, 1, 2.5), 4, 4)
        bezel = QLinearGradient(r.topLeft(), r.bottomRight())
        bezel.setColorAt(0, QColor("#4a4947"))
        bezel.setColorAt(0.5, QColor("#1b1a19"))
        bezel.setColorAt(1, QColor("#0b0a0a"))
        p.setBrush(bezel)
        p.drawRoundedRect(r, 3.5, 3.5)

        k = r.adjusted(4, 4, -4, -4)             # the rocker itself
        if on:
            body = QRadialGradient(QPointF(c.x(), c.y() + 3), 24)
            body.setColorAt(0, QColor("#ffc070"))
            body.setColorAt(0.35, QColor("#ff7a2a"))
            body.setColorAt(0.75, QColor("#f03a1a"))
            body.setColorAt(1, QColor("#c81a10"))
        else:
            body = QLinearGradient(k.topLeft(), k.bottomLeft())
            body.setColorAt(0, QColor("#4a100c"))
            body.setColorAt(1, QColor("#75201a"))
        p.setBrush(body)
        p.drawRoundedRect(k, 2, 2)

        top = QRectF(k.left(), k.top(), k.width(), k.height() / 2)
        bottom = QRectF(k.left(), c.y(), k.width(), k.height() / 2)
        pressed, raised = (bottom, top) if on else (top, bottom)
        outer = pressed.top() if pressed is top else pressed.bottom()
        shade = QLinearGradient(QPointF(0, c.y()), QPointF(0, outer))
        shade.setColorAt(0, QColor(0, 0, 0, 0))  # pressed half tilts away
        shade.setColorAt(1, QColor(0, 0, 0, 70 if on else 110))
        p.fillRect(pressed, shade)
        outer = raised.top() if raised is top else raised.bottom()
        shine = QLinearGradient(QPointF(0, c.y()), QPointF(0, outer))
        shine.setColorAt(0, QColor(255, 255, 255, 0))
        shine.setColorAt(1, QColor(255, 255, 255, 70 if on else 45))
        p.fillRect(raised, shine)
        p.setPen(QPen(QColor(0, 0, 0, 70), 1))
        p.drawLine(QPointF(k.left() + 1, c.y()), QPointF(k.right() - 1, c.y()))

        mark = QColor(255, 255, 255, 240 if on else 150)
        p.setPen(QPen(mark, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(top.center(), 4.2, 4.2)                       # O
        p.drawLine(QPointF(c.x(), bottom.center().y() - 4.5),
                   QPointF(c.x(), bottom.center().y() + 4.5))       # I
        p.restore()

    def draw_readout(self, p, u, s):
        r = self.readout_rect(u)
        f = font(15, True, 1.0, "DejaVu Sans Mono")
        x, y = r.right() - 8, r.center().y()
        text(p, x, y, s, f, QColor(255, 80, 40, 60), Qt.AlignRight)
        text(p, x + 0.6, y, s, f, QColor(255, 80, 40, 60), Qt.AlignRight)
        text(p, x, y, s, f, QColor("#ff6b3d"), Qt.AlignRight)

    def draw_led(self, p, u, on):
        g = self.window_rect(u)
        c = QPointF(g.left() + 5, u.bottom() - STRIP_BOTTOM / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3a3835"))
        p.drawEllipse(c, 5.2, 5.2)
        if on:
            halo = QRadialGradient(c, 13)
            halo.setColorAt(0, QColor(255, 60, 40, 150))
            halo.setColorAt(1, QColor(255, 60, 40, 0))
            p.setBrush(halo)
            p.drawEllipse(c, 13, 13)
        body = QRadialGradient(QPointF(c.x() - 1.2, c.y() - 1.4), 5)
        if on:
            body.setColorAt(0, QColor("#ffd9cf"))
            body.setColorAt(0.4, QColor("#ff4a30"))
            body.setColorAt(1, QColor("#c21d0c"))
        else:
            body.setColorAt(0, QColor("#8a4a42"))
            body.setColorAt(1, QColor("#3b1512"))
        p.setBrush(body)
        p.drawEllipse(c, 3.8, 3.8)

    # ---------------------------------------------------------- tray / menu --
    def build_menu(self):
        self.menu = QMenu(self)
        self.act_toggle = self.menu.addAction("Hide window", self.toggle_window)
        self.act_top = QAction("Always on top", self.menu, checkable=True)
        self.act_top.setChecked(self._on_top)
        self.act_top.toggled.connect(self.set_on_top)
        self.menu.addAction(self.act_top)
        self.act_auto = QAction("Start at login", self.menu, checkable=True)
        self.act_auto.setChecked(self._autostart)
        self.act_auto.toggled.connect(self.set_autostart)
        self.menu.addAction(self.act_auto)
        self.menu.addSeparator()
        self.menu.addAction("Quit", QApplication.quit)
        self.menu.aboutToShow.connect(lambda: self.act_toggle.setText(
            "Hide window" if self.isVisible() else "Show window"))

    def setup_tray(self):
        """Live in the system tray instead of the taskbar."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_clicked)
        self.tray.setToolTip("SysMonitor HiFi")
        self.tray.show()
        if QApplication.platformName() != "xcb":
            visible = self.isVisible()
            self.setWindowFlag(Qt.Tool, True)   # generic way off the taskbar
            if visible:
                self.show()
        else:
            self.apply_wm_hints()
        return True

    def tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.toggle_window()

    def update_tray_tip(self):
        if self.tray is None:
            return
        tip = "CPU %d %%  ·  RAM %.1f / %s GB" % (
            round(self.cpu_avg), self.ram_used / GIB, fmt(self.ram_total / GIB))
        if self.gpu.available:
            tip += "  ·  VRAM %.1f / %s GB" % (self.vram_used / GIB,
                                               fmt(self.gpu.total / GIB))
        if tip != self._tray_tip:
            self._tray_tip = tip
            self.tray.setToolTip(tip)

    def toggle_window(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.reveal()

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def contextMenuEvent(self, ev):
        self.menu.exec_(ev.globalPos())

    def set_autostart(self, on):
        set_autostart(on)
        self._autostart = autostart_enabled()        # show what really happened
        if self.act_auto.isChecked() != self._autostart:
            self.act_auto.blockSignals(True)
            self.act_auto.setChecked(self._autostart)
            self.act_auto.blockSignals(False)
        self.update()

    def set_on_top(self, on):
        self._on_top = on
        self.settings.setValue("on_top", on)
        self.update()
        if QApplication.platformName() == "xcb":
            self.apply_wm_hints()        # just a window-manager state flag
        else:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            if visible:
                self.show()

    def closeEvent(self, ev):
        if self.tray is None:
            ev.accept()
            QApplication.quit()
            return
        ev.ignore()                      # closing only hides; quit via the menu
        self.hide()
        if not self._told_about_tray:
            self._told_about_tray = True
            self.tray.showMessage(
                "SysMonitor HiFi", "Still running in the system tray. "
                "Click the icon to show it again, right-click to quit.",
                QSystemTrayIcon.Information, 4000)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.close()
        elif ev.key() == Qt.Key_Q:
            QApplication.quit()


def make_icon(size=64):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 64, size / 64)
    p.setPen(QPen(QColor("#77766f"), 2))
    p.setBrush(QColor("#d6d5d0"))
    p.drawRoundedRect(QRectF(3, 9, 58, 46), 6, 6)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#f6e9bd"))
    p.drawRect(QRectF(10, 16, 44, 30))
    p.setPen(QPen(INK, 2))
    p.drawArc(QRectF(14, 24, 36, 36), 40 * 16, 100 * 16)
    p.setPen(QPen(INK_RED, 2.5, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(32, 46), QPointF(44, 24))
    p.end()
    return QIcon(pm)


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    app = QApplication(sys.argv)
    app.setApplicationName("SysMonitor HiFi")
    app.setDesktopFileName("sysmonitor-hifi")
    app.setWindowIcon(make_icon())
    load_fonts()
    screenshot = "--screenshot" in sys.argv

    # single instance: a second launch just brings the first one forward
    key = "sysmonitor-hifi-%s" % (os.getuid() if hasattr(os, "getuid")
                                  else os.environ.get("USERNAME", "user"))
    server = None
    if not screenshot:
        probe = QLocalSocket()
        probe.connectToServer(key)
        if probe.waitForConnected(300):
            return 0
        QLocalServer.removeServer(key)
        server = QLocalServer()
        server.listen(key)

    rack = HiFiRack()
    if screenshot:                           # render a frame to PNG and exit
        path = sys.argv[sys.argv.index("--screenshot") + 1]
        rack.persist = False
        rack.resize(W, H)
        rack.show()
        QTimer.singleShot(3000, lambda: (rack.grab().save(path), app.quit()))
        return app.exec_()

    avail = app.primaryScreen().availableGeometry()
    scale = min(1.0, (avail.height() - 60) / H)
    rack.restore_window(QSize(int(W * scale), int(H * scale)))

    def try_tray(attempts_left=15):
        # right after login the desktop's tray may not be up yet: keep trying
        if rack.setup_tray():
            app.setQuitOnLastWindowClosed(False)
        elif attempts_left:
            QTimer.singleShot(2000, lambda: try_tray(attempts_left - 1))

    try_tray()
    app.aboutToQuit.connect(rack.save_window)
    server.newConnection.connect(rack.reveal)
    rack.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
