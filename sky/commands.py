# -*- coding: utf-8 -*-
"""Язык команд Sky: разбор строк, которые пишет модель, и человеческие описания."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import i18n
from .keys import parse_combo, normalize_key, is_modifier, pretty_combo, pretty_key

MAX_WAIT_MS = 10000
MAX_TYPE_CHARS = 4000
MAX_COUNT = 5

_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_WORD = re.compile(r"([A-Za-z_]+)\s*[:(]?\s*(.*)$", re.S)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


@dataclass
class Command:
    name: str
    raw: str
    args: dict = field(default_factory=dict)
    error: str | None = None


def _nums(text: str) -> list[int]:
    return [int(round(float(n))) for n in _NUM.findall(text)]


def _parse_quoted(rest: str) -> str | None:
    """Текст в кавычках с экранированием; если кавычек нет — вся строка."""
    rest = rest.strip()
    if not rest:
        return None
    if rest[0] == '"':
        out: list[str] = []
        i = 1
        while i < len(rest):
            c = rest[i]
            if c == "\\" and i + 1 < len(rest):
                nxt = rest[i + 1]
                out.append(_ESCAPES.get(nxt, "\\" + nxt))
                i += 2
                continue
            if c == '"':
                break
            out.append(c)
            i += 1
        return "".join(out)
    if len(rest) >= 2 and rest[0] == "'" and rest[-1] == "'":
        return rest[1:-1]
    return rest


def _split_quoted(rest: str) -> tuple[str | None, str]:
    """Текст в кавычках и остаток строки после закрывающей кавычки (для вариантов ask)."""
    rest = (rest or "").strip()
    if not rest:
        return None, ""
    if rest[0] == '"':
        out: list[str] = []
        i = 1
        while i < len(rest):
            c = rest[i]
            if c == "\\" and i + 1 < len(rest):
                nxt = rest[i + 1]
                out.append(_ESCAPES.get(nxt, "\\" + nxt))
                i += 2
                continue
            if c == '"':
                return "".join(out), rest[i + 1:].strip()
            out.append(c)
            i += 1
        return "".join(out), ""
    if rest[0] == "'":
        end = rest.find("'", 1)
        if end != -1:
            return rest[1:end], rest[end + 1:].strip()
        return rest[1:], ""
    idx = rest.find("[")
    if idx != -1:
        return rest[:idx].strip(), rest[idx:].strip()
    return rest, ""


def _parse_options(tail: str) -> list[str]:
    """Варианты ответа для ask: ``[вариант1|вариант2|...]`` (скобки необязательны)."""
    s = (tail or "").strip()
    if not s:
        return []
    if s.startswith("["):
        s = s[1:]
        if s.endswith("]"):
            s = s[:-1]
    out: list[str] = []
    seen: set[str] = set()
    for part in s.split("|"):
        o = " ".join(part.strip().split())
        if len(o) >= 2 and o[0] == o[-1] and o[0] in "\"'":
            o = o[1:-1].strip()
        if not o:
            continue
        if len(o) > 80:
            o = o[:80].rstrip()
        key = o.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(o)
        if len(out) >= 6:
            break
    return out


def clean_line(line: str) -> str | None:
    """Убрать markdown-обёртки; None — пустая строка, комментарий или забор ```."""
    s = (line or "").strip()
    if not s:
        return None
    if s.startswith("```") or s.startswith("~~~"):
        return None
    s = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", s).strip()
    if len(s) >= 2 and s[0] == "`" and s[-1] == "`":
        s = s.strip("`").strip()
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    return s


def _t(name: str, lang: str | None = None, **vars) -> str:
    """Строка интерфейса на нужном языке (по умолчанию — текущий язык приложения)."""
    return i18n.translate(lang or i18n.current_language(), name, vars or None)


def parse_line(line: str, lang: str | None = None) -> Command | None:
    """Разобрать одну строку ответа модели. None — не команда (пусто/комментарий)."""
    s = clean_line(line)
    if s is None:
        return None
    m = _WORD.match(s)
    if not m:
        return Command("unknown", s, error=_t("server.cmd_not_a_command", lang))
    word = m.group(1).lower()
    rest = m.group(2).strip()

    if word == "move":
        n = _nums(rest)
        if len(n) < 2:
            return Command(word, s, error=_t("server.cmd_move_xy", lang))
        return Command(word, s, {"x": n[0], "y": n[1]})

    if word == "click":
        n = _nums(rest)
        if len(n) < 2:
            return Command(word, s, error=_t("server.cmd_click_xy", lang))
        low = rest.lower()
        button = "left"
        for b in ("right", "middle", "left"):
            if re.search(rf"\b{b}\b", low):
                button = b
                break
        count = 1
        if len(n) >= 3:
            count = n[2]
        else:
            cm = re.search(r"[x×]\s*(\d+)", low)
            if cm:
                count = int(cm.group(1))
        count = max(1, min(MAX_COUNT, int(count)))
        return Command(word, s, {"x": n[0], "y": n[1], "button": button, "count": count})

    if word == "double":
        n = _nums(rest)
        if len(n) < 2:
            return Command(word, s, error=_t("server.cmd_double_xy", lang))
        return Command(word, s, {"x": n[0], "y": n[1], "button": "left", "count": 2})

    if word == "drag":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error=_t("server.cmd_drag_xy", lang))
        return Command(word, s, {"x1": n[0], "y1": n[1], "x2": n[2], "y2": n[3]})

    if word == "scroll":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error=_t("server.cmd_scroll_xy", lang))
        return Command(word, s, {"x": n[0], "y": n[1], "dx": n[2], "dy": n[3]})

    if word == "inspect":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error=_t("server.cmd_inspect_xy", lang))
        x, y, w, h = n[0], n[1], n[2], n[3]
        if w <= 0 or h <= 0:
            return Command(word, s, error=_t("server.cmd_inspect_positive", lang))
        return Command(word, s, {"x": x, "y": y, "w": w, "h": h})

    if word in ("type", "say", "note", "done", "ask", "confirm", "clip", "open", "run"):
        if word == "ask":
            text, tail = _split_quoted(rest)
        else:
            text, tail = _parse_quoted(rest), ""
        if text is None or text.strip() == "":
            return Command(word, s, error=_t("server.cmd_requires_quoted", lang, word=word))
        if word == "type" and len(text) > MAX_TYPE_CHARS:
            return Command(word, s, error=_t("server.cmd_type_too_long", lang, n=len(text), max=MAX_TYPE_CHARS))
        args = {"text": text}
        if word == "ask":
            options = _parse_options(tail)
            if options:
                args["options"] = options
        return Command(word, s, args)

    if word == "press":
        combo = rest.strip().strip("`").strip()
        if len(combo) >= 2 and combo[0] == combo[-1] and combo[0] in "\"'":
            combo = combo[1:-1]
        try:
            keys = parse_combo(combo, lang)
        except ValueError as e:
            return Command(word, s, error=_t("server.cmd_press_error", lang, error=e))
        return Command(word, s, {"keys": keys})

    if word in ("hold", "release"):
        low = rest.strip().lower()
        if not low:
            return Command(word, s, error=_t("server.cmd_hold_release_arg", lang, word=word))
        if low.startswith("mouse"):
            btn = low[5:].strip() or "left"
            if btn not in ("left", "right", "middle"):
                return Command(word, s, error=_t("server.cmd_unknown_button", lang, word=word, button=btn))
            return Command(word, s, {"target": "mouse", "button": btn})
        key = normalize_key(low.split()[0])
        if key is None:
            return Command(word, s, error=_t("server.cmd_unknown_key", lang, word=word, key=low))
        return Command(word, s, {"target": "key", "key": key})

    if word == "wait":
        n = _nums(rest)
        if not n:
            return Command(word, s, error=_t("server.cmd_wait_ms", lang))
        ms = max(0, min(MAX_WAIT_MS, n[0]))
        return Command(word, s, {"ms": ms})

    if word == "monitor":
        low = rest.strip().lower()
        if not low or low in ("auto", "default"):
            return Command(word, s, {"index": None, "auto": True})
        n = _nums(low)
        if not n:
            return Command(word, s, error=_t("server.cmd_monitor_arg", lang))
        return Command(word, s, {"index": n[0], "auto": False})

    return Command(word, s, error=_t("server.cmd_unknown", lang, word=word))


def short(text: str, limit: int = 80) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _button(name: str, lang: str | None = None) -> str:
    return _t(f"server.button_{name}", lang)


def describe(cmd: Command, lang: str | None = None) -> str:
    """Понятное человеку описание команды (для ленты действий)."""
    if cmd.error:
        return _t("server.cmd_not_a_command", lang) + ": " + short(cmd.raw, 70)
    n = cmd.name
    a = cmd.args
    if n == "move":
        return _t("server.desc_move", lang, x=a["x"], y=a["y"])
    if n == "click":
        if a["count"] == 2 and a["button"] == "left":
            return _t("server.desc_double_click", lang, x=a["x"], y=a["y"])
        if a["count"] == 1:
            return _t("server.desc_click", lang, button=_button(a["button"], lang), x=a["x"], y=a["y"])
        return _t("server.desc_multi_click", lang, count=a["count"], button=_button(a["button"], lang),
                  x=a["x"], y=a["y"])
    if n == "double":
        return _t("server.desc_double_click", lang, x=a["x"], y=a["y"])
    if n == "drag":
        return _t("server.desc_drag", lang, x1=a["x1"], y1=a["y1"], x2=a["x2"], y2=a["y2"])
    if n == "scroll":
        parts = []
        if a["dy"]:
            parts.append(_t("server.desc_scroll_down" if a["dy"] > 0 else "server.desc_scroll_up",
                            lang, n=abs(a["dy"])))
        if a["dx"]:
            parts.append(_t("server.desc_scroll_right" if a["dx"] > 0 else "server.desc_scroll_left",
                            lang, n=abs(a["dx"])))
        text = _t("server.desc_scroll_sep", lang).join(parts) or _t("server.desc_scroll_none", lang)
        return _t("server.desc_scroll", lang, parts=text, x=a["x"], y=a["y"])
    if n == "type":
        return _t("server.desc_type", lang, text=short(a["text"], 70))
    if n == "press":
        return _t("server.desc_press", lang, combo=pretty_combo(a["keys"]))
    if n == "hold":
        if a["target"] == "mouse":
            return _t("server.desc_hold_mouse", lang, button=_button(a["button"], lang))
        return _t("server.desc_hold_key", lang, key=pretty_key(a["key"]))
    if n == "release":
        if a["target"] == "mouse":
            return _t("server.desc_release_mouse", lang, button=_button(a["button"], lang))
        return _t("server.desc_release_key", lang, key=pretty_key(a["key"]))
    if n == "wait":
        return _t("server.desc_wait", lang, ms=a["ms"])
    if n == "inspect":
        return _t("server.desc_inspect", lang, x=a["x"], y=a["y"], w=a["w"], h=a["h"])
    if n == "monitor":
        if a.get("index") is None:
            return _t("server.desc_monitor_auto", lang)
        return _t("server.desc_monitor", lang, index=a["index"])
    if n == "say":
        return _t("server.desc_say", lang, text=short(a["text"], 120))
    if n == "note":
        return a["text"]
    if n == "done":
        return _t("server.desc_done", lang, text=short(a["text"], 120))
    if n == "ask":
        return _t("server.desc_ask", lang, text=short(a["text"], 120))
    if n == "confirm":
        return _t("server.desc_confirm", lang, text=short(a["text"], 120))
    if n == "clip":
        return _t("server.desc_clip", lang, text=short(a["text"], 60))
    if n == "open":
        return _t("server.desc_open", lang, text=short(a["text"], 80))
    if n == "run":
        return _t("server.desc_run", lang, text=short(a["text"], 90))
    return cmd.raw


def kind_of(cmd: Command) -> str:
    """Тип значка для интерфейса."""
    if cmd.error:
        return "error"
    n = cmd.name
    if n in ("move", "click", "double", "drag", "scroll"):
        return "mouse"
    if n in ("type", "press"):
        return "keyboard"
    if n in ("hold", "release"):
        return "mouse" if cmd.args.get("target") == "mouse" else "keyboard"
    if n in ("wait", "inspect", "say", "note", "done", "ask", "confirm", "clip", "open", "run", "monitor"):
        return {"wait": "wait", "inspect": "zoom", "say": "say", "note": "note", "done": "done",
                "ask": "ask", "confirm": "ask", "clip": "clip", "open": "open", "run": "shell",
                "monitor": "zoom"}[n]
    return "unknown"


def marker_of(cmd: Command, lang: str | None = None) -> dict | None:
    """Геометрическая метка на скриншоте для интерфейса (координаты в пикселях скриншота)."""
    if cmd.error:
        return None
    n = cmd.name
    a = cmd.args
    if n == "move":
        return {"kind": "move", "x": a["x"], "y": a["y"]}
    if n in ("click", "double"):
        return {"kind": "click", "x": a["x"], "y": a["y"], "button": a["button"], "count": a["count"]}
    if n == "drag":
        return {"kind": "drag", "x1": a["x1"], "y1": a["y1"], "x2": a["x2"], "y2": a["y2"]}
    if n == "scroll":
        return {"kind": "scroll", "x": a["x"], "y": a["y"], "dx": a["dx"], "dy": a["dy"]}
    if n == "inspect":
        return {"kind": "inspect", "x": a["x"], "y": a["y"], "w": a["w"], "h": a["h"]}
    if n == "type":
        return {"kind": "chip", "text": _t("server.marker_type", lang, text=short(a["text"], 48)),
                "icon": "keyboard"}
    if n == "press":
        return {"kind": "chip", "text": _t("server.marker_press", lang, combo=pretty_combo(a["keys"])),
                "icon": "keyboard"}
    if n in ("hold", "release"):
        return {"kind": "chip", "text": describe(cmd, lang), "icon": "keyboard"}
    if n == "open":
        return {"kind": "chip", "text": _t("server.desc_open", lang, text=short(a["text"], 48)),
                "icon": "open"}
    if n == "run":
        return {"kind": "chip", "text": _t("server.marker_command", lang, text=short(a["text"], 48)),
                "icon": "shell"}
    if n == "clip":
        return {"kind": "chip", "text": _t("server.marker_clip", lang), "icon": "clip"}
    if n == "monitor":
        if a.get("index") is None:
            return {"kind": "chip", "text": _t("server.marker_monitor_auto", lang), "icon": "zoom"}
        return {"kind": "chip", "text": _t("server.marker_monitor", lang, index=a["index"]),
                "icon": "zoom"}
    return None


# ---------------------------------------------------------------------------
# Справочник действий для выпадающего списка в редакторе пресетов
# ---------------------------------------------------------------------------
# group — раздел списка, cmd — команда, title — короткое название,
# template — шаблон строки для вставки в шаги, hint — подсказка по синтаксису.
ACTION_CATALOG: list[dict] = [
    {"group": "Мышь", "cmd": "click", "title": "Клик мышью", "template": "click 100 200",
     "hint": "click X Y [left|right|middle] [N] — клик в точку X Y. Кнопка и число кликов необязательны: "
             "click 100 200 right — правый клик, click 100 200 left 2 — двойной клик."},
    {"group": "Мышь", "cmd": "double", "title": "Двойной клик", "template": "double 100 200",
     "hint": "double X Y — двойной клик левой кнопкой в точку X Y."},
    {"group": "Мышь", "cmd": "move", "title": "Навести курсор", "template": "move 100 200",
     "hint": "move X Y — переместить курсор в точку X Y без клика."},
    {"group": "Мышь", "cmd": "drag", "title": "Перетаскивание", "template": "drag 100 200 400 200",
     "hint": "drag X1 Y1 X2 Y2 — зажать кнопку мыши в первой точке, перетащить и отпустить во второй."},
    {"group": "Мышь", "cmd": "scroll", "title": "Прокрутка колесом", "template": "scroll 500 400 0 -300",
     "hint": "scroll X Y DX DY — прокрутить колесо в точке X Y. DY<0 — вниз, DY>0 — вверх; DX — по горизонтали."},
    {"group": "Клавиатура и текст", "cmd": "type", "title": "Напечатать текст", "template": 'type "текст"',
     "hint": 'type "текст" — ввести текст с клавиатуры (кириллица тоже поддерживается).'},
    {"group": "Клавиатура и текст", "cmd": "press", "title": "Нажать клавишу или сочетание", "template": "press Enter",
     "hint": "press Enter, press Esc, press Ctrl+V, press Alt+Tab — нажать клавишу или сочетание клавиш."},
    {"group": "Клавиатура и текст", "cmd": "clip", "title": "Скопировать текст в буфер", "template": 'clip "текст"',
     "hint": 'clip "текст" — положить текст в буфер обмена (потом press Ctrl+V, чтобы вставить).'},
    {"group": "Клавиатура и текст", "cmd": "hold", "title": "Зажать клавишу или кнопку мыши", "template": "hold Ctrl",
     "hint": "hold Ctrl или hold mouse left — зажать и держать до команды release."},
    {"group": "Клавиатура и текст", "cmd": "release", "title": "Отпустить клавишу или кнопку мыши", "template": "release Ctrl",
     "hint": "release Ctrl или release mouse left — отпустить зажатое."},
    {"group": "Окна и программы", "cmd": "open", "title": "Открыть ссылку или файл", "template": 'open "https://example.com"',
     "hint": 'open "путь или ссылка" — открыть файл, программу или сайт приложением по умолчанию.'},
    {"group": "Окна и программы", "cmd": "run", "title": "Выполнить команду Windows", "template": 'run "notepad.exe"',
     "hint": 'run "команда" — выполнить команду через cmd.exe (например, run "notepad.exe" или run "start calc").'},
    {"group": "Окна и программы", "cmd": "monitor", "title": "Снимать другой монитор", "template": "monitor 1",
     "hint": "monitor N — переключить монитор для следующих шагов (N — номер монитора); "
             "monitor auto — вернуться к монитору активного окна."},
    {"group": "Прочее", "cmd": "wait", "title": "Пауза", "template": "wait 500",
     "hint": "wait 500 — подождать 500 миллисекунд (от 0 до 10000)."},
    {"group": "Прочее", "cmd": "say", "title": "Сказать голосом", "template": 'say "текст"',
     "hint": 'say "текст" — озвучить фразу (если включена озвучка ответов).'},
    {"group": "Прочее", "cmd": "ask", "title": "Спросить пользователя", "template": 'ask "Что дальше?" [Продолжить|Остановиться]',
     "hint": 'ask "вопрос" [вариант1|вариант2|...] — задать вопрос с кнопками вариантов '
             '(пользователь ответит кнопкой, текстом или голосом).'},
    {"group": "Прочее", "cmd": "confirm", "title": "Запросить подтверждение", "template": 'confirm "Выполнить действие?"',
     "hint": 'confirm "вопрос" — спросить подтверждение (да/нет); если ответить «нет», пресет остановится.'},
    {"group": "Прочее", "cmd": "note", "title": "Заметка в журнал", "template": 'note "заметка"',
     "hint": 'note "текст" — записать заметку в журнал запуска.'},
    {"group": "Служебные (для нейросети)", "cmd": "inspect", "title": "Приблизить область экрана", "template": "inspect 100 200 400 300",
     "hint": "inspect X Y W H — служебная команда нейросети (увеличить область скриншота); в пресете обычно не нужна."},
    {"group": "Служебные (для нейросети)", "cmd": "done", "title": "Завершить с итогом", "template": 'done "Готово"',
     "hint": 'done "итог" — служебная команда нейросети (завершить работу); в пресете обычно не нужна.'},
]
