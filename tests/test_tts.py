# -*- coding: utf-8 -*-
"""Тесты серверной озвучки (tts.py) и иконки трея (tray.make_tray_icon)."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from unittest import mock

from sky import providers, tts, tray


class FakeCfg:
    def __init__(self, **data):
        self.data = dict(data)

    def get(self, key, default=None):
        return self.data.get(key, default)


class CleanTextTests(unittest.TestCase):
    def test_collapses_whitespace(self):
        self.assertEqual(tts.clean_text("  Привет,\n  пользователь \t "), "Привет, пользователь")

    def test_empty(self):
        self.assertEqual(tts.clean_text(""), "")
        self.assertEqual(tts.clean_text(None), "")

    def test_truncates_long_text(self):
        out = tts.clean_text("a" * (tts.MAX_TTS_CHARS + 500))
        self.assertLessEqual(len(out), tts.MAX_TTS_CHARS + 1)
        self.assertTrue(out.endswith("…"))


class SpeakerTests(unittest.TestCase):
    def test_disabled_returns_false(self):
        sp = tts.Speaker(FakeCfg(tts_enabled=False))
        self.assertFalse(sp.enabled())
        self.assertFalse(sp.speak("Привет"))

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_speak_calls_runner_with_voice(self):
        done = threading.Event()
        spoken = []

        def runner(text, voice, volume):
            spoken.append((text, voice, volume))
            done.set()

        cfg = FakeCfg(tts_enabled=True, tts_voice="Microsoft Irina")
        sp = tts.Speaker(cfg, runner=runner)
        try:
            self.assertTrue(sp.speak("Всё готово,\n  пользователь"))
            self.assertTrue(done.wait(3), "runner не был вызван")
            self.assertEqual(spoken, [("Всё готово, пользователь", "Microsoft Irina", 100)])
        finally:
            sp.shutdown()

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_empty_text_not_spoken(self):
        sp = tts.Speaker(FakeCfg(tts_enabled=True), runner=lambda t, v, vol: None)
        try:
            self.assertFalse(sp.speak("   "))
        finally:
            sp.shutdown()

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_stop_drops_queued_phrases(self):
        spoken = []
        gate = threading.Event()

        def runner(text, voice, volume):
            spoken.append(text)
            gate.wait(1.5)

        sp = tts.Speaker(FakeCfg(tts_enabled=True), runner=runner)
        try:
            sp.speak("первая")
            sp.speak("вторая")
            sp.speak("третья")
            time.sleep(0.15)
            sp.stop()
            gate.set()
            time.sleep(0.3)
            self.assertEqual(spoken, ["первая"])
        finally:
            sp.shutdown()


class RedactSecretsTests(unittest.TestCase):
    def test_password_is_masked(self):
        out = tts.redact_secrets("Ваш пароль: qwerty123")
        self.assertNotIn("qwerty123", out)
        self.assertIn("пароль", out)
        self.assertIn("скрыто", out)

    def test_english_password_masked_with_hidden(self):
        out = tts.redact_secrets("Your password is hunter2")
        self.assertNotIn("hunter2", out)
        self.assertIn("hidden", out)

    def test_pin_codes_tokens_and_cards_masked(self):
        cases = [
            ("ПИН-код 4821", "4821"),
            ("код подтверждения 123456", "123456"),
            ("одноразовый код: 987654", "987654"),
            ("token abcdefgh12345", "abcdefgh12345"),
            ("sk-live_abcdef1234567890", "abcdef1234567890"),
            ("номер карты 4111 1111 1111 1111", "4111"),
            ("секретный код 5555", "5555"),
        ]
        for src, secret in cases:
            out = tts.redact_secrets(src)
            self.assertNotIn(secret, out, src)
            self.assertIn(tts._mask_word(src), out, src)

    def test_plain_words_after_password_are_not_masked(self):
        for src in ["пароль от аккаунта", "Нужен пароль для входа", "password is required"]:
            self.assertEqual(tts.redact_secrets(src), src)

    def test_dates_times_and_plans_untouched(self):
        for src in ["Встреча 2026-12-20 в 10:30", "1. Открыть окно\n2. Нажать ОК", "Шаг 2 из 3"]:
            self.assertEqual(tts.redact_secrets(src), src)

    def test_prepare_text_redacts_and_cleans(self):
        out = tts.prepare_text("  PIN 4821\n  готово ")
        self.assertNotIn("4821", out)
        self.assertEqual(out, "PIN скрыто готово")


class ApiSpeakerTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "win32":
            self.skipTest("TTS только для Windows")

    def test_api_engine_calls_runner_then_player(self):
        done = threading.Event()
        calls = []

        def api_runner(text, voice):
            calls.append((text, voice))
            return b"RIFF...."

        def player(data, volume):
            calls.append(("played", data, volume))
            done.set()

        cfg = FakeCfg(tts_enabled=True, tts_engine="api", tts_api_voice="nova", tts_volume=40)
        sp = tts.Speaker(cfg, api_runner=api_runner, player=player)
        try:
            self.assertTrue(sp.speak("Пароль: qwerty123, всё готово"))
            self.assertTrue(done.wait(3), "player не был вызван")
            text, voice = calls[0]
            self.assertEqual(voice, "nova")
            self.assertNotIn("qwerty123", text)
            self.assertIn("скрыто", text)
            self.assertEqual(calls[1], ("played", b"RIFF....", 40))
        finally:
            sp.shutdown()

    def test_api_engine_inherits_main_server_and_key(self):
        seen = {}
        ev = threading.Event()

        def fake_synth(base, key, model, text, voice="", timeout=90.0):
            seen.update(base=base, key=key, model=model, text=text, voice=voice)
            return b"RIFF"

        cfg = FakeCfg(
            tts_enabled=True, tts_engine="api", tts_model="tts-1",
            base_url="https://main.example/v1", api_key="main-key",
            tts_base_url="", tts_api_key="", tts_api_voice="",
        )
        sp = tts.Speaker(cfg, player=lambda d, vol: ev.set())
        with mock.patch.object(tts, "synthesize_api", side_effect=fake_synth):
            try:
                self.assertTrue(sp.speak("готово"))
                self.assertTrue(ev.wait(3))
            finally:
                sp.shutdown()
        self.assertEqual(seen["base"], "https://main.example/v1")
        self.assertEqual(seen["key"], "main-key")
        self.assertEqual(seen["model"], "tts-1")
        self.assertEqual(seen["text"], "готово")

    def test_api_engine_uses_own_server_and_key(self):
        seen = {}
        ev = threading.Event()

        def fake_synth(base, key, model, text, voice="", timeout=90.0):
            seen.update(base=base, key=key, model=model, voice=voice)
            return b"RIFF"

        cfg = FakeCfg(
            tts_enabled=True, tts_engine="api", tts_model="tts-1", tts_api_voice="alloy",
            base_url="https://main.example/v1", api_key="main-key",
            tts_base_url="https://tts.example/v1/", tts_api_key="tts-key",
        )
        sp = tts.Speaker(cfg, player=lambda d, vol: ev.set())
        with mock.patch.object(tts, "synthesize_api", side_effect=fake_synth):
            try:
                self.assertTrue(sp.speak("привет"))
                self.assertTrue(ev.wait(3))
            finally:
                sp.shutdown()
        self.assertEqual(seen["base"], "https://tts.example/v1/")
        self.assertEqual(seen["key"], "tts-key")
        self.assertEqual(seen["voice"], "alloy")

    def test_api_error_reported_via_callback(self):
        ev = threading.Event()
        errors = []

        def bad_runner(text, voice):
            raise RuntimeError("TTS server returned HTTP 500")

        def on_error(msg):
            errors.append(msg)
            ev.set()

        cfg = FakeCfg(tts_enabled=True, tts_engine="api")
        sp = tts.Speaker(cfg, api_runner=bad_runner, player=lambda d, vol: None, on_error=on_error)
        try:
            self.assertTrue(sp.speak("привет"))
            self.assertTrue(ev.wait(3), "on_error не был вызван")
            self.assertIn("HTTP 500", errors[0])
        finally:
            sp.shutdown()

    def test_synthesize_api_requires_url_and_model(self):
        with self.assertRaises(RuntimeError):
            tts.synthesize_api("", "key", "tts-1", "привет")
        with self.assertRaises(RuntimeError):
            tts.synthesize_api("https://api.example/v1", "key", "", "привет")
        self.assertEqual(tts.synthesize_api("https://api.example/v1", "key", "tts-1", "   "), b"")


class FetchAllModelsTests(unittest.TestCase):
    def test_lists_all_models_with_speech_first(self):
        data = {"data": [
            {"id": "gpt-4o", "created": 200},
            {"id": "whisper-1", "created": 100},
            {"id": "gpt-4o-mini-tts", "created": 1},
        ]}
        with mock.patch.object(providers, "_open_json", return_value=data) as m:
            out = providers.fetch_all_models("https://api.example.com/v1/", "sk-test")
        m.assert_called_once_with("https://api.example.com/v1/models", "sk-test", timeout=20.0)
        ids = [x["id"] for x in out["models"]]
        self.assertEqual(ids[0], "gpt-4o-mini-tts")
        self.assertTrue(out["models"][0]["speech"])
        self.assertIn("gpt-4o", ids)
        self.assertEqual(out["total"], 3)
        self.assertEqual(out["base_url"], "https://api.example.com/v1")

    def test_empty_base_url_raises(self):
        with self.assertRaises(providers.ProviderError):
            providers.fetch_all_models("", "sk-test")


class VolumeTests(unittest.TestCase):
    def test_clamp_volume(self):
        self.assertEqual(tts.clamp_volume(40), 40)
        self.assertEqual(tts.clamp_volume(150), 100)
        self.assertEqual(tts.clamp_volume(-5), 0)
        self.assertEqual(tts.clamp_volume("35"), 35)
        self.assertEqual(tts.clamp_volume(None), 100)
        self.assertEqual(tts.clamp_volume("abc"), 100)

    def test_ps_script_sets_volume(self):
        self.assertIn("$s.Volume", tts._PS_SCRIPT)
        self.assertIn("SKY_TTS_VOLUME", tts._PS_SCRIPT)

    @staticmethod
    def _wav(samples):
        import array
        import struct
        data = array.array("h", samples).tobytes()
        fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
        return b"RIFF" + struct.pack("<I", len(body)) + body

    def test_apply_volume_scales_16bit_wav(self):
        import array
        wav = self._wav([1000, -1000, 32767, -32768])
        out = tts.apply_volume(wav, 50)
        samples = array.array("h")
        samples.frombytes(out[-8:])
        self.assertEqual(list(samples), [500, -500, 16384, -16384])

    def test_apply_volume_zero_silences(self):
        import array
        wav = self._wav([1000, -1000])
        out = tts.apply_volume(wav, 0)
        samples = array.array("h")
        samples.frombytes(out[-4:])
        self.assertEqual(list(samples), [0, 0])

    def test_apply_volume_full_and_non_wav_unchanged(self):
        wav = self._wav([1000, -1000])
        self.assertEqual(tts.apply_volume(wav, 100), wav)
        mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 100
        self.assertEqual(tts.apply_volume(mp3, 30), mp3)
        self.assertEqual(tts.apply_volume(b"", 30), b"")

    def test_apply_volume_skips_8bit_wav(self):
        import struct
        data = bytes([128, 200, 50, 10])
        fmt = struct.pack("<HHIIHH", 1, 1, 8000, 8000, 1, 8)
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
        wav = b"RIFF" + struct.pack("<I", len(body)) + body
        self.assertEqual(tts.apply_volume(wav, 50), wav)

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_spawn_speech_passes_volume_env(self):
        captured = {}

        def fake_popen(args, **kw):
            captured.update(kw)
            return object()

        with mock.patch.object(tts.subprocess, "Popen", side_effect=fake_popen):
            tts._spawn_speech("привет", "Microsoft Irina", 35)
        self.assertEqual(captured["env"]["SKY_TTS_VOLUME"], "35")
        self.assertEqual(captured["env"]["SKY_TTS_VOICE"], "Microsoft Irina")

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_speaker_passes_volume_to_sapi_runner(self):
        done = threading.Event()
        seen = {}

        def runner(text, voice, volume):
            seen.update(volume=volume)
            done.set()

        sp = tts.Speaker(FakeCfg(tts_enabled=True, tts_volume=35), runner=runner)
        try:
            self.assertEqual(sp.volume(), 35)
            self.assertTrue(sp.speak("привет"))
            self.assertTrue(done.wait(3))
            self.assertEqual(seen["volume"], 35)
        finally:
            sp.shutdown()

    def test_speaker_volume_default(self):
        sp = tts.Speaker(FakeCfg(tts_enabled=True))
        self.assertEqual(sp.volume(), 100)
        sp = tts.Speaker(FakeCfg(tts_enabled=True, tts_volume=250))
        self.assertEqual(sp.volume(), 100)


class WavHeaderTests(unittest.TestCase):
    @staticmethod
    def _wav(samples, riff_size=None, data_size=None):
        import array
        import struct
        data = array.array("h", samples).tobytes()
        fmt = struct.pack("<HHIIHH", 1, 1, 24000, 48000, 2, 16)
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + \
            struct.pack("<I", len(data) if data_size is None else data_size) + data
        return b"RIFF" + struct.pack("<I", len(body) if riff_size is None else riff_size) + body

    def test_normalize_streaming_header(self):
        # так отдают WAV многие TTS-шлюзы: размеры 0x7FFFFFFF вместо реальных
        wav = self._wav([100, -100, 200], riff_size=0x7FFFFFFF, data_size=0x7FFFFFFF)
        out = tts.normalize_wav(wav)
        self.assertEqual(len(out), len(wav))
        self.assertEqual(int.from_bytes(out[4:8], "little"), len(out) - 8)
        i = out.find(b"data")
        self.assertEqual(int.from_bytes(out[i + 4:i + 8], "little"), len(wav) - (i + 8))
        self.assertEqual(out[i + 8:], wav[i + 8:])

    def test_normalize_zero_and_ffffffff_sizes(self):
        for bad in (0, 0xFFFFFFFF, 0x7FFFFFFF):
            wav = self._wav([1, 2, 3], riff_size=bad, data_size=bad)
            out = tts.normalize_wav(wav)
            self.assertEqual(int.from_bytes(out[4:8], "little"), len(out) - 8)
            i = out.find(b"data")
            self.assertEqual(int.from_bytes(out[i + 4:i + 8], "little"), len(wav) - (i + 8))

    def test_normalize_valid_wav_unchanged(self):
        wav = self._wav([1000, -1000])
        self.assertEqual(tts.normalize_wav(wav), wav)
        # идемпотентность
        broken = self._wav([1, 2], riff_size=0x7FFFFFFF, data_size=0x7FFFFFFF)
        fixed = tts.normalize_wav(broken)
        self.assertEqual(tts.normalize_wav(fixed), fixed)

    def test_normalize_non_wav_unchanged(self):
        self.assertEqual(tts.normalize_wav(b""), b"")
        mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 100
        self.assertEqual(tts.normalize_wav(mp3), mp3)

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_play_audio_normalizes_wav_before_playback(self):
        wav = self._wav([100, -100, 200], riff_size=0x7FFFFFFF, data_size=0x7FFFFFFF)
        seen = {}

        def fake_play(path):
            seen["data"] = Path(path).read_bytes()
            return True

        with mock.patch.object(tts, "_play_wav", side_effect=fake_play):
            tts.play_audio(wav, 100)
        out = seen["data"]
        self.assertEqual(int.from_bytes(out[4:8], "little"), len(out) - 8)
        i = out.find(b"data")
        self.assertEqual(int.from_bytes(out[i + 4:i + 8], "little"), len(out) - (i + 8))

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_play_audio_wav_fallback_uses_waveaudio_mci(self):
        wav = self._wav([100, -100])
        with mock.patch.object(tts, "_play_wav", return_value=False), \
                mock.patch.object(tts, "_play_via_mci") as mci:
            tts.play_audio(wav, 50)
        mci.assert_called_once()
        self.assertEqual(mci.call_args[0][2], "waveaudio")

    @unittest.skipUnless(sys.platform == "win32", "TTS только для Windows")
    def test_play_audio_mp3_uses_mpegvideo_mci(self):
        mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 100
        with mock.patch.object(tts, "_play_via_mci") as mci:
            tts.play_audio(mp3, 100)
        mci.assert_called_once()
        self.assertEqual(mci.call_args[0][2], "mpegvideo")


class TrayIconTests(unittest.TestCase):
    def test_make_tray_icon_creates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub" / "tray.ico"
            out = tray.make_tray_icon(p)
            if out is None:
                self.skipTest("Pillow недоступна")
            self.assertTrue(Path(out).is_file())
            self.assertGreater(Path(out).stat().st_size, 100)
            # повторный вызов возвращает тот же файл, не перерисовывая
            self.assertEqual(tray.make_tray_icon(p), Path(out))


def _load_sky_main():
    """Загрузить sky.py (лежит рядом с пакетом sky/) как отдельный модуль."""
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "sky.py"
    spec = importlib.util.spec_from_file_location("sky_main", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NoConsoleLaunchTests(unittest.TestCase):
    def test_relaunch_hidden_spawns_detached_with_env(self):
        if sys.platform != "win32":
            self.skipTest("только Windows")
        with mock.patch.object(tray.subprocess, "Popen") as popen:
            self.assertTrue(tray.relaunch_hidden("C:/py/pythonw.exe", "C:/sky/sky.py", ["--port", "9000"], cwd="C:/sky"))
        self.assertEqual(popen.call_count, 1)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["C:/py/pythonw.exe", "C:/sky/sky.py", "--port", "9000"])
        self.assertEqual(kwargs["env"].get("SKY_NO_RELAUNCH"), "1")
        self.assertTrue(kwargs["creationflags"] & 0x00000008)  # DETACHED_PROCESS
        self.assertEqual(kwargs["stdout"], tray.subprocess.DEVNULL)
        self.assertTrue(kwargs["close_fds"])

    def test_relaunch_hidden_returns_false_on_error(self):
        if sys.platform != "win32":
            self.skipTest("только Windows")
        with mock.patch.object(tray.subprocess, "Popen", side_effect=OSError("boom")):
            self.assertFalse(tray.relaunch_hidden("C:/py/pythonw.exe", "C:/sky/sky.py"))

    def test_pythonw_path_next_to_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "python.exe"
            exe.write_text("", encoding="utf-8")
            with mock.patch.object(tray.sys, "executable", str(exe)):
                self.assertIsNone(tray.pythonw_path())
                (Path(tmp) / "pythonw.exe").write_text("", encoding="utf-8")
                self.assertEqual(tray.pythonw_path(), Path(tmp) / "pythonw.exe")

    def test_has_console_false_without_window(self):
        if sys.platform != "win32":
            self.skipTest("только Windows")
        with mock.patch.object(tray, "_console_hwnd", return_value=0):
            self.assertFalse(tray.has_console())

    def test_has_console_true_with_window(self):
        if sys.platform != "win32":
            self.skipTest("только Windows")
        fake = mock.Mock()
        fake.IsWindowVisible.return_value = 1
        with mock.patch.object(tray, "_console_hwnd", return_value=12345), \
                mock.patch.object(tray, "_user32", return_value=fake):
            self.assertTrue(tray.has_console())
        fake.IsWindowVisible.return_value = 0
        with mock.patch.object(tray, "_console_hwnd", return_value=12345), \
                mock.patch.object(tray, "_user32", return_value=fake):
            self.assertFalse(tray.has_console())

    def test_hide_and_show_console_call_showwindow(self):
        if sys.platform != "win32":
            self.skipTest("только Windows")
        fake = mock.Mock()
        with mock.patch.object(tray, "_console_hwnd", return_value=777), \
                mock.patch.object(tray, "_user32", return_value=fake):
            self.assertTrue(tray.hide_console())
            fake.ShowWindow.assert_called_with(777, tray.SW_HIDE)
            self.assertTrue(tray.show_console())
            fake.ShowWindow.assert_called_with(777, 5)
        with mock.patch.object(tray, "_console_hwnd", return_value=0):
            self.assertFalse(tray.hide_console())
            self.assertFalse(tray.show_console())

    def test_message_box_uses_user32(self):
        fake = mock.Mock()
        with mock.patch.object(tray, "_user32", return_value=fake):
            self.assertTrue(tray.message_box("Ошибка", "Sky", error=True))
        self.assertEqual(fake.MessageBoxW.call_count, 1)

    def test_sky_relaunch_skips_when_flags_or_env(self):
        sky_mod = _load_sky_main()

        with mock.patch.object(sky_mod.sys, "argv", ["sky.py", "--console"]):
            self.assertFalse(sky_mod._relaunch_without_console())
        with mock.patch.object(sky_mod.sys, "argv", ["sky.py", "--no-tray"]):
            self.assertFalse(sky_mod._relaunch_without_console())
        with mock.patch.object(sky_mod.sys, "argv", ["sky.py"]),                 mock.patch.dict(sky_mod.os.environ, {"SKY_NO_RELAUNCH": "1"}):
            self.assertFalse(sky_mod._relaunch_without_console())

    def test_sky_relaunch_skips_without_console_window(self):
        sky_mod = _load_sky_main()

        with mock.patch.object(sky_mod.sys, "argv", ["sky.py"]):
            sky_mod.os.environ.pop("SKY_NO_RELAUNCH", None)
            with mock.patch.object(tray, "has_console", return_value=False):
                self.assertFalse(sky_mod._relaunch_without_console())

    def test_sky_relaunch_when_console_present(self):
        sky_mod = _load_sky_main()

        with mock.patch.object(sky_mod.sys, "argv", ["sky.py", "--port", "9001"]):
            sky_mod.os.environ.pop("SKY_NO_RELAUNCH", None)
            with mock.patch.object(tray, "has_console", return_value=True),                     mock.patch.object(tray, "pythonw_path", return_value=Path("C:/py/pythonw.exe")),                     mock.patch.object(tray, "relaunch_hidden", return_value=True) as rl:
                self.assertTrue(sky_mod._relaunch_without_console())
            rl.assert_called_once()
            args = rl.call_args[0]
            self.assertEqual(args[1], sky_mod.ROOT / "sky.py")
            self.assertEqual(args[2], ["--port", "9001"])


if __name__ == "__main__":
    unittest.main()
