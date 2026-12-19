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

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
VK_P = ord("P")

HK_STOP = 1
HK_PAUSE = 2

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
        msg = wintypes.MSG()
        try:
            while True:
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    try:
                        if int(msg.wParam) == HK_STOP:
                            self.on_stop()
                        elif int(msg.wParam) == HK_PAUSE:
                            self.on_pause()
                    except Exception:
                        pass
        finally:
            try:
                if self.stop_ok:
                    user32.UnregisterHotKey(None, HK_STOP)
                if self.pause_ok:
                    user32.UnregisterHotKey(None, HK_PAUSE)
            except Exception:
                pass

    def wait_ready(self, timeout: float = 2.0) -> None:
        self._ready.wait(timeout)

    def shutdown(self) -> None:
        tid = self._tid
        if tid and self._user32 is not None:
            try:
                self._user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
