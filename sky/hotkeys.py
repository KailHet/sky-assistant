# -*- coding: utf-8 -*-
"""Глобальные горячие клавиши: F12 — стоп, Ctrl+Alt+P — пауза/продолжить.

Если основная комбинация уже занята другой программой (RegisterHotKey вернёт ошибку
1409), перебираются запасные комбинации из STOP_CANDIDATES / PAUSE_CANDIDATES.
Фактически занятые комбинации доступны в полях stop_combo / pause_combo.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .keys import MODIFIERS, VK, parse_combo

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000
WM_SKY_DYN = WM_APP + 1
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
VK_P = ord("P")

HK_STOP = 1
HK_PAUSE = 2
HK_DYN_BASE = 100

_MOD_BITS = {
    "ctrl": MOD_CONTROL, "rctrl": MOD_CONTROL,
    "shift": MOD_SHIFT, "rshift": MOD_SHIFT,
    "alt": MOD_ALT, "ralt": MOD_ALT,
    "win": 0x0008, "rwin": 0x0008,  # MOD_WIN
}


def combo_to_hotkey(combo: str) -> tuple[int, int] | None:
    """'ctrl+alt+1' -> (mods, vk) для RegisterHotKey; None — некорректная комбинация."""
    try:
        keys = parse_combo(combo, "en")
    except ValueError:
        return None
    mods = 0
    vk = None
    for k in keys:
        if k in MODIFIERS:
            mods |= _MOD_BITS.get(k, 0)
        else:
            if k == "+":
                vk = VK.get("=")
                mods |= MOD_SHIFT
            else:
                vk = VK.get(k)
    if vk is None:
        return None
    return mods, vk

# Основные комбинации и запасные (если основная уже занята другой программой)
STOP_CANDIDATES = [
    (MOD_NOREPEAT, VK_F12, "F12"),
    (MOD_NOREPEAT | MOD_CONTROL | MOD_ALT, ord("Q"), "Ctrl+Alt+Q"),
    (MOD_NOREPEAT | MOD_CONTROL | MOD_SHIFT, VK_F12, "Ctrl+Shift+F12"),
]
PAUSE_CANDIDATES = [
    (MOD_NOREPEAT | MOD_CONTROL | MOD_ALT, VK_P, "Ctrl+Alt+P"),
    (MOD_NOREPEAT | MOD_CONTROL | MOD_SHIFT, VK_P, "Ctrl+Shift+P"),
    (MOD_NOREPEAT | MOD_CONTROL | MOD_ALT, 0x13, "Ctrl+Alt+Pause"),  # VK_PAUSE
]


class Hotkeys(threading.Thread):
    def __init__(self, on_stop, on_pause) -> None:
        super().__init__(daemon=True, name="sky-hotkeys")
        self.on_stop = on_stop
        self.on_pause = on_pause
        self._ready = threading.Event()
        self._tid: int | None = None
        self.stop_ok = False
        self.pause_ok = False
        self.stop_combo = ""
        self.pause_combo = ""
        self._user32 = None
        self._dyn_lock = threading.Lock()
        self._dyn_specs: list[tuple[str, object]] = []
        self._dyn_reg: dict[int, object] = {}
        self._dyn_next = HK_DYN_BASE
        self._dyn_status: dict[str, bool] = {}

    def run(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._user32 = user32
            user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._tid = kernel32.GetCurrentThreadId()
            for mods, vk, label in STOP_CANDIDATES:
                if user32.RegisterHotKey(None, HK_STOP, mods, vk):
                    self.stop_ok = True
                    self.stop_combo = label
                    break
            for mods, vk, label in PAUSE_CANDIDATES:
                if user32.RegisterHotKey(None, HK_PAUSE, mods, vk):
                    self.pause_ok = True
                    self.pause_combo = label
                    break
        except Exception:
            self._ready.set()
            return
        self._ready.set()
        self._apply_dynamic(user32)
        msg = wintypes.MSG()
        try:
            while True:
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                if msg.message == WM_SKY_DYN:
                    self._apply_dynamic(user32)
                    continue
                if msg.message == WM_HOTKEY:
                    try:
                        hid = int(msg.wParam)
                        if hid == HK_STOP:
                            self.on_stop()
                        elif hid == HK_PAUSE:
                            self.on_pause()
                        elif hid in self._dyn_reg:
                            cb = self._dyn_reg[hid]
                            cb()  # type: ignore[operator]
                    except Exception:
                        pass
        finally:
            try:
                if self.stop_ok:
                    user32.UnregisterHotKey(None, HK_STOP)
                if self.pause_ok:
                    user32.UnregisterHotKey(None, HK_PAUSE)
                for hid in list(self._dyn_reg):
                    user32.UnregisterHotKey(None, hid)
            except Exception:
                pass

    def wait_ready(self, timeout: float = 2.0) -> None:
        self._ready.wait(timeout)

    # ---- динамические горячие клавиши (триггеры пресетов) -----------------
    def set_dynamic(self, specs: list[tuple[str, object]]) -> None:
        """Задать список (combo, callback) для триггеров-пресетов (потокобезопасно)."""
        with self._dyn_lock:
            self._dyn_specs = [(str(c or "").strip(), cb) for c, cb in (specs or []) if str(c or "").strip()]
        tid = self._tid
        if tid and self._user32 is not None:
            try:
                self._user32.PostThreadMessageW(tid, WM_SKY_DYN, 0, 0)
            except Exception:
                pass

    def dynamic_status(self) -> dict[str, bool]:
        with self._dyn_lock:
            return dict(self._dyn_status)

    def _apply_dynamic(self, user32) -> None:
        with self._dyn_lock:
            specs = list(self._dyn_specs)
        for hid in list(self._dyn_reg):
            try:
                user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._dyn_reg.clear()
        status: dict[str, bool] = {}
        hid = HK_DYN_BASE
        for combo, cb in specs:
            hk = combo_to_hotkey(combo)
            ok = False
            if hk is not None:
                mods, vk = hk
                try:
                    if user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                        self._dyn_reg[hid] = cb
                        ok = True
                        hid += 1
                except Exception:
                    ok = False
            status[combo] = ok
        with self._dyn_lock:
            self._dyn_status = status

    def shutdown(self) -> None:
        tid = self._tid
        if tid and self._user32 is not None:
            try:
                self._user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
