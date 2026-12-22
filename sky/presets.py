# -*- coding: utf-8 -*-
"""Пресеты (макросы) Sky.

Пресет — записанная последовательность команд агента (тех же строк, что пишет
нейросеть: click X Y, type "...", press Ctrl+V, wait 500, open "...", run "..." ...).
Пресет хранится в %USERPROFILE%\\.sky\\presets.json (или в SKY_HOME)
и выполняется БЕЗ нейросети и без API-ключа: быстро, дёшево и одинаково.

Записать пресет можно из последнего запуска агента (кнопка «Сохранить из
последнего запуска» в веб-интерфейсе) или вручную, отредактировав шаги.
Запускается кнопкой «▶ Запустить» или голосом: «Скай, включи планерку».

Поля монитора:
  monitor   — номер монитора (1..N), на котором записаны координаты шагов
              (`click X Y` — пиксели скриншота ЭТОГО монитора). При запуске
              пресета экран снимается с этого монитора, даже если активное окно
              сейчас на другом. None — авто (как раньше: за активным окном).
  shot_size — [w, h] скриншота, в пикселях которого записаны координаты;
              если при запуске сетка скриншота другая (другое разрешение или
              screenshot_max_side), координаты пересчитываются пропорционально.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from .commands import clean_line
from .config import app_dir
from .keys import parse_combo

MAX_NAME = 80
MAX_ALIASES = 20
MAX_DESC = 500
MAX_STEPS = 500
DEFAULT_DELAY_MS = 250
MAX_DELAY_MS = 10000
MAX_MONITOR = 16
MAX_INSTRUCTION = 2000
MAX_PARAMS = 30
MAX_PARAM_DEFAULT = 500
MAX_TRIGGERS = 10
MAX_TRIGGER_COMBO = 64
_VAR_NAME = re.compile(r"^[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]*$")
_VAR_USE = re.compile(r"\{([A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]*)\}")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_DAY_ALIASES = {
    "1": 1, "mon": 1, "monday": 1, "пн": 1, "понедельник": 1,
    "2": 2, "tue": 2, "tuesday": 2, "вт": 2, "вторник": 2,
    "3": 3, "wed": 3, "wednesday": 3, "ср": 3, "среда": 3,
    "4": 4, "thu": 4, "thursday": 4, "чт": 4, "четверг": 4,
    "5": 5, "fri": 5, "friday": 5, "пт": 5, "пятница": 5,
    "6": 6, "sat": 6, "saturday": 6, "сб": 6, "суббота": 6,
    "7": 7, "sun": 7, "sunday": 7, "вс": 7, "воскресенье": 7,
}
_DAY_GROUPS = {
    "weekdays": [1, 2, 3, 4, 5], "workdays": [1, 2, 3, 4, 5], "будни": [1, 2, 3, 4, 5],
    "рабочие": [1, 2, 3, 4, 5],
    "weekend": [6, 7], "weekends": [6, 7], "выходные": [6, 7],
    "everyday": [1, 2, 3, 4, 5, 6, 7], "daily": [1, 2, 3, 4, 5, 6, 7],
    "каждый": [1, 2, 3, 4, 5, 6, 7], "ежедневно": [1, 2, 3, 4, 5, 6, 7],
}

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}
_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


# ---------------------------------------------------------------------------
# Пути и файл
# ---------------------------------------------------------------------------
def presets_path() -> Path:
    return app_dir() / "presets.json"


def slugify(text: str) -> str:
    """«Планерка» → «planerka»; латиница сохраняется, остальное — дефисы."""
    out: list[str] = []
    for ch in str(text or "").lower().replace("ё", "е"):
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            out.append(ch)
        elif ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        else:
            out.append("-")
    s = re.sub(r"-+", "-", "".join(out)).strip("-")
    if len(s) > 40:
        s = s[:40].rstrip("-")
    return s or "preset"


# ---------------------------------------------------------------------------
# Нормализация полей
# ---------------------------------------------------------------------------
def parse_steps(text) -> list[str]:
    """Текст (одна команда на строку) или список строк → список команд агента."""
    if isinstance(text, (list, tuple)):
        lines = [str(x) for x in text]
    else:
        lines = str(text or "").splitlines()
    out: list[str] = []
    for raw in lines:
        s = clean_line(raw)
        if not s:
            continue
        out.append(s)
        if len(out) >= MAX_STEPS:
            break
    return out


def steps_to_text(steps) -> str:
    return "\n".join(parse_steps(steps))


def parse_aliases(value) -> list[str]:
    """«планерка, актовый зал» или список → список уникальных синонимов."""
    if isinstance(value, (list, tuple)):
        parts = [str(x) for x in value]
    else:
        parts = re.split(r"[,;\n]+", str(value or ""))
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        s = " ".join(str(p).strip().split())
        if len(s) > MAX_NAME:
            s = s[:MAX_NAME].strip()
        key = s.lower().replace("ё", "е")
        if s and key not in seen:
            seen.add(key)
            out.append(s)
            if len(out) >= MAX_ALIASES:
                break
    return out


def _unique_id(base: str, existing: set[str]) -> str:
    if base not in existing:
        return base
    i = 2
    while f"{base}-{i}" in existing:
        i += 1
    return f"{base}-{i}"


def parse_monitor(value) -> int | None:
    """Номер монитора (1..MAX_MONITOR) или None — «авто» (за активным окном)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("", "auto", "авто", "default", "none", "0"):
            return None
        try:
            value = int(s)
        except ValueError:
            return None
    if isinstance(value, (int, float)):
        n = int(value)
        if 1 <= n <= MAX_MONITOR:
            return n
    return None


def parse_shot_size(value) -> list[int] | None:
    """[w, h] сетки скриншота, в пикселях которого записаны координаты пресета."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        w, h = int(value[0]), int(value[1])
    except (TypeError, ValueError):
        return None
    if 16 <= w <= 20000 and 16 <= h <= 20000:
        return [w, h]
    return None


def parse_instruction(value) -> str:
    """«Инструкция для нейросети»: задача для агента вместо (или без) шагов.

    Если заполнена, пресет при запуске выполняется нейросетью как обычная
    задача: «Открой почту Mail.ru, войди по логину … и паролю …».
    """
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > MAX_INSTRUCTION:
        text = text[:MAX_INSTRUCTION].rstrip()
    return text


def parse_params(value) -> list[dict]:
    """Параметры пресета: [{"name","label","default"}].

    Принимает список словарей/строк или текст (одна строка — один параметр):
        ``name=значение по умолчанию``   или   ``name``
    В шагах и инструкции параметр подставляется как ``{name}``.
    """
    items: list = []
    if isinstance(value, str):
        items = [ln for ln in value.replace("\r\n", "\n").split("\n") if ln.strip() and not ln.strip().startswith("#")]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    out: list[dict] = []
    seen: set[str] = set()
    for it in items:
        name = ""; label = ""; default = ""
        if isinstance(it, dict):
            name = str(it.get("name") or "").strip()
            label = str(it.get("label") or "").strip()
            default = str(it.get("default") if it.get("default") is not None else "").strip()
        else:
            s = str(it).strip()
            if not s:
                continue
            if "=" in s:
                name, default = s.split("=", 1)
                name, default = name.strip(), default.strip()
            elif ":" in s:
                name, default = s.split(":", 1)
                name, default = name.strip(), default.strip()
            else:
                name = s
        if name.startswith("{"):
            name = name.strip("{}").strip()
        if not _VAR_NAME.match(name) or len(name) > 40:
            continue
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        if len(default) > MAX_PARAM_DEFAULT:
            default = default[:MAX_PARAM_DEFAULT].rstrip()
        if len(label) > MAX_NAME:
            label = label[:MAX_NAME].rstrip()
        out.append({"name": name, "label": label, "default": default})
        if len(out) >= MAX_PARAMS:
            break
    return out


def params_to_text(params) -> str:
    lines = []
    for p in parse_params(params):
        name, default = p["name"], p.get("default") or ""
        lines.append(f"{name}={default}" if default else name)
    return "\n".join(lines)


def parse_triggers(value) -> list[dict]:
    """Триггеры автозапуска пресета.

    Строки (по одной на триггер) или список словарей:
        ``hotkey ctrl+alt+1``          — горячая клавиша
        ``schedule 09:00``             — каждый день в 09:00
        ``schedule 09:00 mon-fri``     — по будням (дни: 1..7 / mon..sun / пн..вс)
    """
    items: list = []
    if isinstance(value, str):
        items = [ln for ln in value.replace("\r\n", "\n").split("\n") if ln.strip() and not ln.strip().startswith("#")]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    out: list[dict] = []
    seen: set[str] = set()
    for it in items:
        trg: dict | None = None
        if isinstance(it, dict):
            kind = str(it.get("type") or it.get("kind") or "").strip().lower()
            if kind == "hotkey":
                trg = _parse_hotkey_trigger(it.get("combo") or it.get("value") or "")
            elif kind == "schedule":
                trg = _parse_schedule_trigger(str(it.get("time") or ""), it.get("days"))
        else:
            s = str(it).strip()
            if not s:
                continue
            parts = s.split(None, 1)
            head = parts[0].lower()
            rest = parts[1].strip() if len(parts) > 1 else ""
            if head in ("hotkey", "hotkeys", "key", "keyboard", "клавиша", "горячая"):
                trg = _parse_hotkey_trigger(rest)
            elif head in ("schedule", "time", "daily", "расписание"):
                sub = rest.split(None, 1)
                day_part = sub[1].strip() if len(sub) > 1 else ""
                trg = _parse_schedule_trigger(sub[0] if sub else "", day_part)
            elif _TIME_RE.match(head):
                trg = _parse_schedule_trigger(head, rest)
        if not trg:
            continue
        if trg["type"] == "hotkey":
            key = "hotkey:" + trg["combo"]
        else:
            key = "schedule:" + trg["time"] + ":" + ",".join(str(d) for d in trg.get("days") or [])
        if key in seen:
            continue
        seen.add(key)
        out.append(trg)
        if len(out) >= MAX_TRIGGERS:
            break
    return out


def triggers_to_text(triggers) -> str:
    lines: list[str] = []
    for t in parse_triggers(triggers):
        if t["type"] == "hotkey":
            lines.append("hotkey " + t["combo"])
        else:
            days = ",".join(str(d) for d in (t.get("days") or []))
            lines.append("schedule " + t["time"] + ((" " + days) if days else ""))
    return "\n".join(lines)


def _parse_hotkey_trigger(combo) -> dict | None:
    raw = str(combo or "").strip()
    if not raw or len(raw) > MAX_TRIGGER_COMBO:
        return None
    try:
        keys = parse_combo(raw, "en")
    except ValueError:
        return None
    if not keys:
        return None
    label = "+".join(keys)
    if len(label) > MAX_TRIGGER_COMBO:
        return None
    return {"type": "hotkey", "combo": label}


def _parse_days(days) -> list[int]:
    if days is None or days == "":
        return []
    if isinstance(days, (list, tuple, set)):
        parts = [str(x) for x in days]
    else:
        parts = re.split(r"[,;\s]+", str(days).strip().lower())
    out: set[int] = set()
    for p in parts:
        p = p.strip().lower().replace("ё", "е")
        if not p:
            continue
        if p in _DAY_GROUPS:
            out.update(_DAY_GROUPS[p])
            continue
        if "-" in p:
            a, _, b = p.partition("-")
            da = _DAY_ALIASES.get(a.strip()) or (int(a) if a.strip().isdigit() and 1 <= int(a) <= 7 else None)
            db = _DAY_ALIASES.get(b.strip()) or (int(b) if b.strip().isdigit() and 1 <= int(b) <= 7 else None)
            if da and db:
                if da <= db:
                    out.update(range(da, db + 1))
                else:
                    out.update(range(da, 8)); out.update(range(1, db + 1))
            continue
        if p in _DAY_ALIASES:
            out.add(_DAY_ALIASES[p])
    return sorted(out)


def _parse_schedule_trigger(time_value, days=None) -> dict | None:
    s = str(time_value or "").strip()
    m = _TIME_RE.match(s)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    day_list = _parse_days(days)
    if len(day_list) == 7:
        day_list = []
    return {"type": "schedule", "time": f"{hh:02d}:{mm:02d}", "days": day_list}


# ---------------------------------------------------------------------------
# Переменные пресетов
# ---------------------------------------------------------------------------
def _clipboard_text() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        user32.CloseClipboard.argtypes = []
        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return ""


def builtin_variables() -> dict[str, str]:
    """Встроенные переменные: {date}, {time}, {datetime}, {user}, {home}, {desktop}, {computer}, {clipboard}."""
    now = datetime.now()
    home = Path.home()
    desktop = home / "Desktop"
    onedrive = os.environ.get("OneDrive")
    if onedrive and (Path(onedrive) / "Desktop").is_dir():
        desktop = Path(onedrive) / "Desktop"
    return {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
        "home": str(home),
        "desktop": str(desktop),
        "computer": os.environ.get("COMPUTERNAME") or "",
        "clipboard": _clipboard_text(),
    }


def default_values(preset: dict, overrides: dict | None = None) -> dict[str, str]:
    """Значения переменных для запуска пресета: встроенные + параметры (с переопределениями)."""
    values = builtin_variables()
    for p in parse_params((preset or {}).get("params")):
        dv = p.get("default") or ""
        if "{" in dv:
            dv = substitute_variables(dv, values)
        values[p["name"]] = dv
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            key = str(k).strip()
            if key and _VAR_NAME.match(key):
                val = str(v if v is not None else "")
                if "{" in val:
                    val = substitute_variables(val, values)
                values[key] = val
    return values


def substitute_variables(text: str, values: dict | None = None) -> str:
    """Подставить {name} в строку. Неизвестные переменные остаются как есть."""
    if not text or "{" not in text:
        return text
    vals = values or {}
    def repl(m):
        name = m.group(1)
        if name in vals:
            return str(vals[name])
        return m.group(0)
    return _VAR_USE.sub(repl, text)


def apply_variables(preset: dict, values: dict | None = None) -> dict:
    """Копия пресета, в которой steps и instruction уже с подставленными переменными."""
    vals = default_values(preset, values)
    out = dict(preset)
    out["steps"] = [substitute_variables(s, vals) for s in (preset.get("steps") or [])]
    out["instruction"] = substitute_variables(preset.get("instruction") or "", vals)
    out["_vars"] = vals
    return out


def normalize_preset(data: dict, existing_ids=(), now: float | None = None) -> dict:
    """Проверяет и приводит пресет к каноническому виду. ValueError — если невалиден."""
    d = data if isinstance(data, dict) else {}
    name = " ".join(str(d.get("name") or "").strip().split())
    if not name:
        raise ValueError("Укажите название пресета")
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME].strip()
    steps = parse_steps(d.get("steps"))
    instruction = parse_instruction(d.get("instruction"))
    if not steps and not instruction:
        raise ValueError("Добавьте хотя бы одну команду в шаги пресета или инструкцию для нейросети")
    try:
        delay_ms = int(round(float(d.get("delay_ms", DEFAULT_DELAY_MS))))
    except (TypeError, ValueError):
        delay_ms = DEFAULT_DELAY_MS
    delay_ms = max(0, min(MAX_DELAY_MS, delay_ms))
    desc = " ".join(str(d.get("description") or "").strip().split())
    if len(desc) > MAX_DESC:
        desc = desc[:MAX_DESC].rstrip()
    ts = time.time() if now is None else float(now)
    created = d.get("created")
    if not isinstance(created, (int, float)) or not created:
        created = ts
    existing = set(existing_ids or ())
    pid = str(d.get("id") or "").strip()
    if not (pid and _ID_RE.match(pid)) or pid in existing:
        pid = _unique_id(slugify(name), existing)
    return {
        "id": pid,
        "name": name,
        "aliases": parse_aliases(d.get("aliases")),
        "description": desc,
        "delay_ms": delay_ms,
        "monitor": parse_monitor(d.get("monitor")),
        "shot_size": parse_shot_size(d.get("shot_size")),
        "instruction": instruction,
        "steps": steps,
        "params": parse_params(d.get("params")),
        "triggers": parse_triggers(d.get("triggers")),
        "created": created,
        "updated": ts,
    }


def load_presets(path=None) -> list[dict]:
    p = Path(path) if path else presets_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = raw.get("presets") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            pr = normalize_preset(it, existing_ids=seen)
        except ValueError:
            continue
        seen.add(pr["id"])
        out.append(pr)
    return out


def save_presets(presets: list[dict], path=None) -> None:
    p = Path(path) if path else presets_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "presets": list(presets)}
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def save_preset(data: dict, path=None) -> dict:
    """Создаёт пресет или обновляет существующий (по id). Возвращает сохранённый пресет."""
    p = Path(path) if path else presets_path()
    presets = load_presets(p)
    pid = str((data or {}).get("id") or "").strip()
    others = [x for x in presets if x.get("id") != pid]
    pr = normalize_preset(data, existing_ids={x["id"] for x in others})
    replaced = False
    for i, x in enumerate(presets):
        if x.get("id") == pr["id"]:
            pr["created"] = x.get("created") or pr["created"]
            presets[i] = pr
            replaced = True
            break
    if not replaced:
        presets.append(pr)
    save_presets(presets, p)
    return pr


def delete_preset(pid: str, path=None) -> bool:
    p = Path(path) if path else presets_path()
    presets = load_presets(p)
    out = [x for x in presets if x.get("id") != str(pid)]
    if len(out) == len(presets):
        return False
    save_presets(out, p)
    return True


def find_preset(presets: list[dict], key: str) -> dict | None:
    """Ищет пресет по id, названию или синониму."""
    k = " ".join(str(key or "").strip().lower().replace("ё", "е").split())
    if not k:
        return None
    for pr in presets:
        if str(pr.get("id") or "").lower() == k:
            return pr
    for pr in presets:
        if " ".join(str(pr.get("name") or "").lower().replace("ё", "е").split()) == k:
            return pr
    for pr in presets:
        for a in pr.get("aliases") or []:
            if " ".join(str(a).lower().replace("ё", "е").split()) == k:
                return pr
    return None


# ---------------------------------------------------------------------------
# Сопоставление голосовой фразы с пресетом
# ---------------------------------------------------------------------------
_NON_RU = re.compile(r"[^а-яa-z0-9 ]+")
_SPACES = re.compile(r"\s+")

# слова-обёртки в начале фразы: «включи», «запусти», «режим», «пресет» …
_PREFIX_WORDS = {
    "включи", "включить", "включай", "запусти", "запустить", "запускай",
    "выполни", "выполнить", "активируй", "активировать", "открой", "открыть",
    "поставь", "поставить", "переключи", "переключить", "начни", "начать",
    "подготовь", "подготовить", "сделай", "сделать", "вруби", "врубить",
    "подними", "поднять", "примени", "применить", "вызови", "вызвать",
    "загрузи", "загрузить", "давай", "пожалуйста", "ну",
    "пресет", "пресеты", "макрос", "макросы", "сценарий", "сценарий", "сцену",
    "сцена", "режим", "команду", "задачу", "задача", "скай",
}
_SUFFIX_WORDS = {"пожалуйста", "режим", "пресет", "макрос", "сценарий"}

# служебные слова, которые могут быть во фразе и не мешают совпадению с пресетом
_STOP_WORDS = {
    "в", "во", "на", "и", "с", "со", "по", "для", "из", "к", "ко", "у", "о", "об",
    "от", "до", "за", "под", "над", "а", "но", "же", "ли", "бы", "то", "это",
    "там", "тут", "мне", "мой", "моя", "мою", "мое", "моё", "наш", "наша", "нашу",
}


def _norm_phrase(text: str) -> str:
    s = str(text or "").lower().replace("ё", "е")
    s = _NON_RU.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


def _edit_distance(a: str, b: str, limit: int = 1) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def word_match(a: str, b: str) -> bool:
    """Сравнивает слова с учётом окончаний («планерка» ~ «планерку») и опечаток."""
    if a == b:
        return True
    if len(a) < 3 or len(b) < 3:
        return False
    short = a if len(a) <= len(b) else b
    if len(short) >= 4 and _common_prefix(a, b) >= max(4, len(short) - 2):
        return True
    if min(len(a), len(b)) >= 5 and abs(len(a) - len(b)) <= 1 and _edit_distance(a, b, 1) <= 1:
        return True
    return False


def _strip_wrappers(tokens: list[str]) -> list[str]:
    """Убирает слова-обёртки по краям: «включи», «запусти», «пресет», «пожалуйста» …"""
    out = list(tokens)
    while out and out[0] in _PREFIX_WORDS:
        out.pop(0)
    while out and out[-1] in _SUFFIX_WORDS:
        out.pop()
    return out


def _preset_vocab(pr: dict) -> list[str]:
    """Все слова названия, синонимов и id пресета."""
    cands = [pr.get("name") or ""] + list(pr.get("aliases") or []) + [pr.get("id") or ""]
    out: list[str] = []
    for c in cands:
        out.extend(_norm_phrase(c).split())
    return out


def _loose_match(a: str, b: str) -> bool:
    """Чуть мягче word_match — только для проверки «лишних» слов фразы."""
    if word_match(a, b):
        return True
    if len(a) >= 3 and len(b) >= 3:
        short, long_ = (a, b) if len(a) <= len(b) else (b, a)
        if long_.startswith(short) and len(long_) - len(short) <= 3:
            return True
    return False


def _phrase_covered(tokens: list[str], vocab: list[str]) -> bool:
    """Каждое значащее слово фразы есть в словаре пресета (или это служебное слово).

    Без этого «Скай, включи следующую серию» запускало пресет «следующее»:
    слово «серию» лишнее, значит это другая команда — пусть её разбирает нейросеть.
    """
    for t in tokens:
        if t in _STOP_WORDS:
            continue
        if not any(_loose_match(v, t) for v in vocab):
            return False
    return True


def _candidate_matches(cand_tokens: list[str], phrase_tokens: list[str]) -> bool:
    """Все слова названия/синонима встречаются во фразе по порядку."""
    if not cand_tokens:
        return False
    pos = 0
    for ct in cand_tokens:
        found = False
        while pos < len(phrase_tokens):
            if word_match(ct, phrase_tokens[pos]):
                found = True
                pos += 1
                break
            pos += 1
        if not found:
            return False
    return True


def match_command(text: str, presets: list[dict]) -> dict | None:
    """Ищет пресет по голосовой/текстовой фразе («Включи планерку» → «Планерка»).

    Совпадение засчитывается, только если все значащие слова фразы есть в
    названии/синонимах пресета: «включи следующую серию» НЕ запускает пресет
    «следующее» (лишнее слово «серию» — это уже другая команда для нейросети).
    """
    if not presets:
        return None
    tokens = _strip_wrappers(_norm_phrase(text).split())
    if not tokens:
        return None
    best: dict | None = None
    best_score: tuple[int, int, int] | None = None
    for pr in presets:
        cands = [pr.get("name") or ""] + list(pr.get("aliases") or []) + [pr.get("id") or ""]
        if not _phrase_covered(tokens, _preset_vocab(pr)):
            continue
        for c in cands:
            ctoks = _norm_phrase(c).split()
            if not ctoks:
                continue
            # название может само начинаться с «включи»/«открой» — пробуем и без обёрток
            variants = [ctoks]
            core = _strip_wrappers(ctoks)
            if core and core != ctoks:
                variants.append(core)
            matched = next((v for v in variants if _candidate_matches(v, tokens)), None)
            if matched is None:
                continue
            exact = sum(1 for ct in matched if ct in tokens)
            score = (len(matched), exact, sum(len(x) for x in matched))
            if best_score is None or score > best_score:
                best, best_score = pr, score
    return best
