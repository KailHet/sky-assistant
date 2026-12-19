# -*- coding: utf-8 -*-
"""Тесты настроек: сохранение всех полей и слияние старых config.json с DEFAULTS."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky.config import DEFAULTS, Config  # noqa: E402


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-cfg-")
        self.path = Path(self.tmp.name) / "config.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_old_config_merged_with_defaults(self):
        # старый config.json без новых полей (как у пользователей прошлых версий)
        self.path.write_text(json.dumps({
            "api_key": "sk-old-key-123456",
            "model": "~deepseek/deepseek-v4-flash-latest",
            "voice_enabled": True,
            "temperature": 0.5,
        }), encoding="utf-8")
        cfg = Config(self.path)
        snap = cfg.snapshot()
        self.assertEqual(snap["model"], "~deepseek/deepseek-v4-flash-latest")
        self.assertEqual(snap["temperature"], 0.5)
        self.assertTrue(snap["voice_enabled"])
        # недостающие ключи взяты из DEFAULTS
        for key, value in DEFAULTS.items():
            if key in ("api_key", "model", "voice_enabled", "temperature"):
                continue
            self.assertEqual(snap[key], value, f"поле {key} должно быть из DEFAULTS")
        self.assertIn("voice_engine", snap)
        self.assertIn("voice_model", snap)

    def test_voice_engine_and_model_saved_and_reloaded(self):
        cfg = Config(self.path)
        pub = cfg.update({"voice_engine": "faster-whisper", "voice_model": "small"})
        self.assertEqual(pub["voice_engine"], "faster-whisper")
        self.assertEqual(pub["voice_model"], "small")
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["voice_engine"], "faster-whisper")
        self.assertEqual(raw["voice_model"], "small")
        cfg2 = Config(self.path)
        self.assertEqual(cfg2.get("voice_engine"), "faster-whisper")
        self.assertEqual(cfg2.get("voice_model"), "small")

    def test_voice_engine_validation(self):
        cfg = Config(self.path)
        self.assertEqual(cfg.update({"voice_engine": "WHISPER.CPP"})["voice_engine"], "whisper.cpp")
        self.assertEqual(cfg.update({"voice_engine": "нечто"})["voice_engine"], "tinyasr")
        self.assertEqual(cfg.update({"voice_engine": "faster_whisper"})["voice_engine"], "tinyasr")
        self.assertEqual(cfg.update({"voice_model": "  tiny  "})["voice_model"], "tiny")

    def test_api_key_hidden_in_public(self):
        cfg = Config(self.path)
        cfg.update({"api_key": "sk-secret-1234567890"})
        pub = cfg.public()
        self.assertNotIn("api_key", pub)
        self.assertTrue(pub["has_key"])
        self.assertEqual(pub["key_hint"], "…7890")
        # маска не затирает сохранённый ключ
        cfg.update({"api_key": "…7890"})
        self.assertEqual(cfg.get("api_key"), "sk-secret-1234567890")


if __name__ == "__main__":
    unittest.main()
