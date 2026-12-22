# -*- coding: utf-8 -*-
"""Экспорт и импорт настроек и пресетов Sky (локальный JSON-файл, без облака).

Экспорт: ``GET /api/export`` (или ``?key=1`` — включить зашифрованный ключ).
Импорт:  ``POST /api/import`` с JSON из экспорта; режим ``merge`` (по умолчанию)
обновляет совпадающие пресеты и добавляет новые, ``replace`` — заменяет все
пресеты целиком. Настройки применяются поверх текущих (недостающие поля не
трогаются).

API-ключ в экспорт по умолчанию НЕ попадает. С ``?key=1`` он сохраняется
зашифрованным через Windows DPAPI (``dpapi:...``): такой файл можно
импортировать только тем же пользователем на том же компьютере.
"""

from __future__ import annotations

import copy
from datetime import datetime

from . import VERSION, i18n, secret
from .config import DEFAULTS
from .presets import load_presets, normalize_preset, save_presets

EXPORT_FORMAT = "sky-export"
EXPORT_VERSION = 1


def _msg(cfg, key: str, **vars) -> str:
    return i18n.tr(cfg, key, **vars)


def build_export(cfg, include_key: bool = False, presets: list[dict] | None = None) -> dict:
    """Собрать словарь для экспорта (настройки без открытого ключа + пресеты)."""
    snap = cfg.snapshot()
    key = str(snap.pop("api_key", "") or "")
    tts_key = str(snap.pop("tts_api_key", "") or "")
    if include_key:
        if key:
            enc = secret.protect(key)
            if secret.is_encrypted(enc):
                snap["api_key_enc"] = enc
        if tts_key:
            enc_tts = secret.protect(tts_key)
            if secret.is_encrypted(enc_tts):
                snap["tts_api_key_enc"] = enc_tts
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "app": "sky",
        "app_version": VERSION,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "config": snap,
        "presets": copy.deepcopy(load_presets() if presets is None else presets),
    }


def _normalize_mode(mode) -> str:
    m = str(mode or "merge").strip().lower()
    return "replace" if m in ("replace", "overwrite", "замена") else "merge"


def apply_import(cfg, data: dict, mode: str = "merge") -> dict:
    """Применить импортированный словарь. Возвращает {'config', 'presets', 'imported', 'mode'}."""
    if not isinstance(data, dict):
        raise ValueError(_msg(cfg, "server.import_bad_file"))
    inner = data.get("data") if isinstance(data.get("data"), dict) and "config" not in data else data
    if not isinstance(inner, dict):
        raise ValueError(_msg(cfg, "server.import_bad_file"))
    fmt = str(inner.get("format") or "").strip().lower()
    if fmt and fmt != EXPORT_FORMAT:
        raise ValueError(_msg(cfg, "server.import_bad_format", format=fmt))
    cfg_in = inner.get("config") if isinstance(inner.get("config"), dict) else {}
    presets_in = inner.get("presets") if isinstance(inner.get("presets"), list) else []
    if not cfg_in and not presets_in:
        raise ValueError(_msg(cfg, "server.import_empty"))

    patch = {k: copy.deepcopy(v) for k, v in cfg_in.items()
             if k in DEFAULTS and k not in ("api_key", "tts_api_key")}
    for _field, _enc_field in (("api_key", "api_key_enc"), ("tts_api_key", "tts_api_key_enc")):
        enc = cfg_in.get(_enc_field)
        if isinstance(enc, str) and enc:
            dec = secret.unprotect(enc)
            if dec:
                patch[_field] = dec
        elif isinstance(cfg_in.get(_field), str) and cfg_in.get(_field):
            patch[_field] = cfg_in[_field]
    pub = cfg.update(patch) if patch else cfg.public()

    m = _normalize_mode(mode)
    current = [] if m == "replace" else load_presets()
    by_id = {str(p.get("id")): p for p in current}
    order = [str(p.get("id")) for p in current]
    imported = 0
    seen_imported: set[str] = set()
    for raw in presets_in:
        if not isinstance(raw, dict):
            continue
        try:
            pr = normalize_preset(raw, existing_ids=set())
        except ValueError:
            continue
        pid = pr["id"]
        if pid in seen_imported:
            continue
        seen_imported.add(pid)
        if pid in by_id:
            pr["created"] = by_id[pid].get("created") or pr.get("created")
            by_id[pid] = pr
        else:
            by_id[pid] = pr
            order.append(pid)
        imported += 1
    out = [by_id[i] for i in order if i in by_id]
    save_presets(out)
    return {"config": pub, "presets": out, "imported": imported, "mode": m}
