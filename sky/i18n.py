# -*- coding: utf-8 -*-
"""Локализация веб-интерфейса Sky.

Строки интерфейса лежат в папке ``localization/`` в корне проекта:
один JSON-файл на язык (``en.json``, ``ru.json``, ...). Файл ``en.json``
служит языком по умолчанию и запасным вариантом для недостающих ключей.

Чтобы добавить язык, достаточно скопировать ``en.json`` в ``<код>.json``,
перевести значения и поменять ``meta`` — сервер найдёт файл сам.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_LANGUAGE = "en"
LOCALIZATION_DIR = Path(__file__).resolve().parent.parent / "localization"

_CODE_RE = re.compile(r"^[a-z0-9_-]{2,20}$")


def _dir(localization_dir: Path | str | None = None) -> Path:
    return Path(localization_dir) if localization_dir else LOCALIZATION_DIR


def _norm(code) -> str:
    return str(code or "").strip().lower().replace("_", "-")


def available_languages(localization_dir: Path | str | None = None) -> list[dict]:
    """Список языков из папки локализации: [{code, name, native_name}, ...]."""
    d = _dir(localization_dir)
    out: list[dict] = []
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        files = []
    for f in files:
        code = f.stem.lower()
        if not _CODE_RE.match(code):
            continue
        meta: dict = {}
        data = None
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("meta"), dict):
                meta = data["meta"]
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        name = str(meta.get("name") or code)
        native = str(meta.get("native_name") or name)
        out.append({"code": code, "name": name, "native_name": native})
    out.sort(key=lambda x: (x["code"] != DEFAULT_LANGUAGE, x["code"]))
    return out


def load(code: str, localization_dir: Path | str | None = None) -> dict:
    """Загрузить словарь языка; при ошибке/отсутствии — словарь языка по умолчанию."""
    d = _dir(localization_dir)
    c = _norm(code)
    if not _CODE_RE.match(c or ""):
        c = DEFAULT_LANGUAGE
    else:
        known = [x["code"] for x in available_languages(d)]
        c = _match(c, known) or c
    path = d / (c + ".json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001
        pass
    if c != DEFAULT_LANGUAGE:
        return load(DEFAULT_LANGUAGE, d)
    return {}


def _match(code: str, known: list[str]) -> str | None:
    """Найти известный язык по точному коду или по его базе (ru-RU → ru)."""
    if not code:
        return None
    if code in known:
        return code
    base = code.split("-")[0]
    if base in known:
        return base
    return None


def resolve_language(requested: str | None = None, accept_language: str | None = None,
                     localization_dir: Path | str | None = None) -> str:
    """Выбрать язык интерфейса.

    requested: значение настройки ui_language ('auto', 'en', 'ru', ...).
    accept_language: заголовок Accept-Language браузера (используется при 'auto').
    Если ничего не совпало — английский (DEFAULT_LANGUAGE).
    """
    known = [x["code"] for x in available_languages(localization_dir)]
    if not known:
        return DEFAULT_LANGUAGE
    req = _norm(requested)
    if req and req != "auto":
        return _match(req, known) or DEFAULT_LANGUAGE
    # 'auto' или пусто — язык браузера из Accept-Language
    for part in str(accept_language or "").split(","):
        tag = _norm(part.split(";")[0])
        if not tag:
            continue
        m = _match(tag, known)
        if m:
            return m
    return DEFAULT_LANGUAGE
