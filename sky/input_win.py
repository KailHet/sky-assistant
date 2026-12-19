# -*- coding: utf-8 -*-
"""Ввод в Windows: мышь, клавиатура, буфер обмена, запуск программ и команд.

Все события инъецируются через SendInput и помечаются нашим тегом
dwExtraInfo = OUR_TAG, чтобы их можно было отличить от «настоящего» ввода.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

from .keys import VK, EXTENDED_VKS, is_modifier, pretty_key
from .screen import ensure_dpi_aware

OUR_TAG = 0x05C7D1FE  # метка наших синтетических событий

# ---- константы Win32 -------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120
_BTN_DOWN = {"left": MOUSEEVENTF_LEFTDOWN, "right": MOUSEEVENTF_RIGHTDOWN, "middle": MOUSEEVENTF_MIDDLEDOWN}
_BTN_UP = {"left": MOUSEEVENTF_LEFTUP, "right": MOUSEEVENTF_RIGHTUP, "middle": MOUSEEVENTF_MIDDLEUP}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _load_user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    u.SendInput.restype = wintypes.UINT
    u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    u.MapVirtualKeyW.restype = wintypes.UINT
    return u


class _Input:
    """Обёртка над SendInput с учётом зажатых клавиш/кнопок."""

    def __init__(self) -> None:
        ensure_dpi_aware()
        self.user32 = _load_user32()
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._lock = threading.RLock()
        self.held_keys: list[str] = []
        self.held_mouse: set[str] = set()

    # ---- низкий уровень --------------------------------------------------
    def _send(self, items: list[INPUT]) -> None:
        if not items:
            return
        n = len(items)
        arr = (INPUT * n)(*items)
        sent = self.user32.SendInput(n, arr, ctypes.sizeof(INPUT))
        if sent != n:
            err = ctypes.get_last_error()
            raise RuntimeError(f"SendInput заблокирован (отправлено {sent} из {n}, ошибка {err})")

    @staticmethod
    def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.mi = MOUSEINPUT(dx, dy, ctypes.c_uint32(data & 0xFFFFFFFF).value, flags, 0, OUR_TAG)
        return inp

    @staticmethod
    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(vk, scan, flags, 0, OUR_TAG)
        return inp

    # ---- координаты ------------------------------------------------------
    def _virtual_rect(self) -> tuple[int, int, int, int]:
        from .screen import win
        return win().virtual_rect()

    def _abs(self, x: float, y: float) -> tuple[int, int]:
        """Физические пиксели -> нормализованные 0..65535 для виртуального стола."""
        left, top, width, height = self._virtual_rect()
        nx = int(round((x - left) * 65535.0 / max(1, width - 1)))
        ny = int(round((y - top) * 65535.0 / max(1, height - 1)))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def cursor_pos(self) -> tuple[int, int]:
        from .screen import win
        return win().cursor_pos()

    # ---- мышь ------------------------------------------------------------
    def move_to(self, x: float, y: float, settle: float = 0.02) -> None:
        with self._lock:
            nx, ny = self._abs(x, y)
            self._send([self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny)])
            # крошечное относительное движение «оживляет» hover-эффекты в некоторых приложениях
            self._send([self._mouse(MOUSEEVENTF_MOVE, 1, 0), self._mouse(MOUSEEVENTF_MOVE, -1, 0)])
        if settle:
            time.sleep(settle)

    def _button_events(self, button: str, down: bool) -> INPUT:
        return self._mouse(_BTN_DOWN[button] if down else _BTN_UP[button])

    def button_down(self, button: str = "left") -> None:
        button = button if button in _BTN_DOWN else "left"
        with self._lock:
            self._send([self._button_events(button, True)])
            self.held_mouse.add(button)

    def button_up(self, button: str = "left") -> None:
        button = button if button in _BTN_DOWN else "left"
        with self._lock:
            self._send([self._button_events(button, False)])
            self.held_mouse.discard(button)

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.move_to(x, y, settle=0.03)
        for i in range(max(1, count)):
            with self._lock:
                self._send([self._button_events(button, True)])
                time.sleep(0.02)
                self._send([self._button_events(button, False)])
            if i + 1 < count:
                time.sleep(0.07)

    def drag(self, x1: float, y1: float, x2: float, y2: float, button: str = "left", steps: int = 18) -> None:
        self.move_to(x1, y1, settle=0.05)
        self.button_down(button)
        time.sleep(0.06)
        try:
            for i in range(1, steps + 1):
                t = i / steps
                x = x1 + (x2 - x1) * t
                y = y1 + (y2 - y1) * t
                nx, ny = self._abs(x, y)
                with self._lock:
                    self._send([self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny)])
                time.sleep(0.012)
            time.sleep(0.05)
        finally:
            self.button_up(button)

    def scroll(self, x: float, y: float, dx: int, dy: int) -> None:
        self.move_to(x, y, settle=0.04)
        with self._lock:
            events: list[INPUT] = []
            # положительный dy — вниз (к пользователю), как в колесе мыши
            if dy:
                events.append(self._mouse(MOUSEEVENTF_WHEEL, data=-int(dy) * WHEEL_DELTA))
            if dx:
                events.append(self._mouse(MOUSEEVENTF_HWHEEL, data=int(dx) * WHEEL_DELTA))
            self._send(events)

    # ---- клавиатура ------------------------------------------------------
    @staticmethod
    def _vk_flags(vk: int) -> int:
        return KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0

    def _key_down(self, key: str) -> None:
        """Нажать клавишу по каноническому имени (без учёта зажатых модификаторов)."""
        with self._lock:
            if key == "+":
                # «+» = Shift + клавиша «=»
                self._send([self._key(VK["shift"], 0, self._vk_flags(VK["shift"])),
                            self._key(VK["="], 0, self._vk_flags(VK["="]))])
                return
            vk = VK[key]
            self._send([self._key(vk, 0, self._vk_flags(vk))])

    def _key_up(self, key: str) -> None:
        with self._lock:
            if key == "+":
                self._send([self._key(VK["="], 0, self._vk_flags(VK["="]) | KEYEVENTF_KEYUP),
                            self._key(VK["shift"], 0, self._vk_flags(VK["shift"]) | KEYEVENTF_KEYUP)])
                return
            vk = VK[key]
            self._send([self._key(vk, 0, self._vk_flags(vk) | KEYEVENTF_KEYUP)])

    def hold(self, key: str) -> None:
        if key not in VK and key != "+":
            raise ValueError(f"неизвестная клавиша «{key}»")
        with self._lock:
            if key not in self.held_keys:
                self._key_down(key)
                self.held_keys.append(key)

    def release(self, key: str) -> None:
        if key not in VK and key != "+":
            raise ValueError(f"неизвестная клавиша «{key}»")
        with self._lock:
            if key in self.held_keys:
                self._key_up(key)
                self.held_keys.remove(key)

    def press_combo(self, keys: list[str]) -> None:
        """Нажать комбинацию, например ['ctrl', 'shift', 't'] или ['ctrl', '+']."""
        if not keys:
            return
        with self._lock:
            mods = [k for k in keys[:-1] if is_modifier(k)]
            final = keys[-1]
            rest = [k for k in keys[:-1] if not is_modifier(k)]
            pressed: list[str] = []
            try:
                for m in mods:
                    self._key_down(m)
                    pressed.append(m)
                    time.sleep(0.012)
                for k in rest:
                    self._key_down(k)
                    pressed.append(k)
                    time.sleep(0.012)
                # финальная клавиша: если она уже зажата как модификатор — просто отпускаем
                if final in pressed:
                    pressed.remove(final)
                    self._key_up(final)
                else:
                    self._key_down(final)
                    time.sleep(0.03)
                    self._key_up(final)
                time.sleep(0.02)
            finally:
                for k in reversed(pressed):
                    try:
                        self._key_up(k)
                    except Exception:
                        pass
                    time.sleep(0.01)

    def type_text(self, text: str, gap: float = 0.008) -> None:
        """Напечатать текст через KEYEVENTF_UNICODE (работает с любой раскладкой)."""
        if not text:
            return
        # UTF-16 с surrogatepass, чтобы корректно отправлять эмодзи
        data = text.encode("utf-16-le", errors="surrogatepass")
        units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
        with self._lock:
            batch: list[INPUT] = []
            for unit in units:
                if unit == 0x0A:  # \n -> Enter
                    batch.append(self._key(VK["return"], 0, self._vk_flags(VK["return"])))
                    batch.append(self._key(VK["return"], 0, self._vk_flags(VK["return"]) | KEYEVENTF_KEYUP))
                elif unit == 0x09:  # \t -> Tab
                    batch.append(self._key(VK["tab"], 0, 0))
                    batch.append(self._key(VK["tab"], 0, KEYEVENTF_KEYUP))
                elif unit == 0x0D:
                    continue
                else:
                    batch.append(self._key(0, unit, KEYEVENTF_UNICODE))
                    batch.append(self._key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
                if len(batch) >= 32:
                    self._send(batch)
                    batch = []
                    time.sleep(gap)
            if batch:
                self._send(batch)

    def release_all(self) -> None:
        """Аварийно отпустить всё, что могло остаться зажатым."""
        with self._lock:
            for k in list(reversed(self.held_keys)):
                try:
                    self._key_up(k)
                except Exception:
                    pass
            self.held_keys.clear()
            for b in list(self.held_mouse):
                try:
                    self._send([self._button_events(b, False)])
                except Exception:
                    pass
            self.held_mouse.clear()

    def state(self) -> dict:
        with self._lock:
            return {"keys": [pretty_key(k) for k in self.held_keys], "mouse": sorted(self.held_mouse)}

    # ---- буфер обмена ----------------------------------------------------
    def clipboard_set(self, text: str) -> None:
        """Положить Unicode-текст в буфер обмена Windows."""
        k = self.kernel32
        u = self.user32
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        u.CloseClipboard.restype = wintypes.BOOL

        GMEM_MOVEABLE = 0x0002
        CF_UNICODETEXT = 13
        raw = (text + "\0").encode("utf-16-le")
        opened = False
        for _ in range(10):
            if u.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.03)
        if not opened:
            raise RuntimeError("Не удалось открыть буфер обмена (занят другой программой)")
        try:
            u.EmptyClipboard()
            hmem = k.GlobalAlloc(GMEM_MOVEABLE, len(raw))
            if not hmem:
                raise RuntimeError("GlobalAlloc не выделил память")
            ptr = k.GlobalLock(hmem)
            if not ptr:
                raise RuntimeError("GlobalLock не заблокировал память")
            try:
                ctypes.memmove(ptr, raw, len(raw))
            finally:
                k.GlobalUnlock(hmem)
            if not u.SetClipboardData(CF_UNICODETEXT, hmem):
                k.GlobalFree(hmem)
                raise RuntimeError("SetClipboardData не поместил текст в буфер обмена")
        finally:
            u.CloseClipboard()


_inp: _Input | None = None
_inp_lock = threading.Lock()


def inp() -> _Input:
    global _inp
    with _inp_lock:
        if _inp is None:
            _inp = _Input()
        return _inp


# ---- запуск программ и команд ----------------------------------------------

def open_target(target: str) -> str:
    """Открыть URL, файл, папку или приложение. Возвращает описание результата."""
    t = (target or "").strip().strip('"')
    if not t:
        raise ValueError("пустая цель для open")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    res = shell32.ShellExecuteW(None, "open", t, None, None, 1)
    if res is not None and int(res) > 32:
        return f"open ok: {t}"
    # запасной вариант
    try:
        os.startfile(t)  # type: ignore[attr-defined]
        return f"open ok: {t}"
    except Exception as e:
        raise RuntimeError(f"Не удалось открыть «{t}»: {e}")


def run_command(cmdline: str, timeout: float = 8.0) -> dict:
    """Выполнить команду через cmd.exe и вернуть результат (или признак, что она ещё работает)."""
    if not (cmdline or "").strip():
        raise ValueError("пустая команда")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        cmdline,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    chunks: list[bytes] = []

    def reader() -> None:
        try:
            assert proc.stdout is not None
            while True:
                data = proc.stdout.read(4096)
                if not data:
                    break
                if sum(len(c) for c in chunks) < 64_000:
                    chunks.append(data)
        except Exception:
            pass

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    try:
        code = proc.wait(timeout=timeout)
        th.join(timeout=1.0)
        output = b"".join(chunks).decode("utf-8", errors="replace")
        try:
            # cmd в русской Windows часто выдаёт cp866
            raw = b"".join(chunks)
            try:
                output = raw.decode("utf-8")
            except UnicodeDecodeError:
                output = raw.decode("cp866", errors="replace")
        except Exception:
            pass
        return {"ok": code == 0, "code": code, "pid": proc.pid, "running": False,
                "output": output[:8000].strip()}
    except subprocess.TimeoutExpired:
        return {"ok": True, "code": None, "pid": proc.pid, "running": True,
                "output": b"".join(chunks).decode("cp866", errors="replace")[:4000].strip()}
