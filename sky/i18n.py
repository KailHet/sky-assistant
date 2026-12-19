# -*- coding: utf-8 -*-
"""Локализация Sky: веб-интерфейс и серверные сообщения (логи, таймлайн).

Строки лежат в папке ``localization/`` в корне проекта: один JSON-файл на
язык (``en.json``, ``ru.json``, ...). Файл ``en.json`` служит языком по
умолчанию и запасным вариантом для недостающих ключей.

Чтобы добавить язык, достаточно скопировать ``en.json`` в ``<код>.json``,
перевести значения и поменять ``meta`` — сервер найдёт файл сам.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

DEFAULT_LANGUAGE = "en"
LOCALIZATION_DIR = Path(__file__).resolve().parent.parent / "localization"

_CODE_RE = re.compile(r"^[a-z0-9_-]{2,20}$")
_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")

_cache_lock = threading.Lock()
_cache: dict = {}

# Язык для модулей, у которых нет доступа к настройкам (commands, keys, ...).
# Обновляется через set_language() при старте сервера и смене настроек.
_current_language = DEFAULT_LANGUAGE


def _dir(localization_dir: Path | str | None = None) -> Path:
    return Path(localization_dir) if localization_dir else LOCALIZATION_DIR


def _norm(code) -> str:
    return str(code or "").strip().lower().replace("_", "-")


def _dir_signature(d: Path) -> tuple:
    """Отпечаток папки локализации: имена, время изменения и размеры JSON-файлов."""
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        return ()
    out = []
    for f in files:
        try:
            st = f.stat()
            out.append((f.name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(out)


def _cached(key, signature, factory):
    with _cache_lock:
        ent = _cache.get(key)
        if ent is not None and ent[0] == signature:
            return ent[1]
    value = factory()
    with _cache_lock:
        _cache[key] = (signature, value)
    return value


def clear_cache() -> None:
    """Сбросить кэш словарей (например, после правки JSON-файлов)."""
    with _cache_lock:
        _cache.clear()


def available_languages(localization_dir: Path | str | None = None) -> list[dict]:
    """Список языков из папки локализации: [{code, name, native_name}, ...]."""
    d = _dir(localization_dir)
    sig = _dir_signature(d)

    def build() -> list[dict]:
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

    return list(_cached(("avail", str(d)), sig, build))


def load(code: str, localization_dir: Path | str | None = None) -> dict:
    """Загрузить словарь языка; при ошибке/отсутствии — словарь языка по умолчанию.

    Результат кэшируется до изменения файлов локализации; не изменяйте его.
    """
    d = _dir(localization_dir)
    c = _norm(code)
    if not _CODE_RE.match(c or ""):
        c = DEFAULT_LANGUAGE
    else:
        known = [x["code"] for x in available_languages(d)]
        c = _match(c, known) or c
    sig = _dir_signature(d)

    def build() -> dict:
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

    return _cached(("load", str(d), c), sig, build)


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


def _dig(data: dict, key: str) -> str | None:
    """Найти строку по точечному пути ключа ('server.task_start')."""
    cur = data
    for part in str(key or "").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur if isinstance(cur, str) else None


def translate(lang: str | None, key: str, vars: dict | None = None,
              localization_dir: Path | str | None = None) -> str:
    """Перевести ключ на язык lang; недостающий ключ берётся из en.json.

    Плейсхолдеры вида ``{name}`` подставляются из vars. Если ключа нет нигде,
    возвращается сам ключ.
    """
    text = _dig(load(lang or DEFAULT_LANGUAGE, localization_dir), key)
    if text is None:
        text = _dig(load(DEFAULT_LANGUAGE, localization_dir), key)
    if text is None:
        return str(key)
    if vars:
        def repl(m: re.Match) -> str:
            name = m.group(1)
            return str(vars[name]) if name in vars else m.group(0)
        text = _PLACEHOLDER_RE.sub(repl, text)
    return text


def ui_language(cfg=None, localization_dir: Path | str | None = None) -> str:
    """Язык интерфейса из настроек (cfg.get('ui_language')); по умолчанию — английский."""
    requested = "auto"
    if cfg is not None:
        try:
            requested = cfg.get("ui_language") or "auto"
        except Exception:  # noqa: BLE001
            requested = "auto"
    return resolve_language(requested, None, localization_dir)


def tr(cfg, key: str, **vars) -> str:
    """Перевести серверное сообщение на язык интерфейса из настроек cfg."""
    return translate(ui_language(cfg), key, vars or None)


def set_language(lang: str | None) -> str:
    """Задать язык для модулей без доступа к настройкам (commands, keys, ...)."""
    global _current_language
    known = [x["code"] for x in available_languages()]
    code = _norm(lang)
    _current_language = _match(code, known) or DEFAULT_LANGUAGE
    return _current_language


def current_language() -> str:
    return _current_language


def t(key: str, vars: dict | None = None) -> str:
    """Перевести ключ на текущий серверный язык (см. set_language)."""
    return translate(_current_language, key, vars)
