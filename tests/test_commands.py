# -*- coding: utf-8 -*-
"""Тесты разбора команд Sky (без сети и без Windows API)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky.commands import (  # noqa: E402
    MAX_TYPE_CHARS,
    MAX_WAIT_MS,
    describe,
    kind_of,
    marker_of,
    parse_line,
)


class ParseCommandTests(unittest.TestCase):
    def ok(self, line: str):
        cmd = parse_line(line)
        self.assertIsNotNone(cmd, line)
        self.assertIsNone(cmd.error, f"{line!r}: {cmd.error}")
        return cmd

    def bad(self, line: str):
        cmd = parse_line(line)
        self.assertIsNotNone(cmd)
        self.assertIsNotNone(cmd.error, f"ожидалась ошибка для {line!r}")
        return cmd

    def test_empty_and_comments(self):
        for line in ["", "   ", "# комментарий", "// note", "```", "```text", "~~~"]:
            self.assertIsNone(parse_line(line))

    def test_markdown_wrappers_are_stripped(self):
        cmd = self.ok("- click(100, 200)")
        self.assertEqual(cmd.name, "click")
        self.assertEqual(cmd.args["x"], 100)
        self.assertEqual(cmd.args["y"], 200)
        cmd = self.ok("1. move 5 6")
        self.assertEqual((cmd.args["x"], cmd.args["y"]), (5, 6))
        cmd = self.ok("`wait 250`")
        self.assertEqual(cmd.args["ms"], 250)

    def test_move(self):
        cmd = self.ok("move 12 34")
        self.assertEqual(cmd.args, {"x": 12, "y": 34})
        self.bad("move 12")
        self.bad("move")

    def test_click(self):
        cmd = self.ok("click 10 20")
        self.assertEqual(cmd.args, {"x": 10, "y": 20, "button": "left", "count": 1})
        cmd = self.ok("click 10 20 right")
        self.assertEqual(cmd.args["button"], "right")
        cmd = self.ok("click 10 20 middle 2")
        self.assertEqual(cmd.args["button"], "middle")
        self.assertEqual(cmd.args["count"], 2)
        cmd = self.ok("click 10 20 left x3")
        self.assertEqual(cmd.args["count"], 3)
        cmd = self.ok("click 10 20 x99")
        self.assertEqual(cmd.args["count"], 5)  # ограничение MAX_COUNT

    def test_double_and_drag_and_scroll(self):
        cmd = self.ok("double 7 8")
        self.assertEqual(cmd.args, {"x": 7, "y": 8, "button": "left", "count": 2})
        self.bad("double 7")
        cmd = self.ok("drag 1 2 3 4")
        self.assertEqual(cmd.args, {"x1": 1, "y1": 2, "x2": 3, "y2": 4})
        self.bad("drag 1 2 3")
        cmd = self.ok("scroll 50 60 -3 5")
        self.assertEqual(cmd.args, {"x": 50, "y": 60, "dx": -3, "dy": 5})
        self.bad("scroll 50 60 5")

    def test_type_text_and_escapes(self):
        cmd = self.ok('type "hello world"')
        self.assertEqual(cmd.args["text"], "hello world")
        cmd = self.ok('type "line1\\nline2 \\"quoted\\" \\\\ end"')
        self.assertEqual(cmd.args["text"], 'line1\nline2 "quoted" \\ end')
        # без кавычек — весь остаток строки
        cmd = self.ok("type hello world")
        self.assertEqual(cmd.args["text"], "hello world")
        self.bad("type")
        self.bad('type "   "')
        cmd = self.bad("type " + "x" * (MAX_TYPE_CHARS + 5))
        self.assertIn("too long", cmd.error)

    def test_press_combos(self):
        cmd = self.ok("press ctrl+c")
        self.assertEqual(cmd.args["keys"], ["ctrl", "c"])
        cmd = self.ok('press "ctrl+shift+esc"')
        self.assertEqual(cmd.args["keys"], ["ctrl", "shift", "escape"])
        cmd = self.ok("press ctrl++")
        self.assertEqual(cmd.args["keys"], ["ctrl", "+"])
        cmd = self.ok("press enter")
        self.assertEqual(cmd.args["keys"], ["return"])
        self.bad("press nosuchkey")
        self.bad("press")

    def test_hold_release(self):
        cmd = self.ok("hold shift")
        self.assertEqual(cmd.args, {"target": "key", "key": "shift"})
        cmd = self.ok("hold mouse right")
        self.assertEqual(cmd.args, {"target": "mouse", "button": "right"})
        cmd = self.ok("release mouse")
        self.assertEqual(cmd.args, {"target": "mouse", "button": "left"})
        cmd = self.ok("release ctrl")
        self.assertEqual(cmd.args, {"target": "key", "key": "ctrl"})
        self.bad("hold")
        self.bad("hold mouse upside")
        self.bad("hold nosuchkey")

    def test_wait_and_inspect(self):
        cmd = self.ok("wait 500")
        self.assertEqual(cmd.args["ms"], 500)
        cmd = self.ok("wait 999999")
        self.assertEqual(cmd.args["ms"], MAX_WAIT_MS)
        self.bad("wait")
        cmd = self.ok("inspect 10 20 300 200")
        self.assertEqual(cmd.args, {"x": 10, "y": 20, "w": 300, "h": 200})
        self.bad("inspect 10 20 0 200")
        self.bad("inspect 10 20 30")

    def test_ask_options(self):
        cmd = self.ok('ask "Какой файл удалить?" [report.txt | notes.txt | photo.jpg]')
        self.assertEqual(cmd.name, "ask")
        self.assertEqual(cmd.args["text"], "Какой файл удалить?")
        self.assertEqual(cmd.args["options"], ["report.txt", "notes.txt", "photo.jpg"])
        # скобки необязательны, дубли и пустые варианты отбрасываются
        cmd = self.ok('ask "Что делаем?" да | нет | ДА | "" | потом')
        self.assertEqual(cmd.args["options"], ["да", "нет", "потом"])
        # простой ask без вариантов
        cmd = self.ok('ask "Точно?"')
        self.assertNotIn("options", cmd.args)
        # не больше 6 вариантов и каждый не длиннее 80 символов
        many = "|".join(f"вариант {i}" for i in range(10))
        cmd = self.ok(f'ask "Выбери?" [{many}]')
        self.assertEqual(len(cmd.args["options"]), 6)
        long_opt = "я" * 200
        cmd = self.ok(f'ask "Выбери?" [{long_opt}|второй]')
        self.assertEqual(len(cmd.args["options"][0]), 80)
        # пустые скобки — как обычный ask
        cmd = self.ok('ask "Вопрос?" []')
        self.assertNotIn("options", cmd.args)
        self.assertTrue(describe(cmd))

    def test_text_commands(self):
        for name in ("say", "note", "done", "ask", "confirm", "clip", "open", "run"):
            cmd = self.ok(f'{name} "some text"')
            self.assertEqual(cmd.name, name)
            self.assertEqual(cmd.args["text"], "some text")
            self.bad(f"{name}")
            self.bad(f'{name} ""')

    def test_unknown(self):
        cmd = self.bad("fly to the moon")
        self.assertEqual(cmd.name, "fly")

    def test_monitor(self):
        cmd = self.ok("monitor 2")
        self.assertEqual(cmd.args, {"index": 2, "auto": False})
        cmd = self.ok("monitor auto")
        self.assertEqual(cmd.args, {"index": None, "auto": True})
        cmd = self.ok("monitor")
        self.assertEqual(cmd.args, {"index": None, "auto": True})
        self.bad("monitor left")
        self.assertIn("monitor", describe(self.ok("monitor 2")).lower())
        self.assertEqual(kind_of(self.ok("monitor 2")), "zoom")
        self.assertEqual(marker_of(self.ok("monitor 2"))["kind"], "chip")

    def test_describe_kind_marker(self):
        samples = [
            "move 1 2", "click 1 2", "click 1 2 right 2", "double 1 2", "drag 1 2 3 4",
            "scroll 1 2 0 3", "type \"hi\"", "press ctrl+s", "hold shift", "release mouse left",
            "wait 100", "inspect 0 0 10 10", "say \"hi\"", "note \"plan\"", "done \"ok\"",
            "ask \"q?\"", "confirm \"sure?\"", "clip \"txt\"", "open notepad", "run dir",
            "monitor 2", "monitor auto",
        ]
        for line in samples:
            cmd = parse_line(line)
            self.assertIsNotNone(cmd, line)
            self.assertIsNone(cmd.error, f"{line}: {cmd.error}")
            d = describe(cmd)
            self.assertTrue(d and isinstance(d, str), line)
            self.assertTrue(kind_of(cmd), line)
        self.assertEqual(kind_of(parse_line("click 1 2")), "mouse")
        self.assertEqual(kind_of(parse_line("press enter")), "keyboard")
        self.assertEqual(kind_of(parse_line("run dir")), "shell")
        self.assertEqual(kind_of(parse_line("fly 1 2")), "error")

        m = marker_of(parse_line("click 10 20"))
        self.assertEqual(m["kind"], "click")
        self.assertEqual((m["x"], m["y"]), (10, 20))
        m = marker_of(parse_line("drag 1 2 3 4"))
        self.assertEqual(m["kind"], "drag")
        self.assertEqual(marker_of(parse_line("type \"abc\"")), {"kind": "chip", "text": 'Input: "abc"', "icon": "keyboard"})
        self.assertIsNone(marker_of(parse_line("wait 100")))
        self.assertIsNone(marker_of(parse_line("fly 1 2")))

    def test_describe_error_does_not_crash(self):
        cmd = parse_line("no_such_command")
        self.assertIn("not a command", describe(cmd))


if __name__ == "__main__":
    unittest.main()
