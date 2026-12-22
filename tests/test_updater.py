# -*- coding: utf-8 -*-
"""Тесты проверки и установки обновлений (sky/updater.py)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky import VERSION, i18n, updater  # noqa: E402


class FakeCfg:
    def __init__(self, **kw):
        self.data = {"ui_language": "ru"}
        self.data.update(kw)

    def get(self, key, default=None):
        return self.data.get(key, default)


def write_manifest(path: Path, obj) -> str:
    if isinstance(obj, str):
        path.write_text(obj, encoding="utf-8")
    else:
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return path.as_uri()


def make_zip(path: Path, files: dict[str, str]) -> str:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path.as_uri()


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updater.parse_version("1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("V2.0"), (2,))
        self.assertEqual(updater.parse_version("1.2.0"), (1, 2))
        self.assertEqual(updater.parse_version("1.0.0.1"), (1, 0, 0, 1))
        self.assertEqual(updater.parse_version("release-3.4.5"), (3, 4, 5))
        self.assertEqual(updater.parse_version(""), (0,))
        self.assertEqual(updater.parse_version(None), (0,))
        self.assertEqual(updater.parse_version("abc"), (0,))

    def test_is_newer(self):
        self.assertTrue(updater._is_newer("1.0.2", "1.0.1"))
        self.assertTrue(updater._is_newer("v1.1", "1.0.9"))
        self.assertTrue(updater._is_newer("2.0", "1.9.9"))
        self.assertFalse(updater._is_newer("1.0.1", "1.0.1"))
        self.assertFalse(updater._is_newer("1.0.0", "1.0"))
        self.assertFalse(updater._is_newer("0.9", "1.0"))
        self.assertFalse(updater._is_newer("", "1.0"))


class CheckUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-upd-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_url(self):
        with mock.patch.object(updater, "DEFAULT_UPDATE_URL", ""):
            info = updater.check_for_update(FakeCfg())
        self.assertFalse(info["ok"])
        self.assertFalse(info["has_update"])
        self.assertEqual(info["current"], VERSION)
        self.assertTrue(info["error"])

    def test_default_update_url_points_to_github_release(self):
        self.assertEqual(
            updater.DEFAULT_UPDATE_URL,
            "https://api.github.com/repos/KailHet/sky-assistant/releases/latest",
        )
        seen = {}

        def fake_fetch(url, timeout=updater.TIMEOUT):
            seen["url"] = url
            return json.dumps({"tag_name": "v" + VERSION, "body": "", "assets": []}).encode("utf-8")

        with mock.patch.object(updater, "_fetch", side_effect=fake_fetch):
            info = updater.check_for_update(FakeCfg())
        self.assertTrue(info["ok"], info)
        self.assertEqual(info["source"], updater.DEFAULT_UPDATE_URL)
        self.assertEqual(seen["url"], updater.DEFAULT_UPDATE_URL)
        self.assertFalse(info["has_update"])

    def test_bad_url(self):
        info = updater.check_for_update(FakeCfg(), "ftp://example.com/update.json")
        self.assertFalse(info["ok"])
        self.assertIn("http", info["error"].lower())

    def test_manifest_newer_version(self):
        uri = write_manifest(self.dir / "m.json", {
            "version": "9.9.9",
            "url": "https://example.com/sky-9.9.9.zip",
            "changelog": "— добавлен планировщик\n— исправлен TTS",
            "page": "https://example.com/releases",
            "name": "Sky 9.9.9",
        })
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertTrue(info["ok"], info)
        self.assertTrue(info["has_update"])
        self.assertEqual(info["latest"], "9.9.9")
        self.assertEqual(info["current"], VERSION)
        self.assertEqual(info["url"], "https://example.com/sky-9.9.9.zip")
        self.assertEqual(info["page"], "https://example.com/releases")
        self.assertEqual(info["notes"], "Sky 9.9.9")
        self.assertIn("планировщик", info["changelog"])
        self.assertEqual(info["source"], uri)

    def test_manifest_same_or_older_version(self):
        uri = write_manifest(self.dir / "m.json", {"version": VERSION, "url": "https://e/x.zip"})
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertTrue(info["ok"])
        self.assertFalse(info["has_update"])
        uri2 = write_manifest(self.dir / "m2.json", {"version": "0.0.1", "url": "https://e/x.zip"})
        info2 = updater.check_for_update(FakeCfg(), uri2)
        self.assertTrue(info2["ok"])
        self.assertFalse(info2["has_update"])

    def test_manifest_alternative_field_names(self):
        uri = write_manifest(self.dir / "m.json", {
            "latest": "v9.0.0", "download_url": "https://e/a.zip", "notes": "новое",
        })
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertTrue(info["ok"])
        self.assertTrue(info["has_update"])
        self.assertEqual(info["latest"], "9.0.0")
        self.assertEqual(info["url"], "https://e/a.zip")
        self.assertIn("новое", info["changelog"])

    def test_github_release_format(self):
        uri = write_manifest(self.dir / "gh.json", {
            "tag_name": "v9.8.7",
            "name": "Sky 9.8.7",
            "body": "Что нового: ...",
            "html_url": "https://github.com/u/r/releases/tag/v9.8.7",
            "assets": [
                {"name": "notes.txt", "browser_download_url": "https://e/notes.txt"},
                {"name": "other.zip", "browser_download_url": "https://e/other.zip"},
                {"name": "sky-9.8.7.zip", "browser_download_url": "https://e/sky-9.8.7.zip"},
            ],
            "zipball_url": "https://api.github.com/repos/u/r/zipball/v9.8.7",
        })
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertTrue(info["ok"], info)
        self.assertTrue(info["has_update"])
        self.assertEqual(info["latest"], "9.8.7")
        self.assertEqual(info["url"], "https://e/sky-9.8.7.zip")
        self.assertEqual(info["page"], "https://github.com/u/r/releases/tag/v9.8.7")
        self.assertEqual(info["notes"], "Sky 9.8.7")
        self.assertIn("Что нового", info["changelog"])

    def test_github_release_without_assets_uses_zipball(self):
        uri = write_manifest(self.dir / "gh.json", {
            "tag_name": "v9.8.7", "body": "", "assets": [],
            "zipball_url": "https://api.github.com/repos/u/r/zipball/v9.8.7",
            "html_url": "https://github.com/u/r/releases/tag/v9.8.7",
        })
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertTrue(info["ok"])
        self.assertEqual(info["url"], "https://api.github.com/repos/u/r/zipball/v9.8.7")

    def test_invalid_json(self):
        uri = write_manifest(self.dir / "bad.json", "not json {")
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertFalse(info["ok"])
        self.assertTrue(info["error"])

    def test_non_object_manifest(self):
        uri = write_manifest(self.dir / "arr.json", "[1, 2, 3]")
        info = updater.check_for_update(FakeCfg(), uri)
        self.assertFalse(info["ok"])
        self.assertTrue(info["error"])

    def test_http_error(self):
        err = urllib.error.HTTPError("https://e/m.json", 503, "Unavailable", {}, io.BytesIO(b""))
        with mock.patch.object(updater, "_fetch", side_effect=err):
            info = updater.check_for_update(FakeCfg(), "https://example.com/m.json")
        self.assertFalse(info["ok"])
        self.assertIn("503", info["error"])

    def test_uses_config_update_url_and_arg_overrides(self):
        cfg_uri = write_manifest(self.dir / "cfg.json", {"version": "9.9.0", "url": "https://e/a.zip"})
        arg_uri = write_manifest(self.dir / "arg.json", {"version": "9.9.1", "url": "https://e/b.zip"})
        cfg = FakeCfg(update_url=cfg_uri)
        info = updater.check_for_update(cfg)
        self.assertTrue(info["ok"])
        self.assertEqual(info["latest"], "9.9.0")
        info2 = updater.check_for_update(cfg, arg_uri)
        self.assertTrue(info2["ok"])
        self.assertEqual(info2["latest"], "9.9.1")
        self.assertEqual(info2["source"], arg_uri)


class ApplyUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-apply-")
        self.dir = Path(self.tmp.name)
        self.root = self.dir / "app"
        (self.root / "sky").mkdir(parents=True)
        (self.root / "sky.py").write_text("old sky.py", encoding="utf-8")
        (self.root / "sky" / "server.py").write_text("old server", encoding="utf-8")
        (self.root / "config.json").write_text('{"user": true}', encoding="utf-8")
        self.cfg = FakeCfg()

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_update_copies_files_and_skips_junk(self):
        uri = make_zip(self.dir / "sky-9.9.9.zip", {
            "sky.py": "new sky.py",
            "sky/server.py": "new server",
            "sky/newmod.py": "new module",
            "localization/ru.json": "{}",
            "__pycache__/x.pyc": "junk",
            ".git/config": "junk",
            "config.json": '{"overwrite": true}',
        })
        res = updater.apply_update(self.cfg, url=uri, root=self.root)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["updated"])
        self.assertTrue(res["restart"])
        self.assertEqual(res["files"], 4)
        self.assertEqual((self.root / "sky.py").read_text(encoding="utf-8"), "new sky.py")
        self.assertEqual((self.root / "sky" / "server.py").read_text(encoding="utf-8"), "new server")
        self.assertEqual((self.root / "sky" / "newmod.py").read_text(encoding="utf-8"), "new module")
        self.assertEqual((self.root / "localization" / "ru.json").read_text(encoding="utf-8"), "{}")
        self.assertFalse((self.root / "__pycache__").exists())
        self.assertFalse((self.root / ".git").exists())
        # пользовательский config.json не перезаписан
        self.assertEqual((self.root / "config.json").read_text(encoding="utf-8"), '{"user": true}')

    def test_apply_update_nested_root_folder(self):
        uri = make_zip(self.dir / "nested.zip", {
            "sky-1.2.0/sky.py": "new nested",
            "sky-1.2.0/sky/extra.py": "extra",
        })
        res = updater.apply_update(self.cfg, url=uri, root=self.root)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.root / "sky.py").read_text(encoding="utf-8"), "new nested")
        self.assertEqual((self.root / "sky" / "extra.py").read_text(encoding="utf-8"), "extra")

    def test_apply_update_path_traversal_rejected(self):
        bad = self.dir / "evil.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("sky.py", "x")
            zf.writestr("../evil.txt", "pwned")
        res = updater.apply_update(self.cfg, url=bad.as_uri(), root=self.root)
        self.assertFalse(res["ok"])
        self.assertFalse((self.dir / "evil.txt").exists())
        self.assertEqual((self.root / "sky.py").read_text(encoding="utf-8"), "old sky.py")

    def test_apply_update_bad_zip(self):
        bad = self.dir / "notzip.zip"
        bad.write_text("this is not a zip", encoding="utf-8")
        res = updater.apply_update(self.cfg, url=bad.as_uri(), root=self.root)
        self.assertFalse(res["ok"])
        self.assertTrue(res["error"])

    def test_apply_update_zip_without_project_files(self):
        uri = make_zip(self.dir / "empty.zip", {"readme.txt": "no code"})
        res = updater.apply_update(self.cfg, url=uri, root=self.root)
        self.assertFalse(res["ok"])
        self.assertEqual((self.root / "sky.py").read_text(encoding="utf-8"), "old sky.py")

    def test_apply_update_too_big(self):
        uri = make_zip(self.dir / "big.zip", {"sky.py": "x" * 1000})
        res = updater.apply_update(self.cfg, url=uri, root=self.root, max_size=10)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], i18n.tr(self.cfg, "server.update_too_big"))

    def test_apply_update_download_error(self):
        res = updater.apply_update(self.cfg, url=(self.dir / "missing.zip").as_uri(), root=self.root)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], i18n.tr(self.cfg, "server.update_download_failed",
                                               error=res["error"].split(": ", 1)[-1]))

    def test_apply_update_via_manifest(self):
        uri = make_zip(self.dir / "sky-9.9.9.zip", {"sky.py": "from manifest"})
        manifest = write_manifest(self.dir / "m.json", {
            "version": "9.9.9", "url": uri, "changelog": "новое",
        })
        cfg = FakeCfg(update_url=manifest)
        res = updater.apply_update(cfg, root=self.root)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.root / "sky.py").read_text(encoding="utf-8"), "from manifest")

    def test_apply_update_manifest_without_file(self):
        manifest = write_manifest(self.dir / "m.json", {"version": "9.9.9"})
        cfg = FakeCfg(update_url=manifest)
        res = updater.apply_update(cfg, root=self.root)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], i18n.tr(cfg, "server.update_no_file"))

    def test_apply_update_nothing_to_update(self):
        manifest = write_manifest(self.dir / "m.json", {"version": "0.0.1", "url": "https://e/a.zip"})
        cfg = FakeCfg(update_url=manifest)
        res = updater.apply_update(cfg, root=self.root)
        self.assertFalse(res["ok"])
        self.assertIn("latest", res)

    def test_apply_update_no_update_url(self):
        with mock.patch.object(updater, "DEFAULT_UPDATE_URL", ""):
            res = updater.apply_update(FakeCfg(), root=self.root)
        self.assertFalse(res["ok"])
        self.assertTrue(res["error"])


if __name__ == "__main__":
    unittest.main()
