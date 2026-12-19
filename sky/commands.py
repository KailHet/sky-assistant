# -*- coding: utf-8 -*-
"""Язык команд Sky: разбор строк, которые пишет модель, и человеческие описания."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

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


def parse_line(line: str) -> Command | None:
    """Разобрать одну строку ответа модели. None — не команда (пусто/комментарий)."""
    s = clean_line(line)
    if s is None:
        return None
    m = _WORD.match(s)
    if not m:
        return Command("unknown", s, error="не похоже на команду")
    word = m.group(1).lower()
    rest = m.group(2).strip()

    if word == "move":
        n = _nums(rest)
        if len(n) < 2:
            return Command(word, s, error="move требует X Y")
        return Command(word, s, {"x": n[0], "y": n[1]})

    if word == "click":
        n = _nums(rest)
        if len(n) < 2:
            return Command(word, s, error="click требует X Y")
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
            return Command(word, s, error="double требует X Y")
        return Command(word, s, {"x": n[0], "y": n[1], "button": "left", "count": 2})

    if word == "drag":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error="drag требует X1 Y1 X2 Y2")
        return Command(word, s, {"x1": n[0], "y1": n[1], "x2": n[2], "y2": n[3]})

    if word == "scroll":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error="scroll требует X Y DX DY")
        return Command(word, s, {"x": n[0], "y": n[1], "dx": n[2], "dy": n[3]})

    if word == "inspect":
        n = _nums(rest)
        if len(n) < 4:
            return Command(word, s, error="inspect требует X Y W H")
        x, y, w, h = n[0], n[1], n[2], n[3]
        if w <= 0 or h <= 0:
            return Command(word, s, error="inspect: ширина и высота должны быть положительными")
        return Command(word, s, {"x": x, "y": y, "w": w, "h": h})

    if word in ("type", "say", "note", "done", "ask", "confirm", "clip", "open", "run"):
        text = _parse_quoted(rest)
        if text is None or text.strip() == "":
            return Command(word, s, error=f"{word} требует текст в кавычках")
        if word == "type" and len(text) > MAX_TYPE_CHARS:
            return Command(word, s, error=f"type: слишком длинный текст ({len(text)} симв., максимум {MAX_TYPE_CHARS})")
        return Command(word, s, {"text": text})

    if word == "press":
        combo = rest.strip().strip("`").strip()
        if len(combo) >= 2 and combo[0] == combo[-1] and combo[0] in "\"'":
            combo = combo[1:-1]
        try:
            keys = parse_combo(combo)
        except ValueError as e:
            return Command(word, s, error=f"press: {e}")
        return Command(word, s, {"keys": keys})

    if word in ("hold", "release"):
        low = rest.strip().lower()
        if not low:
            return Command(word, s, error=f"{word} требует клавишу или «mouse [left|right|middle]»")
        if low.startswith("mouse"):
            btn = low[5:].strip() or "left"
            if btn not in ("left", "right", "middle"):
                return Command(word, s, error=f"{word} mouse: неизвестная кнопка «{btn}»")
            return Command(word, s, {"target": "mouse", "button": btn})
        key = normalize_key(low.split()[0])
        if key is None:
            return Command(word, s, error=f"{word}: неизвестная клавиша «{low}»")
        return Command(word, s, {"target": "key", "key": key})

    if word == "wait":
        n = _nums(rest)
        if not n:
            return Command(word, s, error="wait требует число миллисекунд")
        ms = max(0, min(MAX_WAIT_MS, n[0]))
        return Command(word, s, {"ms": ms})

    if word == "monitor":
        low = rest.strip().lower()
        if not low or low in ("auto", "default"):
            return Command(word, s, {"index": None, "auto": True})
        n = _nums(low)
        if not n:
            return Command(word, s, error="monitor требует номер монитора (1, 2, ...) или auto")
        return Command(word, s, {"index": n[0], "auto": False})

    return Command(word, s, error=f"неизвестная команда «{word}»")


def short(text: str, limit: int = 80) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


_BUTTONS = {"left": "ЛКМ", "right": "ПКМ", "middle": "СКМ"}


def describe(cmd: Command) -> str:
    """Понятное человеку описание команды (для ленты действий)."""
    if cmd.error:
        return f"Непонятная команда: {short(cmd.raw, 70)}"
    n = cmd.name
    a = cmd.args
    if n == "move":
        return f"Навести курсор в ({a['x']}, {a['y']})"
    if n == "click":
        if a["count"] == 2 and a["button"] == "left":
            return f"Двойной клик в ({a['x']}, {a['y']})"
        if a["count"] == 1:
            return f"Клик {_BUTTONS[a['button']]} в ({a['x']}, {a['y']})"
        return f"{a['count']}× клик {_BUTTONS[a['button']]} в ({a['x']}, {a['y']})"
    if n == "double":
        return f"Двойной клик в ({a['x']}, {a['y']})"
    if n == "drag":
        return f"Перетащить из ({a['x1']}, {a['y1']}) в ({a['x2']}, {a['y2']})"
    if n == "scroll":
        parts = []
        if a["dy"]:
            parts.append(f"{'вниз' if a['dy'] > 0 else 'вверх'} на {abs(a['dy'])}")
        if a["dx"]:
            parts.append(f"{'вправо' if a['dx'] > 0 else 'влево'} на {abs(a['dx'])}")
        return f"Прокрутка {' и '.join(parts) or 'без движения'} в ({a['x']}, {a['y']})"
    if n == "type":
        return f"Напечатать «{short(a['text'], 70)}»"
    if n == "press":
        return f"Нажать {pretty_combo(a['keys'])}"
    if n == "hold":
        if a["target"] == "mouse":
            return f"Зажать {_BUTTONS[a['button']]} мыши"
        return f"Зажать клавишу {pretty_key(a['key'])}"
    if n == "release":
        if a["target"] == "mouse":
            return f"Отпустить {_BUTTONS[a['button']]} мыши"
        return f"Отпустить клавишу {pretty_key(a['key'])}"
    if n == "wait":
        return f"Подождать {a['ms']} мс"
    if n == "inspect":
        return f"Приблизить область ({a['x']}, {a['y']}, {a['w']}×{a['h']})"
    if n == "monitor":
        if a.get("index") is None:
            return "Показать монитор активного окна (авто)"
        return f"Переключиться на монитор №{a['index']}"
    if n == "say":
        return f"Сказать: «{short(a['text'], 120)}»"
    if n == "note":
        return a["text"]
    if n == "done":
        return f"Готово: {short(a['text'], 120)}"
    if n == "ask":
        return f"Вопрос пользователю: «{short(a['text'], 120)}»"
    if n == "confirm":
        return f"Запросить подтверждение: «{short(a['text'], 120)}»"
    if n == "clip":
        return f"Скопировать в буфер: «{short(a['text'], 60)}»"
    if n == "open":
        return f"Открыть: {short(a['text'], 80)}"
    if n == "run":
        return f"Выполнить команду: {short(a['text'], 90)}"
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


def marker_of(cmd: Command) -> dict | None:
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
        return {"kind": "chip", "text": f"Ввод: «{short(a['text'], 48)}»", "icon": "keyboard"}
    if n == "press":
        return {"kind": "chip", "text": f"Клавиши: {pretty_combo(a['keys'])}", "icon": "keyboard"}
    if n in ("hold", "release"):
        return {"kind": "chip", "text": describe(cmd), "icon": "keyboard"}
    if n == "open":
        return {"kind": "chip", "text": f"Открыть: {short(a['text'], 48)}", "icon": "open"}
    if n == "run":
        return {"kind": "chip", "text": f"Команда: {short(a['text'], 48)}", "icon": "shell"}
    if n == "clip":
        return {"kind": "chip", "text": "Текст скопирован в буфер", "icon": "clip"}
    if n == "monitor":
        if a.get("index") is None:
            return {"kind": "chip", "text": "Монитор: авто", "icon": "zoom"}
        return {"kind": "chip", "text": f"Монитор №{a['index']}", "icon": "zoom"}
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
    {"group": "Прочее", "cmd": "ask", "title": "Спросить пользователя", "template": 'ask "вопрос"',
     "hint": 'ask "вопрос" — задать вопрос и дождаться ответа в окне Sky.'},
    {"group": "Прочее", "cmd": "confirm", "title": "Запросить подтверждение", "template": 'confirm "Выполнить действие?"',
     "hint": 'confirm "вопрос" — спросить подтверждение (да/нет); если ответить «нет», пресет остановится.'},
    {"group": "Прочее", "cmd": "note", "title": "Заметка в журнал", "template": 'note "заметка"',
     "hint": 'note "текст" — записать заметку в журнал запуска.'},
    {"group": "Служебные (для нейросети)", "cmd": "inspect", "title": "Приблизить область экрана", "template": "inspect 100 200 400 300",
     "hint": "inspect X Y W H — служебная команда нейросети (увеличить область скриншота); в пресете обычно не нужна."},
    {"group": "Служебные (для нейросети)", "cmd": "done", "title": "Завершить с итогом", "template": 'done "Готово"',
     "hint": 'done "итог" — служебная команда нейросети (завершить работу); в пресете обычно не нужна.'},
]
