# -*- coding: utf-8 -*-
"""Тесты триггеров пресетов (горячие клавиши и расписание)."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky import triggers as triggers_mod  # noqa: E402
from sky.triggers import PresetTriggers  # noqa: E402


class FakeCfg:
    def __init__(self, **kw):
        self.data = {"ui_language": "ru"}
        self.data.update(kw)

    def get(self, key, default=None):
        return self.data.get(key, default)


class FakeBus:
    def __init__(self):
        self.events = []

    def emit(self, ev):
        self.events.append(ev)

    def logs(self):
        return [e["entry"] for e in self.events if e.get("type") == "log"]


class FakeAgent:
    def __init__(self):
        self.active = False
        self.started = []
        self.error = None

    def is_active(self):
        return self.active

    def start_preset(self, preset, dry_run=False):
        if self.error:
            raise self.error
        self.started.append((preset.get("id"), bool(dry_run)))
        return {"run_id": "r1"}


class FakeHotkeys:
    def __init__(self):
        self.specs = []
        self.status_map = {}
        self.error = None

    def set_dynamic(self, specs):
        if self.error:
            raise self.error
        self.specs = list(specs)

    def dynamic_status(self):
        return dict(self.status_map)


def make_preset(pid="p1", name="Пресет", triggers=None):
    return {"id": pid, "name": name, "steps": ["wait 10"], "triggers": triggers or []}


class PresetTriggersTests(unittest.TestCase):
    def setUp(self):
        self.cfg = FakeCfg()
        self.bus = FakeBus()
        self.agent = FakeAgent()
        self.hk = FakeHotkeys()

    def test_refresh_registers_hotkeys_and_schedules(self):
        presets = [
            make_preset("p1", "Первый", [
                {"type": "hotkey", "combo": "Ctrl+Alt+1"},
                {"type": "schedule", "time": "09:00", "days": []},
            ]),
            make_preset("p2", "Второй", [
                {"type": "hotkey", "combo": "ctrl+alt+1"},      # дубль — игнорируется
                {"type": "hotkey", "combo": "ctrl+shift+s"},
                {"type": "schedule", "time": "18:30", "days": [1, 2, 3, 4, 5]},
            ]),
        ]
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
        combos = [spec[0] for spec in self.hk.specs]
        self.assertEqual(combos, ["Ctrl+Alt+1", "ctrl+shift+s"])
        st = tr.status()
        self.assertTrue(st["available"])
        self.assertEqual(len(st["hotkeys"]), 2)
        self.assertEqual(st["hotkeys"][0]["preset_id"], "p1")
        self.assertEqual(st["hotkeys"][1]["preset_id"], "p2")
        self.assertEqual(len(st["schedules"]), 2)
        self.assertEqual(st["schedules"][0]["time"], "09:00")
        self.assertEqual(st["schedules"][0]["days"], [])
        self.assertEqual(st["schedules"][1]["days"], [1, 2, 3, 4, 5])
        # вызов колбэка горячей клавиши запускает пресет
        callback = self.hk.specs[0][1]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            callback()
        self.assertEqual(self.agent.started, [("p1", False)])
        self.assertTrue(any("Первый" in e["msg"] for e in self.bus.logs()))

    def test_status_without_hotkeys(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, None)
        presets = [make_preset("p1", "Первый", [{"type": "hotkey", "combo": "ctrl+alt+1"}])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
        st = tr.status()
        self.assertFalse(st["available"])
        self.assertEqual(st["hotkeys"][0]["ok"], False)
        self.assertEqual(st["hotkeys"][0]["registered"], False)

    def test_status_marks_registered_hotkeys(self):
        self.hk.status_map = {"Ctrl+Alt+1": True, "Ctrl+Shift+S": False}
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        presets = [make_preset("p1", "Первый", [
            {"type": "hotkey", "combo": "Ctrl+Alt+1"},
            {"type": "hotkey", "combo": "Ctrl+Shift+S"},
        ])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
        hk = {h["combo"]: h for h in tr.status()["hotkeys"]}
        self.assertTrue(hk["Ctrl+Alt+1"]["ok"])
        self.assertFalse(hk["Ctrl+Shift+S"]["ok"])

    def test_refresh_hotkey_error_is_logged(self):
        self.hk.error = RuntimeError("global hotkey failed")
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        presets = [make_preset("p1", "Первый", [{"type": "hotkey", "combo": "ctrl+alt+1"}])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
        self.assertIn("global hotkey failed", tr.status()["error"])
        logs = self.bus.logs()
        self.assertTrue(any("global hotkey failed" in e["msg"] for e in logs))

    def test_refresh_survives_bad_presets_file(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        with mock.patch.object(triggers_mod, "load_presets", side_effect=OSError("disk")):
            tr.refresh()
        self.assertEqual(tr.status()["hotkeys"], [])
        self.assertEqual(self.hk.specs, [])

    def test_attach_hotkeys(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, None)
        presets = [make_preset("p1", "Первый", [{"type": "hotkey", "combo": "ctrl+alt+1"}])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.attach_hotkeys(self.hk)
        self.assertEqual(len(self.hk.specs), 1)
        self.assertTrue(tr.status()["available"])

    def test_tick_fires_schedule_once_per_minute(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        presets = [make_preset("p1", "Утренний", [
            {"type": "schedule", "time": "09:00", "days": []},
        ])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
            now = datetime(2026, 12, 20, 9, 0, 10)
            self.assertEqual(tr._tick(now), ["p1"])
            # та же минута — повторно не запускаем
            self.assertEqual(tr._tick(datetime(2026, 12, 20, 9, 0, 55)), [])
            # другая минута — не время
            self.assertEqual(tr._tick(datetime(2026, 12, 20, 9, 1, 0)), [])
            # следующий день в то же время — снова срабатывает
            self.assertEqual(tr._tick(datetime(2026, 12, 21, 9, 0, 0)), ["p1"])
        self.assertEqual(self.agent.started, [("p1", False), ("p1", False)])
        logs = [e["msg"] for e in self.bus.logs()]
        self.assertTrue(any("schedule 09:00" in m for m in logs), logs)

    def test_tick_respects_days_of_week(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        presets = [make_preset("p1", "Будни", [
            {"type": "schedule", "time": "10:00", "days": [1, 2, 3, 4, 5]},
        ])]
        with mock.patch.object(triggers_mod, "load_presets", return_value=presets):
            tr.refresh()
            # 2026-12-20 — воскресенье (7), не срабатывает
            self.assertEqual(tr._tick(datetime(2026, 12, 20, 10, 0)), [])
            # 2026-12-21 — понедельник (1)
            self.assertEqual(tr._tick(datetime(2026, 12, 21, 10, 0)), ["p1"])
        self.assertEqual(self.agent.started, [("p1", False)])

    def test_fire_skips_when_agent_busy(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        self.agent.active = True
        self.assertFalse(tr._fire(make_preset("p1", "Первый"), "hotkey"))
        self.assertEqual(self.agent.started, [])
        logs = self.bus.logs()
        self.assertTrue(any("занят" in e["msg"] for e in logs), logs)
        self.assertEqual([e["level"] for e in logs], ["warn"])

    def test_fire_reports_start_error(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        self.agent.error = RuntimeError("нет ключа")
        with mock.patch.object(triggers_mod, "load_presets", return_value=[]):
            self.assertFalse(tr._fire(make_preset("p1", "Первый"), "schedule 09:00"))
        logs = self.bus.logs()
        self.assertEqual(logs[-1]["level"], "error")
        self.assertIn("нет ключа", logs[-1]["msg"])
        self.assertEqual(logs[-1]["cat"], "trigger")

    def test_fire_ignores_non_dict(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        self.assertFalse(tr._fire(None, "hotkey"))
        self.assertFalse(tr._fire("p1", "hotkey"))
        self.assertEqual(self.agent.started, [])

    def test_start_and_stop_thread(self):
        tr = PresetTriggers(self.cfg, self.agent, self.bus, self.hk)
        tr.start()
        self.assertTrue(tr._thread.is_alive())
        tr.start()  # идемпотентно
        tr.stop()
        self.assertFalse(tr._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
