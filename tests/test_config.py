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

    def test_api_key_encrypted_on_disk(self):
        cfg = Config(self.path)
        cfg.update({"api_key": "sk-secret-dpapi-987654321"})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("sk-secret-dpapi-987654321", raw)
        stored = json.loads(raw)["api_key"]
        self.assertTrue(stored.startswith("dpapi:"))
        # ключ из памяти остаётся открытым для запросов к API
        self.assertEqual(cfg.get("api_key"), "sk-secret-dpapi-987654321")
        # повторная загрузка расшифровывает ключ (DPAPI привязан к пользователю Windows)
        cfg2 = Config(self.path)
        if sys.platform == "win32":
            self.assertEqual(cfg2.get("api_key"), "sk-secret-dpapi-987654321")
        self.assertTrue(cfg2.public()["has_key"])

    def test_plain_api_key_from_old_config_still_works(self):
        self.path.write_text(json.dumps({"api_key": "sk-plain-old-123456789"}), encoding="utf-8")
        cfg = Config(self.path)
        if sys.platform == "win32":
            self.assertEqual(cfg.get("api_key"), "sk-plain-old-123456789")
        cfg.update({"temperature": 0.3})
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if sys.platform == "win32":
            self.assertTrue(raw["api_key"].startswith("dpapi:"))
            # старый открытый ключ зашифрован при следующем сохранении

    def test_fallback_models_parsing(self):
        cfg = Config(self.path)
        pub = cfg.update({"fallback_models": "~a/one, ~b/two\n~c/three\n~a/one\n,,"})
        self.assertEqual(pub["fallback_models"], ["~a/one", "~b/two", "~c/three"])
        pub = cfg.update({"fallback_models": ["~x/1", " ~y/2 ", "", "~x/1"]})
        self.assertEqual(pub["fallback_models"], ["~x/1", "~y/2"])
        many = [f"~m/{i}" for i in range(20)]
        pub = cfg.update({"fallback_models": many})
        self.assertEqual(len(pub["fallback_models"]), 8)

    def test_planner_tts_update_settings(self):
        cfg = Config(self.path)
        pub = cfg.update({
            "planner_enabled": True,
            "planner_model": "  ~openai/gpt-mini  ",
            "tts_enabled": 1,
            "tts_voice": "  Microsoft Irina Desktop ",
            "update_url": "https://example.com/sky-update.json",
            "auto_check_updates": False,
        })
        self.assertTrue(pub["planner_enabled"])
        self.assertEqual(pub["planner_model"], "~openai/gpt-mini")
        self.assertTrue(pub["tts_enabled"])
        self.assertEqual(pub["tts_voice"], "Microsoft Irina Desktop")
        self.assertEqual(pub["update_url"], "https://example.com/sky-update.json")
        self.assertFalse(pub["auto_check_updates"])
        # недопустимый адрес обновлений отклоняется
        with self.assertRaises(ValueError):
            cfg.update({"update_url": "ftp://bad/file.json"})
        with self.assertRaises(ValueError):
            cfg.update({"update_url": "javascript:alert(1)"})
        self.assertEqual(cfg.update({"update_url": ""})["update_url"], "")
        cfg.update({"update_url": "https://example.com/sky-update.json"})
        # перезагрузка сохраняет значения
        cfg2 = Config(self.path)
        self.assertTrue(cfg2.get("planner_enabled"))
        self.assertEqual(cfg2.get("planner_model"), "~openai/gpt-mini")
        self.assertTrue(cfg2.get("tts_enabled"))
        self.assertEqual(cfg2.get("update_url"), "https://example.com/sky-update.json")

    def test_tts_api_settings(self):
        cfg = Config(self.path)
        pub = cfg.update({
            "tts_engine": "api",
            "tts_base_url": "  https://tts.example/v1/  ",
            "tts_api_key": "sk-tts-secret-1234567890",
            "tts_model": "  gpt-4o-mini-tts ",
            "tts_api_voice": "  nova ",
        })
        self.assertEqual(pub["tts_engine"], "api")
        self.assertEqual(pub["tts_base_url"], "https://tts.example/v1")
        self.assertEqual(pub["tts_model"], "gpt-4o-mini-tts")
        self.assertEqual(pub["tts_api_voice"], "nova")
        self.assertNotIn("tts_api_key", pub)
        self.assertTrue(pub["has_tts_key"])
        self.assertEqual(pub["tts_key_hint"], "…7890")
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("sk-tts-secret-1234567890", raw)
        self.assertTrue(json.loads(raw)["tts_api_key"].startswith("dpapi:"))
        self.assertEqual(cfg.get("tts_api_key"), "sk-tts-secret-1234567890")
        # маска не затирает сохранённый ключ TTS
        cfg.update({"tts_api_key": "…7890"})
        self.assertEqual(cfg.get("tts_api_key"), "sk-tts-secret-1234567890")
        # неизвестный движок -> sapi, недопустимый адрес -> ошибка
        self.assertEqual(cfg.update({"tts_engine": "weird"})["tts_engine"], "sapi")
        with self.assertRaises(ValueError):
            cfg.update({"tts_base_url": "ftp://bad"})
        self.assertEqual(cfg.update({"tts_base_url": ""})["tts_base_url"], "")
        # громкость TTS ограничивается 0..100
        self.assertEqual(cfg.update({"tts_volume": 40})["tts_volume"], 40)
        self.assertEqual(cfg.update({"tts_volume": 250})["tts_volume"], 100)
        self.assertEqual(cfg.update({"tts_volume": -10})["tts_volume"], 0)
        cfg2 = Config(self.path)
        if sys.platform == "win32":
            self.assertEqual(cfg2.get("tts_api_key"), "sk-tts-secret-1234567890")
        self.assertTrue(cfg2.public()["has_tts_key"])


if __name__ == "__main__":
    unittest.main()
