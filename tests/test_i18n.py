# -*- coding: utf-8 -*-
"""Тесты локализации: словари localization/, выбор языка, настройка ui_language."""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sky import i18n  # noqa: E402
from sky.commands import ACTION_CATALOG  # noqa: E402
from sky.config import Config  # noqa: E402
from sky import voice  # noqa: E402

LOCALIZATION = ROOT / "localization"


def flatten(data, prefix=""):
    """Вложенный словарь → {ключ.через.точку: значение-строка}."""
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                out.update(flatten(v, key))
            else:
                out[key] = v
    return out


def placeholders(text):
    return set(re.findall(r"\{(\w+)\}", str(text)))


class LocalizationFilesTests(unittest.TestCase):
    def setUp(self):
        self.en = json.loads((LOCALIZATION / "en.json").read_text(encoding="utf-8"))
        self.ru = json.loads((LOCALIZATION / "ru.json").read_text(encoding="utf-8"))

    def test_both_dictionaries_valid_and_same_keys(self):
        en = flatten(self.en)
        ru = flatten(self.ru)
        self.assertGreater(len(en), 200)
        self.assertEqual(set(en), set(ru), "в en.json и ru.json должен быть одинаковый набор ключей")
        for key, val in list(en.items()) + list(ru.items()):
            self.assertIsInstance(val, str, f"значение {key} должно быть строкой")
            self.assertTrue(val.strip(), f"пустое значение {key}")

    def test_placeholders_match(self):
        en = flatten(self.en)
        ru = flatten(self.ru)
        for key in en:
            self.assertEqual(placeholders(en[key]), placeholders(ru[key]),
                             f"не совпали плейсхолдеры в ключе {key}")

    def test_meta(self):
        self.assertEqual(self.en.get("meta", {}).get("code"), "en")
        self.assertEqual(self.ru.get("meta", {}).get("code"), "ru")
        self.assertTrue(self.ru["meta"].get("native_name"))
        self.assertTrue(self.en["meta"].get("name"))

    def test_html_keys_exist(self):
        html = (ROOT / "sky" / "static" / "index.html").read_text(encoding="utf-8")
        keys = set(re.findall(r'data-i18n(?:-title|-placeholder|-alt|-html)?="([^"]+)"', html))
        self.assertGreater(len(keys), 100)
        en = flatten(self.en)
        for key in sorted(keys):
            self.assertIn(key, en, f"ключ {key} из index.html отсутствует в en.json")

    def test_action_catalog_translated(self):
        en = flatten(self.en)
        ru = flatten(self.ru)
        for item in ACTION_CATALOG:
            cmd = item["cmd"]
            for suffix in ("title", "hint"):
                key = f"actions.items.{cmd}.{suffix}"
                self.assertIn(key, en, f"нет перевода {key}")
                self.assertIn(key, ru, f"нет перевода {key}")

    def test_voice_engines_translated(self):
        en = flatten(self.en)
        ru = flatten(self.ru)
        for engine in voice.ENGINES:
            key = f"voice_engines.{engine}"
            self.assertIn(key, en, f"нет перевода {key}")
            self.assertIn(key, ru, f"нет перевода {key}")


class I18nModuleTests(unittest.TestCase):
    def test_available_languages(self):
        langs = i18n.available_languages()
        codes = [x["code"] for x in langs]
        self.assertEqual(codes[0], "en", "английский должен быть первым")
        self.assertIn("ru", codes)
        for lang in langs:
            self.assertTrue(lang.get("name"))
            self.assertTrue(lang.get("native_name"))

    def test_load_ru_and_fallback(self):
        ru = i18n.load("ru")
        en = i18n.load("en")
        self.assertEqual(ru["meta"]["code"], "ru")
        self.assertNotEqual(ru["ui"]["title"], en["ui"]["title"])
        # неизвестный язык и попытка выйти из папки → английский
        self.assertEqual(i18n.load("xx"), en)
        self.assertEqual(i18n.load("../etc/passwd"), en)
        self.assertEqual(i18n.load(""), en)

    def test_load_ignores_bad_case(self):
        self.assertEqual(i18n.load("RU")["meta"]["code"], "ru")
        self.assertEqual(i18n.load("ru_RU")["meta"]["code"], "ru")

    def test_resolve_language_auto(self):
        self.assertEqual(i18n.resolve_language("auto", "ru-RU,ru;q=0.9,en-US;q=0.8"), "ru")
        self.assertEqual(i18n.resolve_language("auto", "ru;q=0.9"), "ru")
        self.assertEqual(i18n.resolve_language("auto", "en-US,en;q=0.9"), "en")
        self.assertEqual(i18n.resolve_language("auto", "de-DE,de;q=0.9,en;q=0.5"), "en")
        self.assertEqual(i18n.resolve_language("auto", ""), "en")
        self.assertEqual(i18n.resolve_language(None, None), "en")

    def test_resolve_language_requested(self):
        self.assertEqual(i18n.resolve_language("ru", "en-US,en;q=0.9"), "ru")
        self.assertEqual(i18n.resolve_language("en", "ru-RU,ru;q=0.9"), "en")
        self.assertEqual(i18n.resolve_language("ru-RU", None), "ru")
        self.assertEqual(i18n.resolve_language("RU", None), "ru")
        self.assertEqual(i18n.resolve_language("de", "ru-RU"), "en")
        self.assertEqual(i18n.resolve_language("auto", "ru-RU"), "ru")

    def test_custom_language_folder(self):
        with tempfile.TemporaryDirectory(prefix="sky-loc-") as tmp:
            d = Path(tmp)
            (d / "en.json").write_text(json.dumps({"meta": {"code": "en", "name": "English"},
                                                   "ui": {"title": "Sky"}}), encoding="utf-8")
            (d / "de.json").write_text(json.dumps({"meta": {"code": "de", "name": "German", "native_name": "Deutsch"},
                                                   "ui": {"title": "Sky DE"}}), encoding="utf-8")
            (d / "bad name.json").write_text("{}", encoding="utf-8")
            (d / "broken.json").write_text("{не json", encoding="utf-8")
            codes = [x["code"] for x in i18n.available_languages(d)]
            self.assertEqual(codes, ["en", "de"])
            self.assertEqual(i18n.load("de", d)["ui"]["title"], "Sky DE")
            self.assertEqual(i18n.resolve_language("auto", "de-AT,de;q=0.9", d), "de")
            self.assertEqual(i18n.resolve_language("fr", None, d), "en")


class UiLanguageConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-i18n-cfg-")
        self.path = Path(self.tmp.name) / "config.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_is_auto(self):
        cfg = Config(self.path)
        self.assertEqual(cfg.get("ui_language"), "auto")

    def test_valid_and_invalid_values(self):
        cfg = Config(self.path)
        self.assertEqual(cfg.update({"ui_language": "ru"})["ui_language"], "ru")
        self.assertEqual(cfg.update({"ui_language": "EN"})["ui_language"], "en")
        self.assertEqual(cfg.update({"ui_language": "ru_RU"})["ui_language"], "ru-ru")
        self.assertEqual(cfg.update({"ui_language": " zh "})["ui_language"], "zh")
        self.assertEqual(cfg.update({"ui_language": "auto"})["ui_language"], "auto")
        # мусор и попытки инъекции → auto
        for bad in ("../evil", "ru; drop", "язык", "", None, "english", "<script>"):
            self.assertEqual(cfg.update({"ui_language": bad})["ui_language"], "auto", f"bad={bad!r}")

    def test_persisted(self):
        cfg = Config(self.path)
        cfg.update({"ui_language": "ru"})
        cfg2 = Config(self.path)
        self.assertEqual(cfg2.get("ui_language"), "ru")


if __name__ == "__main__":
    unittest.main()
