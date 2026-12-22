# -*- coding: utf-8 -*-
"""Трей-иконка Sky и скрытие консоли (Win32 через ctypes, без pystray).

Иконка создаётся средствами Pillow в ``%USERPROFILE%\\.sky\\tray.ico`` и
показывается в системной области уведомлений Windows. Меню по правому клику:

    Открыть Sky      — открыть веб-интерфейс в браузере
    Остановить       — экстренно остановить агента (как F12)
    Пауза / Продолжить — пауза или продолжение работы агента
    Выход            — завершить Sky

Консоль при запуске не открывается: Sky перезапускает себя под ``pythonw.exe``
(см. ``relaunch_hidden``/``has_console``/``pythonw_path``). Если это невозможно,
консольное окно скрывается через ``ShowWindow(GetConsoleWindow(), SW_HIDE)``;
при запуске с ``--console`` окно остаётся. ``GetConsoleWindow`` берётся из
kernel32, ``ShowWindow``/``MessageBoxW`` — из user32. Если трей создать не
удалось (например, нет рабочего стола), Sky продолжает работать как обычно.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 10

WM_CONTEXTMENU = 0x007B
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512
SW_HIDE = 0

CMD_OPEN = 1
CMD_STOP = 2
CMD_PAUSE = 3
CMD_EXIT = 4


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM)


def _user32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("user32", use_last_error=True)
    except Exception:
        return None


def _kernel32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:
        return None


def _shell32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("shell32", use_last_error=True)
    except Exception:
        return None


def make_tray_icon(path: Path | str) -> Path | None:
    """Нарисовать иконку Sky (круг с буквой S) и сохранить в .ico."""
    p = Path(path)
    try:
        if p.is_file() and p.stat().st_size > 0:
            return p
        from PIL import Image, ImageDraw, ImageFont

        size = 64
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((2, 2, size - 2, size - 2), fill=(24, 119, 242, 255))
        d.ellipse((8, 8, size - 8, size - 8), outline=(120, 200, 255, 255), width=3)
        font = None
        for name in ("segoeuib.ttf", "arialbd.ttf", "arial.ttf"):
            try:
                font = ImageFont.truetype(name, 40)
                break
            except Exception:
                font = None
        if font is None:
            font = ImageFont.load_default()
        try:
            box = d.textbbox((0, 0), "S", font=font)
            tw, th = box[2] - box[0], box[3] - box[1]
            d.text(((size - tw) / 2 - box[0], (size - th) / 2 - box[1]), "S", font=font, fill=(255, 255, 255, 255))
        except Exception:
            d.text((20, 12), "S", fill=(255, 255, 255, 255), font=font)
        p.parent.mkdir(parents=True, exist_ok=True)
        img.save(p, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
        return p
    except Exception:
        return None


def _console_hwnd() -> int:
    """HWND консольного окна текущего процесса (0, если консоли нет)."""
    k = _kernel32()
    if k is None:
        return 0
    try:
        k.GetConsoleWindow.restype = wintypes.HWND
        return int(k.GetConsoleWindow() or 0)
    except Exception:
        return 0


def hide_console() -> bool:
    """Скрыть консольное окно текущего процесса."""
    u = _user32()
    hwnd = _console_hwnd()
    if u is None or not hwnd:
        return False
    try:
        u.ShowWindow(hwnd, SW_HIDE)
        return True
    except Exception:
        return False


def show_console() -> bool:
    u = _user32()
    hwnd = _console_hwnd()
    if u is None or not hwnd:
        return False
    try:
        u.ShowWindow(hwnd, 5)  # SW_SHOW
        return True
    except Exception:
        return False


def has_console() -> bool:
    """Есть ли у текущего процесса видимое консольное окно."""
    hwnd = _console_hwnd()
    if not hwnd:
        return False
    u = _user32()
    if u is None:
        return True
    try:
        return bool(u.IsWindowVisible(hwnd))
    except Exception:
        return True


def pythonw_path() -> Path | None:
    """Путь к pythonw.exe рядом с текущим интерпретатором (None, если его нет)."""
    try:
        exe = Path(sys.executable)
    except Exception:
        return None
    cand = exe.with_name("pythonw.exe")
    try:
        if cand.is_file():
            return cand
    except Exception:
        pass
    return None


def relaunch_hidden(exe, script, args=(), cwd=None) -> bool:
    """Перезапустить скрипт без консольного окна (отсоединённый процесс)."""
    if sys.platform != "win32":
        return False
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        env = dict(os.environ)
        env["SKY_NO_RELAUNCH"] = "1"
        subprocess.Popen(
            [str(exe), str(script), *[str(a) for a in args]],
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags, close_fds=True, env=env,
        )
        return True
    except Exception:
        return False


def message_box(text: str, title: str = "Sky", error: bool = False) -> bool:
    """Показать окно-сообщение Windows (для ошибок, когда консоли нет)."""
    u = _user32()
    if u is None:
        return False
    try:
        flags = 0x00000010 if error else 0x00000040  # MB_ICONERROR / MB_ICONINFORMATION
        u.MessageBoxW(None, str(text), str(title), flags)
        return True
    except Exception:
        return False


class TrayIcon(threading.Thread):
    """Иконка в системном трее с меню (поток с циклом сообщений Windows)."""

    def __init__(self, url: str, *, on_open=None, on_stop=None, on_pause=None, on_exit=None,
                 icon_path: Path | str | None = None, tooltip: str = "Sky — ИИ-агент",
                 pause_label: str = "Пауза / Продолжить", open_label: str = "Открыть Sky",
                 stop_label: str = "Остановить", exit_label: str = "Выход",
                 balloon: str = "") -> None:
        super().__init__(name="sky-tray", daemon=True)
        self.url = url
        self.on_open = on_open or (lambda: webbrowser.open(self.url))
        self.on_stop = on_stop
        self.on_pause = on_pause
        self.on_exit = on_exit
        self.icon_path = Path(icon_path) if icon_path else None
        self.tooltip = tooltip[:127]
        self.balloon = balloon
        self.pause_label = pause_label
        self.open_label = open_label
        self.stop_label = stop_label
        self.exit_label = exit_label
        self._ready = threading.Event()
        self._stop_ev = threading.Event()
        self._tid = 0
        self._hwnd = None
        self._user32 = None
        self._shell32 = None
        self._nid = None
        self._wndproc = None
        self._icon = None
        self._class_name = f"SkyTrayWindow_{id(self)}"
        self._ok = False
        self._error = ""

    # ---- публичный API ---------------------------------------------------
    @property
    def ok(self) -> bool:
        return self._ok

    @property
    def error(self) -> str:
        return self._error

    def wait_ready(self, timeout: float = 2.0) -> bool:
        self._ready.wait(timeout)
        return self._ok

    def set_tooltip(self, text: str) -> None:
        self.tooltip = str(text)[:127]
        self._modify(NIF_TIP, tip=self.tooltip)

    def notify(self, title: str, text: str) -> None:
        """Показать всплывающее уведомление Windows."""
        self._modify(NIF_INFO, info=str(text)[:255], title=str(title)[:63])

    def shutdown(self) -> None:
        self._stop_ev.set()
        tid = self._tid
        u = self._user32
        if tid and u is not None:
            try:
                u.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass

    # ---- Win32 -----------------------------------------------------------
    def _modify(self, flags: int, tip: str | None = None, info: str | None = None,
                title: str | None = None) -> None:
        u = self._shell32
        if u is None or self._nid is None:
            return
        try:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = flags
            if tip is not None:
                nid.szTip = tip
            if info is not None:
                nid.szInfo = info
                nid.szInfoTitle = title or "Sky"
                nid.dwInfoFlags = 0x00000001  # NIIF_INFO
            u.Shell_NotifyIconW.restype = wintypes.BOOL
            u.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def _show_menu(self, hwnd) -> None:
        u = self._user32
        if u is None:
            return
        try:
            menu = u.CreatePopupMenu()
            if not menu:
                return
            u.AppendMenuW(menu, MF_STRING, CMD_OPEN, self.open_label)
            if self.on_stop is not None:
                u.AppendMenuW(menu, MF_STRING, CMD_STOP, self.stop_label)
            if self.on_pause is not None:
                u.AppendMenuW(menu, MF_STRING, CMD_PAUSE, self.pause_label)
            if self.on_exit is not None:
                u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                u.AppendMenuW(menu, MF_STRING, CMD_EXIT, self.exit_label)
            pt = _POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(hwnd)
            cmd = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_RETURNCMD,
                                   pt.x, pt.y, 0, hwnd, None)
            u.PostMessageW(hwnd, WM_NULL, 0, 0)
            u.DestroyMenu(menu)
            if cmd:
                self._command(int(cmd))
        except Exception as e:  # noqa: BLE001
            self._error = str(e)

    def _command(self, cmd: int) -> None:
        try:
            if cmd == CMD_OPEN:
                self.on_open()
            elif cmd == CMD_STOP and self.on_stop:
                self.on_stop()
            elif cmd == CMD_PAUSE and self.on_pause:
                self.on_pause()
            elif cmd == CMD_EXIT and self.on_exit:
                self.on_exit()
        except Exception as e:  # noqa: BLE001
            self._error = str(e)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                elif lparam == WM_LBUTTONDBLCLK:
                    self._command(CMD_OPEN)
                return 0
            if msg == WM_COMMAND:
                self._command(int(wparam) & 0xFFFF)
                return 0
            if msg == WM_CLOSE:
                return 0
            if msg == WM_DESTROY:
                return 0
        except Exception:  # noqa: BLE001
            pass
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:  # noqa: C901
        if sys.platform != "win32":
            self._error = "not windows"
            self._ready.set()
            return
        try:
            u = _user32()
            sh = _shell32()
            if u is None or sh is None:
                self._error = "user32/shell32 unavailable"
                self._ready.set()
                return
            self._user32 = u
            self._shell32 = sh
            try:
                self._tid = int(ctypes.windll.kernel32.GetCurrentThreadId())
            except Exception:
                self._tid = 0
            u.DefWindowProcW.restype = ctypes.c_void_p
            u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u.CreateWindowExW.restype = wintypes.HWND
            u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                          wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                          wintypes.HINSTANCE, wintypes.LPVOID]
            u.TrackPopupMenu.restype = wintypes.BOOL
            u.GetCursorPos.restype = wintypes.BOOL
            u.GetMessageW.restype = ctypes.c_int
            self._wndproc = _WNDPROC(self._wndproc_impl)
            hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = ctypes.cast(self._wndproc, ctypes.c_void_p)
            wc.hInstance = hinst
            wc.lpszClassName = self._class_name
            if not u.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.get_last_error()
                # класс мог остаться от прошлого экземпляра — это не ошибка
                if not u.FindWindowW(self._class_name, None):
                    self._error = f"RegisterClassExW failed: {err}"
                    self._ready.set()
                    return
            hwnd = u.CreateWindowExW(0, self._class_name, "Sky", 0, 0, 0, 0, 0,
                                     None, None, hinst, None)
            if not hwnd:
                self._error = f"CreateWindowExW failed: {ctypes.get_last_error()}"
                self._ready.set()
                return
            self._hwnd = hwnd

            hicon = None
            if self.icon_path and self.icon_path.is_file():
                u.LoadImageW.restype = wintypes.HANDLE
                hicon = u.LoadImageW(None, str(self.icon_path), IMAGE_ICON, 0, 0,
                                     LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if not hicon:
                u.LoadIconW.restype = wintypes.HANDLE
                hicon = u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
            self._icon = hicon

            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY
            nid.hIcon = hicon
            nid.szTip = self.tooltip
            self._nid = nid
            sh.Shell_NotifyIconW.restype = wintypes.BOOL
            if not sh.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                self._error = f"Shell_NotifyIconW failed: {ctypes.get_last_error()}"
                self._ready.set()
                u.DestroyWindow(hwnd)
                return
            self._ok = True
            self._ready.set()
            if self.balloon:
                self.notify("Sky", self.balloon)

            msg = wintypes.MSG()
            while not self._stop_ev.is_set():
                r = u.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:  # noqa: BLE001
            self._error = str(e)
            self._ready.set()
        finally:
            try:
                if self._shell32 is not None and self._nid is not None:
                    self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            try:
                if self._user32 is not None and self._hwnd:
                    self._user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
