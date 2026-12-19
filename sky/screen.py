# -*- coding: utf-8 -*-
"""Захват экрана Windows (GDI через ctypes) и подготовка изображений (Pillow)."""

from __future__ import annotations

import base64
import ctypes
import io
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageStat

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

_dpi_done = False


def ensure_dpi_aware() -> None:
    """Режим Per-Monitor DPI aware: координаты экрана, курсора и SendInput
    совпадают с физическими пикселями скриншота при любом масштабе."""
    global _dpi_done
    if _dpi_done or sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        fn = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            if fn(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
                _dpi_done = True
                return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
    _dpi_done = True


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _gdi():
    g = ctypes.WinDLL("gdi32", use_last_error=True)
    g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    g.CreateCompatibleDC.restype = wintypes.HDC
    g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    g.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    g.SelectObject.restype = wintypes.HGDIOBJ
    g.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    g.BitBlt.restype = wintypes.BOOL
    g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    g.GetDIBits.restype = ctypes.c_int
    g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    g.DeleteDC.argtypes = [wintypes.HDC]
    return g


class _Win:
    """Обёртки Win32 для захвата экрана, курсора и активного окна."""

    def __init__(self) -> None:
        ensure_dpi_aware()
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.gdi32 = _gdi()
        u = self.user32
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        k = self.kernel32
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    # ---- экран ----------------------------------------------------------
    def virtual_rect(self) -> tuple[int, int, int, int]:
        m = self.user32.GetSystemMetrics
        return (m(SM_XVIRTUALSCREEN), m(SM_YVIRTUALSCREEN), m(SM_CXVIRTUALSCREEN), m(SM_CYVIRTUALSCREEN))

    def grab(self, left: int, top: int, width: int, height: int) -> Image.Image:
        """Снимок прямоугольника экрана (физические пиксели) -> PIL RGB."""
        if width <= 0 or height <= 0:
            raise RuntimeError("Некорректный размер области экрана")
        u, g = self.user32, self.gdi32
        hdc_screen = u.GetDC(None)
        if not hdc_screen:
            raise RuntimeError("GetDC вернул NULL")
        hdc_mem = g.CreateCompatibleDC(hdc_screen)
        hbmp = g.CreateCompatibleBitmap(hdc_screen, width, height)
        old = g.SelectObject(hdc_mem, hbmp)
        try:
            ok = g.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, left, top, SRCCOPY)
            if not ok:
                raise RuntimeError("BitBlt не смог скопировать экран")
            bi = BITMAPINFO()
            bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bi.bmiHeader.biWidth = width
            bi.bmiHeader.biHeight = -height  # top-down DIB
            bi.bmiHeader.biPlanes = 1
            bi.bmiHeader.biBitCount = 32
            bi.bmiHeader.biCompression = 0  # BI_RGB
            buf = ctypes.create_string_buffer(width * height * 4)
            lines = g.GetDIBits(hdc_mem, hbmp, 0, height, buf, ctypes.byref(bi), DIB_RGB_COLORS)
            if lines == 0:
                raise RuntimeError("GetDIBits не вернул строки изображения")
            img = Image.frombuffer("RGB", (width, height), buf, "raw", "BGRX", 0, 1)
            return img.copy()
        finally:
            g.SelectObject(hdc_mem, old)
            g.DeleteObject(hbmp)
            g.DeleteDC(hdc_mem)
            u.ReleaseDC(None, hdc_screen)

    # ---- курсор и активное окно ------------------------------------------
    def cursor_pos(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def active_window(self) -> dict:
        hwnd = self.user32.GetForegroundWindow()
        title = ""
        pid = 0
        exe = ""
        if hwnd:
            buf = ctypes.create_unicode_buffer(512)
            self.user32.GetWindowTextW(hwnd, buf, 512)
            title = buf.value
            process_id = wintypes.DWORD()
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            pid = int(process_id.value)
            if pid:
                h = self.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                if h:
                    try:
                        pbuf = ctypes.create_unicode_buffer(1024)
                        size = wintypes.DWORD(1024)
                        if self.kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                            exe = pbuf.value.rsplit("\\", 1)[-1]
                    finally:
                        self.kernel32.CloseHandle(h)
        return {"title": title, "exe": exe, "pid": pid}


_win: _Win | None = None


def win() -> _Win:
    global _win
    if _win is None:
        _win = _Win()
    return _win


@dataclass
class Shot:
    """Снимок экрана, подготовленный для модели."""
    img: Image.Image                 # уменьшенная картинка, которую видит модель
    jpeg: bytes                      # она же в JPEG
    full: Image.Image                # полноразмерный снимок (для inspect)
    rect: tuple[int, int, int, int]  # (left, top, width, height) в пикселях рабочего стола
    ts: float
    monitor: dict | None = None      # описание монитора, который попал в снимок (см. list_monitors)
    monitors: list | None = None     # все мониторы на момент снимка

    @property
    def sw(self) -> int:
        return self.img.width

    @property
    def sh(self) -> int:
        return self.img.height

    @property
    def data_url(self) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self.jpeg).decode("ascii")

    def to_real(self, x: float, y: float) -> tuple[float, float]:
        """Координаты из картинки модели -> физические пиксели рабочего стола."""
        left, top, width, height = self.rect
        return (left + (x + 0.5) * width / self.sw, top + (y + 0.5) * height / self.sh)

    def to_image(self, rx: float, ry: float) -> tuple[float, float]:
        left, top, width, height = self.rect
        return ((rx - left) * self.sw / width, (ry - top) * self.sh / height)


def downscale(img: Image.Image, max_side: int) -> Image.Image:
    w, h = img.size
    scale = min(1.0, max_side / max(w, h))
    if scale >= 1.0:
        return img
    return img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)


def to_jpeg(img: Image.Image, quality: int = 78) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=int(quality), optimize=False, subsampling=1)
    return buf.getvalue()


def capture(max_side: int = 1400, quality: int = 78, rect: tuple[int, int, int, int] | None = None) -> Shot:
    """Сделать снимок всего рабочего стола (все мониторы) и подготовить его для модели."""
    w = win()
    if rect is None:
        rect = w.virtual_rect()
    left, top, width, height = rect
    if width <= 0 or height <= 0:
        raise RuntimeError("Не удалось определить размер экрана")
    full = w.grab(left, top, width, height)
    img = downscale(full, max_side)
    jpeg = to_jpeg(img, quality)
    return Shot(img=img, jpeg=jpeg, full=full, rect=rect, ts=time.time())


# ---- мониторы --------------------------------------------------------------
class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                      ctypes.POINTER(_RECT), wintypes.LPARAM)
_MONITORINFOF_PRIMARY = 0x00000001


def list_monitors() -> list[dict]:
    """Все активные мониторы, отсортированные слева направо / сверху вниз.

    Каждый элемент: {"index": 1..N, "left", "top", "width", "height",
    "work": (l, t, r, b), "primary": bool, "device": r"\\\\.\\DISPLAY1"}.
    Индексы 1-based и стабильны, пока не изменилась конфигурация мониторов.
    """
    if sys.platform != "win32":
        return []
    ensure_dpi_aware()
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        found: list[dict] = []

        def _cb(hmon, _hdc, _rect, _lparam):
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                l, t, r, b = mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom
                wl, wt, wr, wb = mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom
                found.append({
                    "left": int(l), "top": int(t), "width": int(r - l), "height": int(b - t),
                    "work": (int(wl), int(wt), int(wr), int(wb)),
                    "primary": bool(mi.dwFlags & _MONITORINFOF_PRIMARY),
                    "device": str(mi.szDevice),
                })
            return True

        user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(_cb), 0)
        found.sort(key=lambda m: (m["top"], m["left"]))
        for i, m in enumerate(found, 1):
            m["index"] = i
        return found
    except Exception:
        return []


def monitor_rect(m: dict) -> tuple[int, int, int, int]:
    """(left, top, width, height) монитора — в формате Shot.rect."""
    return (int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"]))


def virtual_rect_of(monitors: list[dict] | None) -> tuple[int, int, int, int]:
    """Габаритный прямоугольник всех мониторов (или системный виртуальный экран)."""
    if monitors:
        l = min(int(m["left"]) for m in monitors)
        t = min(int(m["top"]) for m in monitors)
        r = max(int(m["left"]) + int(m["width"]) for m in monitors)
        b = max(int(m["top"]) + int(m["height"]) for m in monitors)
        if r > l and b > t:
            return (l, t, r - l, b - t)
    try:
        return win().virtual_rect()
    except Exception:
        return (0, 0, 0, 0)


def monitor_at(x: float, y: float, monitors: list[dict] | None) -> dict | None:
    """Монитор, в котором находится точка (x, y) в пикселях рабочего стола."""
    for m in monitors or []:
        if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
            return m
    return None


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    """Площадь пересечения двух прямоугольников (l, t, r, b)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def _foreground_rect() -> tuple[int, int, int, int] | None:
    """Экранный прямоугольник (l, t, r, b) активного окна; None, если окно свёрнуто."""
    if sys.platform != "win32":
        return None
    try:
        ensure_dpi_aware()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        hwnd = user32.GetForegroundWindow()
        if not hwnd or user32.IsIconic(hwnd):
            return None
        rc = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        if rc.right - rc.left <= 0 or rc.bottom - rc.top <= 0:
            return None
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        return None


def _cursor_xy() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        ensure_dpi_aware()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def pick_monitor(pin=None, monitors: list[dict] | None = None) -> dict | None:
    """Выбрать монитор для захвата.

    pin: int (1-based номер монитора) — закреплённый моделью/пользователем монитор;
         None — автоматически: монитор активного окна, иначе монитор под курсором,
         иначе основной (primary).
    """
    if monitors is None:
        monitors = list_monitors()
    if not monitors:
        return None
    if isinstance(pin, int):
        for m in monitors:
            if m["index"] == pin:
                return m
        # номер вне диапазона — не падаем, берём по кругу
        return monitors[(pin - 1) % len(monitors)]
    if isinstance(pin, str) and pin.isdigit():
        return pick_monitor(int(pin), monitors)
    fg = _foreground_rect()
    if fg is not None:
        best, best_area = None, 0
        for m in monitors:
            r = (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"])
            area = _overlap(fg, r)
            if area > best_area:
                best, best_area = m, area
        if best is not None:
            return best
    cur = _cursor_xy()
    if cur is not None:
        m = monitor_at(cur[0], cur[1], monitors)
        if m is not None:
            return m
    for m in monitors:
        if m.get("primary"):
            return m
    return monitors[0]


def thumb(img: Image.Image, size: tuple[int, int] = (160, 90)) -> Image.Image:
    """Маленькая серая картинка для быстрого сравнения «изменился ли экран»."""
    return img.convert("L").resize(size, Image.BILINEAR)


def changed_ratio(a: Image.Image, b: Image.Image, threshold: int = 16) -> float:
    """Доля пикселей, которые заметно изменились между двумя миниатюрами (0..1)."""
    if a.size != b.size:
        return 1.0
    diff = ImageChops.difference(a, b)
    hist = diff.histogram()
    changed = sum(hist[threshold:])
    total = a.size[0] * a.size[1]
    return changed / float(total or 1)


def mean_diff(a: Image.Image, b: Image.Image) -> float:
    if a.size != b.size:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


def is_screen_changed(before: Image.Image, after: Image.Image) -> bool:
    """Заметно ли изменился экран (порог ~0.2% пикселей миниатюры)."""
    return changed_ratio(before, after) > 0.002
