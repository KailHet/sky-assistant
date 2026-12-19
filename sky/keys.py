# -*- coding: utf-8 -*-
"""Имена клавиш и комбинаций (канонические имена -> виртуальные коды Windows)."""

from __future__ import annotations

from . import i18n

# Канонические имена клавиш -> виртуальный код (VK_*)
VK: dict[str, int] = {}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK[_ch] = ord(_ch.upper())
for _ch in "0123456789":
    VK[_ch] = ord(_ch)

VK.update({
    "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA,
    "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "space": 0x20, "tab": 0x09, "return": 0x0D,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "escape": 0x1B,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "capslock": 0x14, "printscreen": 0x2C, "pause": 0x13, "apps": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91,
    "ctrl": 0xA2, "rctrl": 0xA3, "shift": 0xA0, "rshift": 0xA1,
    "alt": 0xA4, "ralt": 0xA5, "win": 0x5B, "rwin": 0x5C,
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
    "mediaplaypause": 0xB3, "medianext": 0xB0, "mediaprev": 0xB1,
})
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x70 + (_i - 1)

# «Плюс» на клавиатуре — это = с зажатым Shift; обрабатывается отдельно.
MODIFIERS = frozenset({"ctrl", "rctrl", "shift", "rshift", "alt", "ralt", "win", "rwin"})

EXTENDED_VKS = frozenset({
    0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28,
    0x90, 0x2C, 0x91, 0x5B, 0x5C, 0xA3, 0xA5, 0x5D, 0xB3, 0xB0, 0xB1,
})

ALIASES: dict[str, str] = {
    "enter": "return", "esc": "escape", "del": "delete", "ins": "insert",
    "pgup": "pageup", "pgdn": "pagedown", "pagedn": "pagedown",
    "control": "ctrl", "ctl": "ctrl", "leftctrl": "ctrl", "leftcontrol": "ctrl",
    "rightctrl": "rctrl", "rightcontrol": "rctrl",
    "option": "alt", "leftalt": "alt", "rightalt": "ralt",
    "leftshift": "shift", "rightshift": "rshift",
    "windows": "win", "windowskey": "win", "super": "win", "meta": "win",
    "cmd": "win", "command": "win", "leftwin": "win", "rightwin": "rwin",
    "bksp": "backspace", "back": "backspace", "spacebar": "space",
    "prtsc": "printscreen", "prtscr": "printscreen", "print": "printscreen",
    "caps": "capslock", "capslk": "capslock",
    "return/enter": "return", "numenter": "return",
    "plus": "+", "add": "+",
}

# Красивые названия для интерфейса и подсказок модели
PRETTY: dict[str, str] = {
    "ctrl": "Ctrl", "rctrl": "Right Ctrl", "shift": "Shift", "rshift": "Right Shift",
    "alt": "Alt", "ralt": "Right Alt", "win": "Win", "rwin": "Right Win",
    "return": "Enter", "escape": "Esc", "backspace": "Backspace", "delete": "Del",
    "insert": "Insert", "pageup": "PageUp", "pagedown": "PageDown", "space": "Space",
    "tab": "Tab", "capslock": "CapsLock", "printscreen": "PrintScreen", "apps": "Menu",
    "+": "+",
}


def normalize_key(name: str) -> str | None:
    """Привести имя клавиши к каноническому виду; None, если клавиша неизвестна."""
    if not name:
        return None
    k = name.strip().lower()
    k = k.strip("`'\"")
    if k in ALIASES:
        k = ALIASES[k]
    if k == "+":
        return "+"
    if k in VK:
        return k
    if len(k) == 1 and k in VK:
        return k
    return None


def is_modifier(key: str) -> bool:
    return key in MODIFIERS


def parse_combo(combo: str, lang: str | None = None) -> list[str]:
    """'ctrl+shift+t' -> ['ctrl', 'shift', 't']. Бросает ValueError на ерунде."""
    text = (combo or "").strip().strip("`").strip()
    if not text:
        raise ValueError(i18n.translate(lang or i18n.current_language(), "server.key_empty_combo"))
    # «ctrl++» означает Ctrl и клавишу «+»
    if text.endswith("++"):
        parts = [p for p in text[:-2].split("+") if p.strip() != ""] + ["+"]
    else:
        parts = [p for p in text.split("+")]
    keys: list[str] = []
    for part in parts:
        p = part.strip()
        if not p:
            raise ValueError(i18n.translate(lang or i18n.current_language(), "server.key_bad_combo", {"combo": combo}))
        k = normalize_key(p)
        if k is None:
            raise ValueError(i18n.translate(lang or i18n.current_language(), "server.key_unknown", {"key": p}))
        keys.append(k)
    return keys


def pretty_key(key: str) -> str:
    if key in PRETTY:
        return PRETTY[key]
    if len(key) == 1:
        return key.upper()
    return key[:1].upper() + key[1:]


def pretty_combo(keys: list[str]) -> str:
    return "+".join(pretty_key(k) for k in keys)
