# -*- coding: utf-8 -*-
"""Настройки Sky.

Хранятся в %USERPROFILE%\\.sky\\config.json (или в каталоге из SKY_HOME).
API-ключ лежит только на этом компьютере и никогда не отдаётся веб-интерфейсу
целиком (только признак «ключ задан» и последние 4 символа).
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path

from . import secret

DEFAULT_BASE_URL = "https://routerai.ru/api/v1"
DEFAULT_MODEL = "~openai/gpt-latest"


def app_dir() -> Path:
    env = os.environ.get("SKY_HOME")
    if env:
        p = Path(env)
    else:
        p = Path.home() / ".sky"
        legacy = Path.home() / ".skydive"   # каталог настроек прошлых версий Sky
        if not p.exists() and legacy.is_dir():
            try:
                os.replace(legacy, p)       # тот же диск — мгновенное переименование
            except OSError:
                try:
                    import shutil
                    shutil.copytree(legacy, p)
                except OSError:
                    pass
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULTS: dict = {
    "api_key": "",
    "base_url": DEFAULT_BASE_URL,
    "model": DEFAULT_MODEL,
    "temperature": 0.2,            # отправляется, только если модель поддерживает temperature
    "max_turns": 40,
    "max_actions_per_turn": 8,
    "settle_ms": 500,              # пауза после действий, чтобы интерфейс успел обновиться
    "screenshot_max_side": 1400,   # максимальная сторона скриншота, который видит модель
    "jpeg_quality": 78,
    "capture_mode": "monitor",     # monitor — только активный монитор (точные координаты), desktop — весь рабочий стол
    "reasoning_mode": "auto",      # auto — как решит модель; off — попросить модель не «думать» (экономия токенов)
    "confirm_shell": True,         # всегда спрашивать пользователя перед run "..."
    "reply_language": "auto",      # auto | ru | en
    "ui_language": "auto",         # язык веб-интерфейса: auto (язык системы) | en | ru | код из localization/
    "history_turns": 4,            # сколько прошлых ходов держать в переписке с моделью
    # цепочка запасных моделей: если основная недоступна/ошибка — пробуем следующие по порядку
    "fallback_models": [],
    # планировщик: отдельный текстовый вызов модели перед работой, план — в контексте исполнителя
    "planner_enabled": False,
    "planner_model": "",           # "" — та же модель, что основная
    # озвучка ответов сервером (Windows SAPI через PowerShell), работает и без открытого браузера
    "tts_enabled": False,
    "tts_engine": "sapi",          # sapi — голоса Windows; api — нейросеть (OpenAI-совместимый /audio/speech)
    "tts_voice": "",               # "" — голос по умолчанию Windows
    # нейросетевая озвучка: пустые base_url/api_key означают «как у основной модели»
    "tts_base_url": "",
    "tts_api_key": "",             # на диске шифруется DPAPI, как и основной api_key
    "tts_model": "",               # модель озвучки, например tts-1 / gpt-4o-mini-tts
    "tts_api_voice": "",           # голос в API ("" — alloy)
    "tts_volume": 100,             # громкость озвучки 0..100 (оба движка)
    # проверка обновлений
    "update_url": "",              # URL манифеста JSON (version, url, changelog) или GitHub-релиза
    "auto_check_updates": True,
    # голосовое управление (микрофон + ключевое слово, русская речь, Vosk локально)
    "voice_enabled": False,        # слушать микрофон при запуске Sky
    "voice_engine": "tinyasr",        # движок распознавания по умолчанию: tinyasr | vosk | faster-whisper | whisper.cpp
    "voice_model": "",             # "" — модель по умолчанию выбранного движка
    "voice_wake_words": "скай, скай дайв, скайдей, эй скай, окей скай",
    "voice_device": "",            # "" — системный микрофон; номер или часть названия устройства
    "voice_timeout": 8,            # сколько секунд ждать команду после ключевого слова
    "voice_auto_start": True,      # сразу запускать задачу, услышанную голосом
}

# (минимум, максимум) для числовых настроек
LIMITS: dict = {
    "temperature": (0.0, 1.5),
    "max_turns": (1, 200),
    "max_actions_per_turn": (1, 20),
    "settle_ms": (0, 5000),
    "screenshot_max_side": (600, 2560),
    "jpeg_quality": (40, 95),
    "history_turns": (0, 12),
    "voice_timeout": (3, 30),
    "tts_volume": (0, 100),
}
BOOL_KEYS = {"confirm_shell", "voice_enabled", "voice_auto_start",
             "planner_enabled", "tts_enabled", "auto_check_updates"}
STR_KEYS = {"api_key", "base_url", "model", "reply_language", "voice_wake_words", "voice_device",
            "planner_model", "tts_voice", "update_url", "tts_base_url", "tts_model", "tts_api_voice"}
MAX_FALLBACK_MODELS = 8


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else app_dir() / "config.json"
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    # ---- disk -----------------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    base = copy.deepcopy(DEFAULTS)
                    # API-ключи на диске зашифрованы DPAPI; старые открытые ключи читаются как есть
                    raw = dict(raw)
                    for _k in ("api_key", "tts_api_key"):
                        if isinstance(raw.get(_k), str) and secret.is_encrypted(raw[_k]):
                            raw[_k] = secret.unprotect(raw[_k])
                    clean = self._sanitize(raw, base=base, strict=False)
                    # новые/недостающие поля из DEFAULTS сохраняем, старые значения — поверх
                    merged = dict(base)
                    merged.update(clean)
                    self._data = merged
        except FileNotFoundError:
            pass
        except Exception:
            # повреждённый конфиг не должен ронять приложение
            pass

    def save(self) -> None:
        with self._lock:
            disk = copy.deepcopy(self._data)
            for _k in ("api_key", "tts_api_key"):
                key = disk.get(_k) or ""
                if key:
                    disk[_k] = secret.protect(key)
            data = json.dumps(disk, ensure_ascii=False, indent=2)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, self.path)

    # ---- access ---------------------------------------------------------
    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key, default))

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: dict) -> dict:
        """Применить изменения из веб-интерфейса, проверив значения."""
        with self._lock:
            clean = self._sanitize(patch or {}, base=self._data, strict=True)
            self._data.update(clean)
            self.save()
            return self.public()

    def public(self) -> dict:
        """Конфиг без API-ключей."""
        with self._lock:
            out = {k: v for k, v in self._data.items() if k not in ("api_key", "tts_api_key")}
            key = self._data.get("api_key") or ""
            out["has_key"] = bool(key)
            out["key_hint"] = ("…" + key[-4:]) if len(key) >= 8 else ("…" if key else "")
            tts_key = self._data.get("tts_api_key") or ""
            out["has_tts_key"] = bool(tts_key)
            out["tts_key_hint"] = ("…" + tts_key[-4:]) if len(tts_key) >= 8 else ("…" if tts_key else "")
            return out

    # ---- validation -----------------------------------------------------
    def _sanitize(self, patch: dict, *, base: dict, strict: bool) -> dict:
        out: dict = {}
        for key, value in patch.items():
            if key not in DEFAULTS:
                continue
            if key in LIMITS:
                try:
                    num = float(value)
                except (TypeError, ValueError):
                    if strict:
                        raise ValueError(f"Поле {key} должно быть числом")
                    continue
                lo, hi = LIMITS[key]
                num = max(lo, min(hi, num))
                if isinstance(DEFAULTS[key], int):
                    out[key] = int(round(num))
                else:
                    out[key] = round(num, 3)
            elif key in BOOL_KEYS:
                out[key] = bool(value)
            elif key == "base_url":
                url = str(value or "").strip().rstrip("/")
                if not (url.startswith("http://") or url.startswith("https://")):
                    if strict:
                        raise ValueError("Базовый URL должен начинаться с http:// или https://")
                    continue
                out[key] = url
            elif key in ("api_key", "tts_api_key"):
                s = str(value or "").strip()
                # маска из интерфейса («••••» / «…ab12») — значит, ключ не менялся
                if not s or "•" in s or s.startswith("…"):
                    continue
                out[key] = s
            elif key == "tts_base_url":
                url = str(value or "").strip().rstrip("/")
                if url and not (url.startswith("http://") or url.startswith("https://")):
                    if strict:
                        raise ValueError("TTS base URL must start with http:// or https://")
                    continue
                out[key] = url
            elif key == "tts_engine":
                te = str(value or "sapi").strip().lower()
                out[key] = te if te in ("sapi", "api") else "sapi"
            elif key == "model":
                m = str(value or "").strip()
                if not m:
                    if strict:
                        raise ValueError("Не выбрана модель")
                    continue
                out[key] = m
            elif key == "reply_language":
                lang = str(value or "auto").strip().lower()
                out[key] = lang if lang in ("auto", "ru", "en") else "auto"
            elif key == "ui_language":
                ul = str(value or "auto").strip().lower().replace("_", "-")
                out[key] = ul if (ul == "auto" or re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})?", ul)) else "auto"
            elif key == "capture_mode":
                mode = str(value or "monitor").strip().lower()
                out[key] = mode if mode in ("monitor", "desktop") else "monitor"
            elif key == "reasoning_mode":
                rm = str(value or "auto").strip().lower()
                out[key] = rm if rm in ("auto", "off") else "auto"
            elif key == "voice_engine":
                ve = str(value or "tinyasr").strip().lower()
                out[key] = ve if ve in ("vosk", "faster-whisper", "whisper.cpp", "tinyasr") else "tinyasr"
            elif key == "voice_model":
                out[key] = str(value or "").strip()
            elif key == "fallback_models":
                out[key] = self._parse_model_list(value)
            elif key == "planner_model":
                out[key] = str(value or "").strip()
            elif key == "tts_voice":
                out[key] = str(value or "").strip()
            elif key in ("tts_model", "tts_api_voice"):
                out[key] = str(value or "").strip()
            elif key == "update_url":
                url = str(value or "").strip()
                if url and not (url.startswith("http://") or url.startswith("https://")):
                    if strict:
                        raise ValueError("update_url must start with http:// or https://")
                    continue
                out[key] = url
            elif key in STR_KEYS:
                out[key] = str(value or "")
        return out

    @staticmethod
    def _parse_model_list(value) -> list[str]:
        """Список запасных моделей из массива или строки (через запятую/перенос)."""
        if isinstance(value, (list, tuple)):
            parts = [str(x) for x in value]
        else:
            parts = re.split(r"[,;\n]+", str(value or ""))
        out: list[str] = []
        seen: set[str] = set()
        for p in parts:
            s = str(p).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
                if len(out) >= MAX_FALLBACK_MODELS:
                    break
        return out
