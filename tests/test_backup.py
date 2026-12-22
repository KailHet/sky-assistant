# -*- coding: utf-8 -*-
"""Тесты экспорта/импорта настроек и пресетов (sky/backup.py)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky import VERSION, backup, presets, secret  # noqa: E402
from sky.config import Config  # noqa: E402


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-backup-")
        self._old_home = os.environ.get("SKY_HOME")
        os.environ["SKY_HOME"] = self.tmp.name
        self.cfg = Config(Path(self.tmp.name) / "config.json")
        self.cfg.update({
            "api_key": "sk-export-key-123456",
            "model": "~openai/gpt-latest",
            "temperature": 0.3,
            "tts_enabled": True,
            "ui_language": "ru",
        })
        self.p1 = presets.normalize_preset({
            "id": "p-one", "name": "Первый", "steps": ["wait 10"],
            "params": "who=босс", "triggers": "hotkey ctrl+alt+1",
            "created": 1700000000,
        })
        self.p2 = presets.normalize_preset({
            "id": "p-two", "name": "Второй", "instruction": "Открой почту",
            "triggers": "schedule 09:00 mon-fri",
        })
        presets.save_presets([self.p1, self.p2])

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("SKY_HOME", None)
        else:
            os.environ["SKY_HOME"] = self._old_home
        self.tmp.cleanup()

    def test_build_export_without_key(self):
        data = backup.build_export(self.cfg)
        self.assertEqual(data["format"], "sky-export")
        self.assertEqual(data["version"], backup.EXPORT_VERSION)
        self.assertEqual(data["app"], "sky")
        self.assertEqual(data["app_version"], VERSION)
        self.assertTrue(data["exported_at"])
        self.assertNotIn("api_key", data["config"])
        self.assertNotIn("api_key_enc", data["config"])
        self.assertNotIn("sk-export-key-123456", json.dumps(data, ensure_ascii=False))
        self.assertEqual(data["config"]["model"], "~openai/gpt-latest")
        self.assertAlmostEqual(data["config"]["temperature"], 0.3)
        self.assertEqual([p["id"] for p in data["presets"]], ["p-one", "p-two"])
        self.assertEqual(data["presets"][0]["params"][0]["name"], "who")
        self.assertEqual(data["presets"][0]["triggers"][0]["type"], "hotkey")
        # это копия — изменение экспорта не меняет пресеты на диске
        data["presets"][0]["name"] = "Изменён"
        self.assertEqual(presets.load_presets()[0]["name"], "Первый")

    def test_build_export_with_encrypted_key(self):
        data = backup.build_export(self.cfg, include_key=True)
        self.assertNotIn("api_key", data["config"])
        enc = data["config"].get("api_key_enc", "")
        if sys.platform == "win32":
            self.assertTrue(secret.is_encrypted(enc), enc)
            self.assertTrue(enc.startswith("dpapi:"))
            self.assertNotIn("sk-export-key-123456", json.dumps(data, ensure_ascii=False))
            self.assertEqual(secret.unprotect(enc), "sk-export-key-123456")
        else:
            self.assertEqual(enc, "sk-export-key-123456")

    def test_build_export_explicit_presets(self):
        data = backup.build_export(self.cfg, presets=[])
        self.assertEqual(data["presets"], [])

    def test_tts_api_key_export_and_import(self):
        self.cfg.update({"tts_api_key": "sk-tts-key-abcdef123456"})
        data = backup.build_export(self.cfg)
        self.assertNotIn("tts_api_key", data["config"])
        self.assertNotIn("tts_api_key_enc", data["config"])
        self.assertNotIn("sk-tts-key-abcdef123456", json.dumps(data, ensure_ascii=False))
        data = backup.build_export(self.cfg, include_key=True)
        self.assertNotIn("tts_api_key", data["config"])
        enc = data["config"].get("tts_api_key_enc", "")
        if sys.platform == "win32":
            self.assertTrue(secret.is_encrypted(enc), enc)
            self.assertEqual(secret.unprotect(enc), "sk-tts-key-abcdef123456")
            self.assertNotIn("sk-tts-key-abcdef123456", json.dumps(data, ensure_ascii=False))
        else:
            self.assertEqual(enc, "sk-tts-key-abcdef123456")
        # импорт переносит ключ TTS
        other = Config(Path(self.tmp.name) / "config2.json")
        backup.apply_import(other, data, mode="replace")
        self.assertEqual(other.get("tts_api_key"), "sk-tts-key-abcdef123456")
        self.assertTrue(other.public()["has_tts_key"])

    def test_import_merge_updates_config_and_presets(self):
        data = backup.build_export(self.cfg)
        # меняем текущее состояние
        self.cfg.update({"temperature": 0.9, "model": "~other/model"})
        p_changed = dict(self.p1)
        p_changed["name"] = "Первый (импорт)"
        p_changed["created"] = 1800000000  # при merge должно сохраниться старое created
        p_new = {"id": "p-new", "name": "Новый", "steps": ["click 1 2"]}
        data["config"]["temperature"] = 0.1
        data["config"]["model"] = "~openai/restored"
        data["config"]["unknown_field"] = "ignored"
        data["presets"] = [p_changed, p_new, {"name": "без шагов"}, "мусор"]

        res = backup.apply_import(self.cfg, data, mode="merge")
        self.assertEqual(res["mode"], "merge")
        self.assertEqual(res["imported"], 2)
        self.assertEqual(res["config"]["temperature"], 0.1)
        self.assertEqual(self.cfg.get("model"), "~openai/restored")
        self.assertNotIn("unknown_field", self.cfg.snapshot())
        by_id = {p["id"]: p for p in presets.load_presets()}
        self.assertEqual(set(by_id), {"p-one", "p-two", "p-new"})
        self.assertEqual(by_id["p-one"]["name"], "Первый (импорт)")
        self.assertEqual(by_id["p-one"]["created"], 1700000000)
        self.assertEqual(by_id["p-new"]["name"], "Новый")
        # ключ не в экспорте — текущий ключ остался
        self.assertEqual(self.cfg.get("api_key"), "sk-export-key-123456")

    def test_import_replace_presets(self):
        data = backup.build_export(self.cfg, presets=[
            {"id": "p-only", "name": "Единственный", "steps": ["wait 5"]},
        ])
        res = backup.apply_import(self.cfg, data, mode="replace")
        self.assertEqual(res["mode"], "replace")
        self.assertEqual(res["imported"], 1)
        self.assertEqual([p["id"] for p in presets.load_presets()], ["p-only"])

    def test_import_duplicates_inside_file_are_skipped(self):
        data = {
            "format": "sky-export", "version": 1,
            "presets": [
                {"id": "p-one", "name": "А", "steps": ["wait 1"]},
                {"id": "p-one", "name": "Б", "steps": ["wait 2"]},
            ],
        }
        res = backup.apply_import(self.cfg, data, mode="replace")
        self.assertEqual(res["imported"], 1)
        self.assertEqual(presets.load_presets()[0]["name"], "А")

    def test_import_encrypted_key(self):
        enc_data = backup.build_export(self.cfg, include_key=True)
        self.cfg._data["api_key"] = ""
        self.cfg.save()
        res = backup.apply_import(self.cfg, enc_data)
        if sys.platform == "win32":
            self.assertEqual(self.cfg.get("api_key"), "sk-export-key-123456")
            self.assertEqual(Config(Path(self.tmp.name) / "config.json").get("api_key"), "sk-export-key-123456")
        self.assertIn("presets", res)

    def test_import_plain_api_key_from_manual_file(self):
        data = {"config": {"api_key": "sk-plain-legacy-999"}, "presets": []}
        backup.apply_import(self.cfg, data)
        self.assertEqual(self.cfg.get("api_key"), "sk-plain-legacy-999")

    def test_import_nested_data_wrapper(self):
        data = {"data": {"config": {"temperature": 0.4}, "presets": []}}
        res = backup.apply_import(self.cfg, data)
        self.assertEqual(res["imported"], 0)
        self.assertAlmostEqual(self.cfg.get("temperature"), 0.4)

    def test_import_invalid_inputs(self):
        with self.assertRaises(ValueError):
            backup.apply_import(self.cfg, None)
        with self.assertRaises(ValueError):
            backup.apply_import(self.cfg, "строка")
        with self.assertRaises(ValueError):
            backup.apply_import(self.cfg, {})
        with self.assertRaises(ValueError):
            backup.apply_import(self.cfg, {"format": "other-app", "config": {"temperature": 0.5}})
        self.assertEqual(presets.load_presets()[0]["name"], "Первый")

    def test_bad_encrypted_key_does_not_break_import(self):
        data = {"config": {"api_key_enc": "dpapi:AAAA"}, "presets": []}
        backup.apply_import(self.cfg, data)
        # ключ не расшифрован — остаётся прежний
        self.assertEqual(self.cfg.get("api_key"), "sk-export-key-123456")

    def test_config_imported_values_are_sanitized(self):
        data = {"config": {"temperature": 99, "ui_language": "xx", "max_turns": 0}, "presets": []}
        res = backup.apply_import(self.cfg, data)
        self.assertLessEqual(res["config"]["temperature"], 2.0)
        self.assertGreaterEqual(res["config"]["max_turns"], 1)


if __name__ == "__main__":
    unittest.main()
