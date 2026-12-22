# -*- coding: utf-8 -*-
"""Тесты пресетов (макросов): хранение, шаги, сопоставление фраз, запуск агентом."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import sky.agent as agent_mod  # noqa: E402
from sky import presets  # noqa: E402
from sky import screen  # noqa: E402
from sky.presets import (  # noqa: E402
    delete_preset, find_preset, load_presets, match_command, normalize_preset,
    parse_aliases, parse_steps, save_preset, save_presets, slugify, steps_to_text,
    word_match,
)
from test_agent import AgentTestBase, wait_until  # noqa: E402

try:
    from PIL import Image  # noqa: E402
except Exception:  # pragma: no cover
    Image = None


PLANERKA = {
    "name": "Планерка",
    "aliases": ["планёрка", "актовый зал"],
    "description": "Телемост + камеры + TrueConf",
    "steps": ["open C:\\browser.lnk", "wait 100", "click 10 20"],
}


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-presets-")
        self.path = Path(self.tmp.name) / "presets.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_slugify(self):
        self.assertEqual(slugify("Планерка"), "planerka")
        self.assertEqual(slugify("Планерка в актовом зале!"), "planerka-v-aktovom-zale")
        self.assertEqual(slugify(""), "preset")
        self.assertEqual(slugify("!!!"), "preset")
        self.assertLessEqual(len(slugify("щ" * 200)), 40)

    def test_parse_steps(self):
        text = "# комментарий\n\nopen C:\\a.lnk\n  wait 100  \r\n// ещё комментарий\n```\n- click 10 20\nmove 1 2\n"
        self.assertEqual(parse_steps(text), ["open C:\\a.lnk", "wait 100", "click 10 20", "move 1 2"])
        self.assertEqual(parse_steps(["wait 5", " ", "# x", "click 1 2"]), ["wait 5", "click 1 2"])
        self.assertEqual(parse_steps(None), [])
        self.assertEqual(parse_steps(""), [])
        many = ["wait 1"] * (presets.MAX_STEPS + 50)
        self.assertEqual(len(parse_steps(many)), presets.MAX_STEPS)

    def test_steps_to_text_roundtrip(self):
        steps = ["open C:\\a.lnk", "click 10 20", "type \"привет\""]
        self.assertEqual(parse_steps(steps_to_text(steps)), steps)

    def test_parse_aliases(self):
        self.assertEqual(parse_aliases("планерка, актовый зал; утреннее совещание\nконференция"),
                         ["планерка", "актовый зал", "утреннее совещание", "конференция"])
        # ё и е считаются одной буквой: дубли отбрасываются
        self.assertEqual(parse_aliases("планерка, планёрка"), ["планерка"])
        self.assertEqual(parse_aliases("дубль, ДУБЛЬ"), ["дубль"])
        self.assertEqual(parse_aliases(["a", " b ", ""]), ["a", "b"])
        self.assertEqual(parse_aliases(None), [])
        self.assertEqual(len(parse_aliases(";".join(f"x{i}" for i in range(50)))), presets.MAX_ALIASES)

    def test_normalize_preset_validation(self):
        with self.assertRaises(ValueError):
            normalize_preset({"name": "", "steps": ["wait 1"]})
        with self.assertRaises(ValueError):
            normalize_preset({"name": "X", "steps": ["# только комментарий", ""]})

    def test_instruction_field(self):
        # пресет может состоять только из инструкции для нейросети — без шагов
        pr = normalize_preset({"name": "Открой почту",
                               "instruction": "  Открой почту Mail.ru и войди\nпо логину …  "})
        self.assertEqual(pr["instruction"], "Открой почту Mail.ru и войди\nпо логину …")
        self.assertEqual(pr["steps"], [])
        self.assertEqual(pr["id"], "otkroy-pochtu")
        # пустая инструкция + пустые шаги — ошибка
        with self.assertRaises(ValueError):
            normalize_preset({"name": "X", "steps": [], "instruction": "   "})
        # у обычного пресета без инструкции поле пустое
        self.assertEqual(normalize_preset(PLANERKA)["instruction"], "")
        # длина ограничена
        long_pr = normalize_preset({"name": "X", "instruction": "я" * (presets.MAX_INSTRUCTION + 100)})
        self.assertEqual(len(long_pr["instruction"]), presets.MAX_INSTRUCTION)

    def test_normalize_preset_defaults(self):
        pr = normalize_preset(PLANERKA)
        self.assertEqual(pr["id"], "planerka")
        self.assertEqual(pr["name"], "Планерка")
        self.assertEqual(pr["aliases"], ["планёрка", "актовый зал"])
        self.assertEqual(pr["steps"], PLANERKA["steps"])
        self.assertEqual(pr["delay_ms"], presets.DEFAULT_DELAY_MS)
        self.assertIsInstance(pr["created"], float)
        self.assertIsInstance(pr["updated"], float)

    def test_normalize_preset_limits(self):
        pr = normalize_preset({"name": "  Имя   с пробелами  ", "steps": ["wait 1"], "delay_ms": 999999,
                               "description": "d" * 900})
        self.assertEqual(pr["name"], "Имя с пробелами")
        self.assertEqual(pr["delay_ms"], presets.MAX_DELAY_MS)
        self.assertEqual(len(pr["description"]), presets.MAX_DESC)
        pr2 = normalize_preset({"name": "X", "steps": ["wait 1"], "delay_ms": -5})
        self.assertEqual(pr2["delay_ms"], 0)
        pr3 = normalize_preset({"name": "X", "steps": ["wait 1"], "delay_ms": "abc"})
        self.assertEqual(pr3["delay_ms"], presets.DEFAULT_DELAY_MS)

    def test_normalize_preset_ids(self):
        pr = normalize_preset({"id": "my_id-1", "name": "X", "steps": ["wait 1"]}, existing_ids=set())
        self.assertEqual(pr["id"], "my_id-1")
        pr2 = normalize_preset({"id": "my_id-1", "name": "Другое", "steps": ["wait 1"]}, existing_ids={"my_id-1"})
        self.assertEqual(pr2["id"], "drugoe")
        self.assertNotEqual(pr2["id"], "my_id-1")
        pr3 = normalize_preset({"id": "плохой id!", "name": "Имя", "steps": ["wait 1"]}, existing_ids=set())
        self.assertEqual(pr3["id"], "imya")
        pr4 = normalize_preset({"id": "x" * 100, "name": "Имя", "steps": ["wait 1"]}, existing_ids=set())
        self.assertNotEqual(pr4["id"], "x" * 100)
        self.assertRegex(pr4["id"], r"^[A-Za-z0-9._\-]{1,64}$")

    def test_save_load_delete(self):
        self.assertEqual(load_presets(self.path), [])
        pr = save_preset(PLANERKA, path=self.path)
        self.assertTrue(self.path.exists())
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)
        self.assertEqual(len(raw["presets"]), 1)
        loaded = load_presets(self.path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["id"], pr["id"])
        self.assertEqual(loaded[0]["steps"], PLANERKA["steps"])
        # не осталось временных файлов
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["presets.json"])

        pr2 = save_preset({"name": "Вторая", "steps": ["wait 2"]}, path=self.path)
        self.assertEqual(len(load_presets(self.path)), 2)

        # обновление по id сохраняет created
        old_created = loaded[0]["created"]
        upd = save_preset({"id": pr["id"], "name": "Планерка (обновлено)", "steps": ["wait 5"]},
                          path=self.path)
        self.assertEqual(upd["id"], pr["id"])
        self.assertEqual(upd["created"], old_created)
        self.assertEqual(upd["name"], "Планерка (обновлено)")
        self.assertEqual(upd["steps"], ["wait 5"])
        self.assertEqual(len(load_presets(self.path)), 2)

        self.assertTrue(delete_preset(pr["id"], path=self.path))
        self.assertFalse(delete_preset(pr["id"], path=self.path))
        left = load_presets(self.path)
        self.assertEqual([p["id"] for p in left], [pr2["id"]])

    def test_load_corrupted_and_legacy(self):
        self.path.write_text("не json", encoding="utf-8")
        self.assertEqual(load_presets(self.path), [])
        # старый формат: просто список
        save_presets([PLANERKA], path=self.path)
        self.assertEqual(len(load_presets(self.path)), 1)
        self.path.write_text(json.dumps([{"name": "А", "steps": ["wait 1"]}]), encoding="utf-8")
        self.assertEqual(load_presets(self.path)[0]["name"], "А")

    def test_monitor_and_shot_size_fields(self):
        self.assertIsNone(presets.parse_monitor(None))
        self.assertEqual(presets.parse_monitor(2), 2)
        self.assertEqual(presets.parse_monitor("2"), 2)
        self.assertIsNone(presets.parse_monitor("auto"))
        self.assertIsNone(presets.parse_monitor(""))
        self.assertIsNone(presets.parse_monitor(True))
        self.assertIsNone(presets.parse_monitor(0))
        self.assertIsNone(presets.parse_monitor(99))
        self.assertEqual(presets.parse_shot_size([1400, 788]), [1400, 788])
        self.assertEqual(presets.parse_shot_size(("640", "360")), [640, 360])
        self.assertIsNone(presets.parse_shot_size([1400]))
        self.assertIsNone(presets.parse_shot_size("1400x788"))
        self.assertIsNone(presets.parse_shot_size([0, 100]))

        pr = normalize_preset({"name": "Монитор", "steps": ["click 1 2"], "monitor": 2, "shot_size": [1400, 788]})
        self.assertEqual(pr["monitor"], 2)
        self.assertEqual(pr["shot_size"], [1400, 788])
        pr2 = normalize_preset({"name": "Авто", "steps": ["click 1 2"], "monitor": "auto"})
        self.assertIsNone(pr2["monitor"])
        self.assertIsNone(pr2["shot_size"])

        saved = save_preset({"name": "На втором", "steps": ["click 10 20"], "monitor": 2,
                             "shot_size": [1400, 788]}, path=self.path)
        loaded = load_presets(self.path)[0]
        self.assertEqual(saved["id"], loaded["id"])
        self.assertEqual(loaded["monitor"], 2)
        self.assertEqual(loaded["shot_size"], [1400, 788])

    def test_find_preset(self):
        a = save_preset(PLANERKA, path=self.path)
        b = save_preset({"name": "Скриншот", "aliases": ["снимок"], "steps": ["wait 1"]}, path=self.path)
        items = load_presets(self.path)
        self.assertEqual(find_preset(items, a["id"])["id"], a["id"])
        self.assertEqual(find_preset(items, "планерка")["id"], a["id"])
        self.assertEqual(find_preset(items, "Планёрка")["id"], a["id"])
        self.assertEqual(find_preset(items, "снимок")["id"], b["id"])
        self.assertIsNone(find_preset(items, "нет такого"))
        self.assertIsNone(find_preset(items, ""))


class MatchTests(unittest.TestCase):
    PRESETS = [
        {"id": "planerka", "name": "Планерка", "aliases": ["планёрка", "актовый зал"]},
        {"id": "trueconf", "name": "Большая конференция", "aliases": ["конференция"]},
        {"id": "steam", "name": "Steam", "aliases": ["стим"]},
    ]

    def match(self, text):
        pr = match_command(text, self.PRESETS)
        return pr["id"] if pr else None

    def test_word_match(self):
        self.assertTrue(word_match("планерка", "планерка"))
        self.assertTrue(word_match("планерка", "планерку"))
        self.assertTrue(word_match("актовый", "актовом"))
        self.assertTrue(word_match("конференция", "конференции"))
        self.assertFalse(word_match("музыка", "планерка"))
        self.assertFalse(word_match("зал", "зале"))      # короткие слова — только точно
        self.assertFalse(word_match("стол", "стул"))
        self.assertTrue(word_match("steam", "steam"))

    def test_basic_phrases(self):
        self.assertEqual(self.match("Включи планерку"), "planerka")
        self.assertEqual(self.match("планерка"), "planerka")
        self.assertEqual(self.match("Скай, включи планёрку"), "planerka")
        self.assertEqual(self.match("запусти пресет планерка"), "planerka")
        self.assertEqual(self.match("включи планерку в актовом зале"), "planerka")
        self.assertEqual(self.match("включи актовый зал"), "planerka")
        self.assertEqual(self.match("давай большую конференцию"), "trueconf")
        self.assertEqual(self.match("запусти конференцию, пожалуйста"), "trueconf")
        self.assertEqual(self.match("открой Steam"), "steam")
        self.assertEqual(self.match("запусти стим"), "steam")
        self.assertEqual(self.match("включи пресет Steam"), "steam")

    def test_typos_and_padezh(self):
        self.assertEqual(self.match("включи планерке"), "planerka")
        self.assertEqual(self.match("планеркy"), "planerka")

    def test_false_positives(self):
        self.assertIsNone(self.match("включи музыку"))
        self.assertIsNone(self.match("открой блокнот"))
        self.assertIsNone(self.match(""))
        self.assertIsNone(self.match("   ,,,   "))
        self.assertIsNone(match_command("включи планерку", []))
        self.assertIsNone(match_command("", self.PRESETS))

    def test_longest_candidate_wins(self):
        items = [
            {"id": "a", "name": "Зал", "aliases": []},
            {"id": "b", "name": "Актовый зал", "aliases": []},
        ]
        self.assertEqual(match_command("включи актовый зал", items)["id"], "b")
        self.assertEqual(match_command("включи зал", items)["id"], "a")

    def test_next_episode_does_not_trigger_next_track(self):
        items = [{"id": "sled-trek", "name": "след трек",
                  "aliases": ["следующий трек", "следующая песня", "следующее"]}]
        # «Скай, включи следующую серию» — про аниме, это НЕ пресет «следующее»
        self.assertIsNone(match_command("включи следующую серию", items))
        self.assertIsNone(match_command("Скай, включи следующую серию", items))
        self.assertIsNone(match_command("включи следующую главу аниме", items))
        # а свои фразы по-прежнему работают
        self.assertEqual(match_command("включи следующую песню", items)["id"], "sled-trek")
        self.assertEqual(match_command("включи следующий трек", items)["id"], "sled-trek")
        self.assertEqual(match_command("включи следующее", items)["id"], "sled-trek")

    def test_wrapper_words_inside_preset_name(self):
        items = [{"id": "pochta", "name": "Открой почту", "aliases": ["почта"]}]
        self.assertEqual(match_command("Скай, открой почту", items)["id"], "pochta")
        self.assertEqual(match_command("открой почту", items)["id"], "pochta")
        self.assertEqual(match_command("включи почту", items)["id"], "pochta")
        self.assertIsNone(match_command("открой холодильник", items))


class ActionCatalogTests(unittest.TestCase):
    def test_every_catalog_template_parses(self):
        from sky.commands import ACTION_CATALOG, parse_line
        seen = set()
        for a in ACTION_CATALOG:
            for key in ("group", "cmd", "title", "template", "hint"):
                self.assertTrue(str(a.get(key) or "").strip(), f"пустое поле {key} у {a}")
            cmd = parse_line(a["template"])
            self.assertIsNotNone(cmd, a["template"])
            self.assertIsNone(cmd.error, f"{a['template']}: {cmd.error}")
            self.assertEqual(cmd.name, a["cmd"])
            seen.add(a["cmd"])
        for name in ("move", "click", "double", "drag", "scroll", "inspect", "monitor",
                     "type", "say", "note", "done", "ask", "confirm", "clip", "open", "run",
                     "press", "hold", "release", "wait"):
            self.assertIn(name, seen, f"в списке действий нет команды {name}")


class PermissiveInput:
    """Ввод, который всё принимает и записывает вызовы."""

    def __init__(self):
        self.ops = []
        self.released = 0

    def state(self):
        return {"keys": [], "mouse": []}

    def release_all(self):
        self.released += 1

    def move_to(self, x, y, settle=0.02):
        self.ops.append(("move_to", x, y))

    def click(self, x, y, button="left", count=1):
        self.ops.append(("click", x, y, button, count))

    def type_text(self, text):
        self.ops.append(("type", text))

    def press_combo(self, keys):
        self.ops.append(("press", tuple(keys)))

    def drag(self, *a, **kw):
        self.ops.append(("drag",) + a)

    def scroll(self, *a, **kw):
        self.ops.append(("scroll",) + a)

    def hold(self, *a, **kw):
        self.ops.append(("hold",) + a)

    def release(self, *a, **kw):
        self.ops.append(("release",) + a)


class AgentPresetTests(AgentTestBase):
    def start_preset(self, preset, dry_run=True):
        res = self.agent.start_preset(preset, dry_run=dry_run)
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение пресета")
        run_dir = Path(self.tmp.name) / "runs" / res["run_id"]
        return res, run_dir

    def preset(self, steps, **kw):
        return normalize_preset({"name": "Тест", "steps": steps, "delay_ms": 0, **kw})

    def _multi_monitors(self):
        self.monitors = [
            {"index": 1, "left": 0, "top": 0, "width": 1280, "height": 720,
             "work": (0, 0, 1280, 700), "primary": True, "device": "TEST1"},
            {"index": 2, "left": 1280, "top": 0, "width": 1920, "height": 1080,
             "work": (1280, 0, 3200, 1040), "primary": False, "device": "TEST2"},
        ]
        self.cfg.update({"capture_mode": "monitor", "screenshot_max_side": 1400})

    def _fake_capture_rects(self, max_side=1400, quality=78, rect=None):
        """Захват, учитывающий rect монитора: монитор #1 — 1280x720, #2 — 1400x788."""
        if rect is None:
            left, top = 0, 0
            w = max(m["left"] + m["width"] for m in self.monitors)
            h = max(m["top"] + m["height"] for m in self.monitors)
        else:
            left, top, w, h = rect
        full = Image.new("RGB", (w, h), (40, 90, 160))
        img = screen.downscale(full, max_side or 1400)
        jpeg = screen.to_jpeg(img, 78)
        return screen.Shot(img=img, jpeg=jpeg, full=full, rect=(left, top, w, h), ts=time.time())

    def test_preset_pins_its_monitor_when_cursor_on_other(self):
        self._multi_monitors()
        self.cursor = (2000, 300)  # курсор на мониторе #2
        pinp = PermissiveInput()
        pr = self.preset(["click 100 200"], monitor=1, shot_size=[1280, 720])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "capture", self._fake_capture_rects), \
             mock.patch.object(screen, "_cursor_xy", lambda: self.cursor), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            self.assertEqual(screen.pick_monitor(None, self.monitors)["index"], 2)
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 1)
        _, x, y, button, count = clicks[0]
        self.assertEqual((button, count), ("left", 1))
        # скриншот монитора #1 (1280x720), а не #2: физические координаты без сдвига 1280
        self.assertAlmostEqual(x, 100.5, places=3)
        self.assertAlmostEqual(y, 200.5, places=3)
        self.assertLess(x, 1280)
        actions = self.timeline("action")
        self.assertEqual(actions[0]["shot_monitor"], 1)
        self.assertEqual(actions[0]["shot_size"], [1280, 720])
        self.assertEqual(self.agent.last_actions_meta(), {"monitor": 1, "shot_size": [1280, 720]})

    def test_preset_on_second_monitor_uses_its_offset(self):
        self._multi_monitors()
        self.cursor = (100, 100)  # курсор на мониторе #1
        pinp = PermissiveInput()
        pr = self.preset(["click 10 20"], monitor=2, shot_size=[1400, 788])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "capture", self._fake_capture_rects), \
             mock.patch.object(screen, "_cursor_xy", lambda: self.cursor), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            self.assertEqual(screen.pick_monitor(None, self.monitors)["index"], 1)
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 1)
        _, x, y, _, _ = clicks[0]
        exp_x = 1280 + (10 + 0.5) * 1920 / 1400
        exp_y = 0 + (20 + 0.5) * 1080 / 788
        self.assertAlmostEqual(x, exp_x, places=3)
        self.assertAlmostEqual(y, exp_y, places=3)
        self.assertGreaterEqual(x, 1280)
        self.assertEqual(self.timeline("action")[0]["shot_monitor"], 2)
        self.assertEqual(self.agent.last_actions_meta(), {"monitor": 2, "shot_size": [1400, 788]})

    def test_preset_scales_coordinates_from_recorded_grid(self):
        self._multi_monitors()
        self.cursor = (2000, 300)
        pinp = PermissiveInput()
        # записано в сетке 1400x700, текущий скриншот монитора #1 — 1280x720
        pr = self.preset(["click 700 350", "double 1500 900"], monitor=1, shot_size=[1400, 700])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "capture", self._fake_capture_rects), \
             mock.patch.object(screen, "_cursor_xy", lambda: self.cursor), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done", st)
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 2)
        _, x1, y1, _, _ = clicks[0]
        ex1 = round(700 * 1280 / 1400.0)
        ey1 = round(350 * 720 / 700.0)
        self.assertAlmostEqual(x1, (ex1 + 0.5) * 1280 / 1280, places=3)
        self.assertAlmostEqual(y1, (ey1 + 0.5) * 720 / 720, places=3)
        # координаты за пределами сетки записи зажимаются внутрь скриншота
        _, x2, y2, _, count2 = clicks[1]
        self.assertEqual(count2, 2)
        self.assertAlmostEqual(x2, (1279 + 0.5), places=3)
        self.assertAlmostEqual(y2, (719 + 0.5), places=3)

    def test_preset_monitor_step_overrides_saved_monitor(self):
        self._multi_monitors()
        self.cursor = (2000, 300)
        pinp = PermissiveInput()
        pr = self.preset(["monitor 1", "click 10 20"], monitor=2, shot_size=[1400, 788])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "capture", self._fake_capture_rects), \
             mock.patch.object(screen, "_cursor_xy", lambda: self.cursor), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done", st)
        actions = self.timeline("action")
        self.assertEqual([a["name"] for a in actions], ["monitor", "click"])
        self.assertEqual(actions[1]["shot_monitor"], 1)
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 1)
        self.assertLess(clicks[0][1], 1280)

    def test_last_actions_meta_records_monitor_and_grid(self):
        self._multi_monitors()
        self.cursor = (2000, 300)  # монитор #2
        self.script = ['click 10 20\ndone "ок"']
        with mock.patch.object(screen, "capture", self._fake_capture_rects), \
             mock.patch.object(screen, "_cursor_xy", lambda: self.cursor), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            self.run_task("клик", dry_run=True)
        self.assertEqual(self.agent.last_actions(), ["click 10 20"])
        self.assertEqual(self.agent.last_actions_meta(), {"monitor": 2, "shot_size": [1400, 788]})

    def test_dry_run_preset(self):
        res, run_dir = self.start_preset(self.preset(
            ["move 10 20", "click 30 40", "type \"привет\"", "wait 10", "done \"служебное\"", "inspect 10 10 50 50"]
        ), dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["kind"], "preset")
        self.assertTrue(st["dry_run"])
        self.assertEqual(st["result"], {"ok": True, "text": 'Preset "Тест" finished: 6 step(s)'})
        # модель не вызывалась вовсе
        self.assertEqual(self.calls, [])
        # реальных действий нет
        self.assertEqual([c for c in self.fake_inp.calls if c[0] != "release_all"], [])
        actions = self.timeline("action")
        names = [a["name"] for a in actions]
        # done и inspect в пресете пропускаются
        self.assertEqual(names, ["move", "click", "type", "wait"])
        self.assertTrue(all(a["status"] == "dry" for a in actions))
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["kind"], "preset")
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["kind"], "preset")
        self.assertEqual(summary["preset_name"], "Тест")
        self.assertEqual(summary["steps"], 6)
        self.assertEqual(summary["failed_steps"], 0)
        self.assertEqual(summary["status"], "done")
        self.assertTrue(summary["result"]["ok"])
        # журнал действий для записи пресета
        self.assertEqual(self.agent.last_actions(), ["move 10 20", "click 30 40", "type \"привет\"", "wait 10"])

    def test_real_preset_no_confirm_and_input(self):
        pinp = PermissiveInput()
        self.cfg.update({"confirm_shell": True})
        run_cmds = []

        def fake_run(cmdline):
            run_cmds.append(cmdline)
            return {"ok": True, "code": 0, "output": "ok", "running": False}

        pr = self.preset(["move 10 20", "click 30 40", "type \"привет\"", "press enter",
                          "wait 10", "run notepad.exe", "done \"ok\""])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(agent_mod, "run_command", side_effect=fake_run), \
             mock.patch.object(self.agent, "_ask_user", side_effect=AssertionError("подтверждение не должно спрашиваться")):
            res, run_dir = self.start_preset(pr, dry_run=False)

        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        self.assertTrue(st["result"]["ok"])
        self.assertEqual(run_cmds, ["notepad.exe"])
        self.assertEqual([op[0] for op in pinp.ops], ["move_to", "click", "type", "press"])
        self.assertIn(("type", "привет"), pinp.ops)
        self.assertIn(("press", ("return",)), pinp.ops)
        self.assertEqual(self.calls, [])
        self.assertGreaterEqual(pinp.released, 1)
        self.assertEqual(st["turn"], 6)
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["kind"], "preset")
        self.assertEqual(summary["failed_steps"], 0)
        self.assertTrue(summary["result"]["ok"])

    def test_failed_step_counted(self):
        pr = self.preset(["wait 10", "click 99999 99999", "wait 10"])
        res, run_dir = self.start_preset(pr, dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        self.assertFalse(st["result"]["ok"])
        self.assertIn("with errors: 1 of 3", st["result"]["text"])
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["failed_steps"], 1)
        self.assertFalse(summary["result"]["ok"])

    def test_preset_validation(self):
        with self.assertRaises(ValueError):
            self.agent.start_preset({"name": "Пусто", "steps": []})
        with self.assertRaises(ValueError):
            self.agent.start_preset("не словарь")
        # запуск во время активного агента
        class _Busy:
            def is_alive(self):
                return True
        self.agent._thread = _Busy()
        try:
            with self.assertRaises(RuntimeError):
                self.agent.start_preset(self.preset(["wait 1"]))
        finally:
            self.agent._thread = None

    def test_last_actions_after_model_run(self):
        self.script = [
            'note "смотрю"\nmove 10 20\nclick 30 40\ninspect 10 10 50 50\n',
            'done "готово"',
        ]
        run_id, _ = self.run_task("задача", dry_run=True)
        self.assertEqual(self.agent.last_actions(), ["move 10 20", "click 30 40"])

    def test_preset_parameters_substituted_in_steps(self):
        pinp = PermissiveInput()
        pr = normalize_preset({
            "name": "Клик с параметрами", "delay_ms": 0,
            "params": "x=100\ny=200\nlabel=привет",
            "steps": ['click {x} {y}', 'type "{label} {user}"'],
        })
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "_cursor_xy", lambda: (100, 100)), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            self.agent.start_preset(pr, dry_run=False, variables={"x": "300", "y": "200"})
            wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                       what="завершение пресета")
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done", st)
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 1)
        _, cx, cy, _, _ = clicks[0]
        self.assertAlmostEqual(cx, 300.5, places=3)
        self.assertAlmostEqual(cy, 200.5, places=3)
        types = [op[1] for op in pinp.ops if op[0] == "type"]
        self.assertEqual(len(types), 1)
        self.assertTrue(types[0].startswith("привет "), types)
        self.assertNotIn("{user}", types[0])

    def test_preset_instruction_parameters_substituted(self):
        self.script = ['done "готово"']
        pr = normalize_preset({
            "name": "Инструкция с параметрами", "delay_ms": 0,
            "params": "label=отчёт",
            "instruction": "Открой {label} и учти дату {date}",
        })
        self.agent.start_preset(pr, dry_run=True, variables={"label": "сводка"})
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение пресета")
        self.assertTrue(self.calls, "модель должна была получить инструкцию")
        blob = json.dumps(self.calls[0], ensure_ascii=False)
        self.assertIn("Открой сводка и учти дату", blob)
        self.assertNotIn("{date}", blob)
        self.assertNotIn("{label}", blob)

    def test_preset_with_instruction_runs_ai_task(self):
        self.script = [
            'click 30 40\nwait 10\n',
            'done "Почта открыта"',
        ]
        pinp = PermissiveInput()
        pr = normalize_preset({"name": "Открой почту", "delay_ms": 0,
                               "instruction": "Открой почту Mail.ru и войди в аккаунт"})
        self.assertEqual(pr["steps"], [])
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(screen, "_cursor_xy", lambda: (100, 100)), \
             mock.patch.object(screen, "_foreground_rect", lambda: None):
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done", st)
        self.assertEqual(st["result"]["text"], "Почта открыта")
        # инструкция ушла в модель как обычная задача, шагов в пресете нет
        self.assertEqual(len(self.calls), 2)
        blob = json.dumps(self.calls[0], ensure_ascii=False)
        self.assertIn("Открой почту Mail.ru и войди в аккаунт", blob)
        clicks = [op for op in pinp.ops if op[0] == "click"]
        self.assertEqual(len(clicks), 1)
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["preset_id"], pr["id"])
        self.assertTrue(meta["agent_instruction"])
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["result"]["ok"])

    def test_preset_instruction_needs_api_key(self):
        self.cfg._data["api_key"] = ""
        with self.assertRaises(RuntimeError):
            self.agent.start_preset({"name": "Почта", "instruction": "открой почту"})

    def test_preset_stops(self):
        pinp = PermissiveInput()

        def fake_sleep(sec):
            self.agent._stop.set()

        pr = self.preset(["wait 10", "click 30 40", "click 30 40"], delay_ms=500)
        with mock.patch.object(agent_mod, "inp", lambda: pinp), \
             mock.patch.object(agent_mod.AgentController, "_sleep", side_effect=fake_sleep):
            # первый _sleep — между шагами; остановка должна дать status=stopped
            res, run_dir = self.start_preset(pr, dry_run=False)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "stopped")
        self.assertFalse(st["result"]["ok"])
        self.assertEqual([op for op in pinp.ops if op[0] == "click"], [])
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "stopped")


class PresetParamsTriggersTests(unittest.TestCase):
    def test_parse_params(self):
        params = presets.parse_params("user=manager\nreport_date={date}\n# comment\nflag\n=bad\nbad name=x\nUSER=dup")
        self.assertEqual(params, [
            {"name": "user", "label": "", "default": "manager"},
            {"name": "report_date", "label": "", "default": "{date}"},
            {"name": "flag", "label": "", "default": ""},
        ])
        self.assertEqual(presets.params_to_text(params),
                         "user=manager\nreport_date={date}\nflag")
        # словари с label и default
        params = presets.parse_params([{"name": "city", "label": "Город", "default": "Москва"}])
        self.assertEqual(params[0]["label"], "Город")
        self.assertEqual(params[0]["default"], "Москва")
        self.assertEqual(len(presets.parse_params([f"p{i}" for i in range(100)])), presets.MAX_PARAMS)

    def test_builtin_variables_and_substitute(self):
        vals = presets.builtin_variables()
        for name in ("date", "time", "datetime", "user", "home", "desktop", "computer", "clipboard"):
            self.assertIn(name, vals)
        self.assertRegex(vals["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(vals["time"], r"^\d{2}:\d{2}$")
        self.assertEqual(presets.substitute_variables("Привет, {name}! {unknown}", {"name": "Мир"}),
                         "Привет, Мир! {unknown}")
        self.assertEqual(presets.substitute_variables("без переменных", {"a": "b"}), "без переменных")

    def test_apply_variables(self):
        pr = normalize_preset({
            "name": "Отчёт", "params": "who=босс\nday={date}",
            "steps": ['type "Привет, {who}"', "click 1 2"],
            "instruction": "Отправь отчёт {who} за {day}",
        })
        out = presets.apply_variables(pr, {"who": "коллега"})
        self.assertEqual(out["steps"][0], 'type "Привет, коллега"')
        self.assertEqual(out["steps"][1], "click 1 2")
        self.assertIn("коллега", out["instruction"])
        self.assertNotIn("{day}", out["instruction"])
        self.assertRegex(out["instruction"], r"\d{4}-\d{2}-\d{2}")
        # исходный пресет не изменён
        self.assertEqual(pr["steps"][0], 'type "Привет, {who}"')
        self.assertEqual(out["_vars"]["who"], "коллега")
        # значения по умолчанию, если переопределений нет
        out2 = presets.apply_variables(pr)
        self.assertEqual(out2["steps"][0], 'type "Привет, босс"')

    def test_parse_triggers(self):
        trg = presets.parse_triggers(
            "hotkey ctrl+alt+1\n"
            "schedule 09:00 mon-fri\n"
            "schedule 18:30\n"
            "schedule 10:00 1,3,5\n"
            "hotkey ctrl+alt+1\n"
            "schedule 25:99\n"
            "что-то непонятное"
        )
        self.assertEqual(trg, [
            {"type": "hotkey", "combo": "ctrl+alt+1"},
            {"type": "schedule", "time": "09:00", "days": [1, 2, 3, 4, 5]},
            {"type": "schedule", "time": "18:30", "days": []},
            {"type": "schedule", "time": "10:00", "days": [1, 3, 5]},
        ])
        self.assertEqual(presets.triggers_to_text(trg),
                         "hotkey ctrl+alt+1\nschedule 09:00 1,2,3,4,5\nschedule 18:30\nschedule 10:00 1,3,5")
        # словари и все дни недели (пустой список = каждый день)
        trg = presets.parse_triggers([
            {"type": "hotkey", "combo": "Ctrl+Shift+S"},
            {"type": "schedule", "time": "7:05", "days": "пн-вс"},
        ])
        self.assertEqual(trg[0], {"type": "hotkey", "combo": "ctrl+shift+s"})
        self.assertEqual(trg[1], {"type": "schedule", "time": "07:05", "days": []})
        self.assertEqual(presets.parse_triggers(""), [])

    def test_normalize_preset_keeps_params_and_triggers(self):
        pr = normalize_preset({
            "name": "Планёрка",
            "steps": ["wait 1"],
            "params": "room=актовый зал",
            "triggers": "hotkey ctrl+alt+1\nschedule 09:00 mon-fri",
        })
        self.assertEqual(pr["params"], [{"name": "room", "label": "", "default": "актовый зал"}])
        self.assertEqual(pr["triggers"], [
            {"type": "hotkey", "combo": "ctrl+alt+1"},
            {"type": "schedule", "time": "09:00", "days": [1, 2, 3, 4, 5]},
        ])
        # сохранение/загрузка через presets.json
        tmp = tempfile.TemporaryDirectory(prefix="sky-pt-")
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "presets.json"
        save_preset(pr, path)
        loaded = load_presets(path)
        self.assertEqual(loaded[0]["params"], pr["params"])
        self.assertEqual(loaded[0]["triggers"], pr["triggers"])


if __name__ == "__main__":
    unittest.main()
