# -*- coding: utf-8 -*-
"""Шифрование секретов (API-ключ) средствами Windows DPAPI.

Ключ шифруется для текущего пользователя Windows (CryptProtectData): файл
config.json можно копировать на другой диск/компьютер, но прочитать ключ
сможет только тот же пользователь на том же компьютере. Расшифровка не
требует пароля — Windows сама привязывает данные к учётной записи.

На диске хранится строка с префиксом ``dpapi:`` и base64-зашифрованными
байтами. Старые открытые ключи (без префикса) продолжают читаться как есть
и шифруются при следующем сохранении.
"""

from __future__ import annotations

import base64
import sys

PREFIX = "dpapi:"

# CRYPTPROTECT_UI_FORBIDDEN
_UI_FORBIDDEN = 0x01


class _DataBlob(__import__("ctypes").Structure):
    pass


import ctypes  # noqa: E402
from ctypes import wintypes  # noqa: E402

_DataBlob._fields_ = [
    ("cbData", wintypes.DWORD),
    ("pbData", ctypes.POINTER(ctypes.c_char)),
]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob()
    blob.cbData = len(data)
    blob.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    return blob, buf


def _crypt32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("crypt32", use_last_error=True)
    except Exception:
        return None


def _kernel32():
    try:
        return ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:
        return None


def _dpapi(data: bytes, *, protect: bool) -> bytes | None:
    crypt32 = _crypt32()
    kernel32 = _kernel32()
    if crypt32 is None or kernel32 is None:
        return None
    blob_in, _buf = _blob(data)
    blob_out = _DataBlob()
    try:
        if protect:
            ok = crypt32.CryptProtectData(
                ctypes.byref(blob_in), None, None, None, None, _UI_FORBIDDEN,
                ctypes.byref(blob_out),
            )
        else:
            ok = crypt32.CryptUnprotectData(
                ctypes.byref(blob_in), None, None, None, None, _UI_FORBIDDEN,
                ctypes.byref(blob_out),
            )
        if not ok:
            return None
        try:
            size = int(blob_out.cbData)
            if size <= 0 or not blob_out.pbData:
                return b""
            return ctypes.string_at(blob_out.pbData, size)
        finally:
            if blob_out.pbData:
                kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def protect(text: str) -> str:
    """Зашифровать строку для хранения на диске. При сбое — вернуть как есть."""
    if not text:
        return ""
    if text.startswith(PREFIX):
        return text
    enc = _dpapi(text.encode("utf-8"), protect=True)
    if enc is None:
        return text
    return PREFIX + base64.b64encode(enc).decode("ascii")


def unprotect(value: str) -> str:
    """Расшифровать строку с диска. Открытый текст возвращается как есть.

    Если расшифровать не удалось (другой пользователь/компьютер) — вернуть
    пустую строку: ключ придётся ввести заново.
    """
    s = str(value or "")
    if not s:
        return ""
    if not s.startswith(PREFIX):
        return s
    try:
        raw = base64.b64decode(s[len(PREFIX):].encode("ascii"))
    except Exception:
        return ""
    dec = _dpapi(raw, protect=False)
    if dec is None:
        return ""
    try:
        return dec.decode("utf-8")
    except Exception:
        return ""


def is_encrypted(value: str) -> bool:
    return str(value or "").startswith(PREFIX)
