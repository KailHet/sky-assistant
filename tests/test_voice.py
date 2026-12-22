# -*- coding: utf-8 -*-
"""Тесты голосового управления (без микрофона и без сети).

Проверяются: нормализация русской речи, поиск ключевого слова (включая
опечатки распознавания), разбор фраз и логика VoiceListener на фейковых
агенте и шине событий.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sky import voice  # noqa: E402
from sky.voice import VoiceListener, norm_text, parse_command, parse_wake_words, split_wake  # noqa: E402

DEFAULT_WAKE = "скай, скай дайв, скайдей, эй скай, окей скай"


class FakeCfg:
    def __init__(self, **kw):
        self.data = {
            "api_key": "sk-test-1234567890",
            "voice_wake_words": DEFAULT_WAKE,
            "voice_timeout": 8,
            "voice_auto_start": True,
            "voice_device": "",
        }
        self.data.update(kw)

    def get(self, key, default=None):
        return self.data.get(key, default)


class FakeBus:
    def __init__(self):
        self.events = []

    def emit(self, ev):
        self.events.append(ev)

    def voice_events(self):
        return [e["voice"] for e in self.events if e.get("type") == "voice"]

    def log_msgs(self):
        return [e["entry"]["msg"] for e in self.events if e.get("type") == "log"]


class FakeAgent:
    def __init__(self):
        self.active = False
        self.calls = []
        self.pending_data = None

    def is_active(self):
        return self.active

    def pending(self):
        return self.pending_data

    def answer(self, text):
        self.calls.append(("answer", text))
        return True

    def confirm(self, allow):
        self.calls.append(("confirm", bool(allow)))
        return True

    def start(self, task, dry_run=False):
        self.calls.append(("start", task, dry_run))
        return {"run_id": "test"}

    def start_preset(self, preset, dry_run=False):
        pid = preset.get("id") if isinstance(preset, dict) else preset
        self.calls.append(("start_preset", pid, dry_run))
        return {"run_id": "test", "preset": pid}

    def stop(self):
        self.calls.append(("stop",))

    def pause(self):
        self.calls.append(("pause",))

    def resume(self):
        self.calls.append(("resume",))


class TextParsingTests(unittest.TestCase):
    def test_norm_text(self):
        self.assertEqual(norm_text("Скай, открой Блокнот!"), "скай открой блокнот")
        self.assertEqual(norm_text("  Ёлка   и   ёжик  "), "елка и ежик")
        self.assertEqual(norm_text("Привет, мир... 123?"), "привет мир 123")
        self.assertEqual(norm_text(""), "")

    def test_parse_wake_words(self):
        phrases = parse_wake_words(DEFAULT_WAKE)
        self.assertIn(("скай",), phrases)
        self.assertIn(("скай", "дайв"), phrases)
        self.assertIn(("эй", "скай"), phrases)
        self.assertIn(("скайдей",), phrases)
        # длинные фразы идут первыми
        self.assertEqual(phrases[0], ("скай", "дайв"))

    def test_parse_wake_words_latin(self):
        phrases = parse_wake_words("Sky, Hey Sky")
        self.assertIn(("скай",), phrases)
        self.assertIn(("эй", "скай"), phrases)

    def test_split_wake(self):
        ph = parse_wake_words(DEFAULT_WAKE)
        self.assertEqual(split_wake("Скай, открой блокнот", ph), (True, "открой блокнот"))
        self.assertEqual(split_wake("скай", ph), (True, ""))
        self.assertEqual(split_wake("скай дайв открой блокнот", ph), (True, "открой блокнот"))
        self.assertEqual(split_wake("эй скай покажи погоду", ph), (True, "покажи погоду"))
        self.assertEqual(split_wake("скайдей запусти браузер", ph), (True, "запусти браузер"))
        self.assertEqual(split_wake("открой блокнот", ph)[0], False)

    def test_split_wake_fuzzy(self):
        ph = parse_wake_words(DEFAULT_WAKE)
        # типичные ошибки распознавания «скай дайв»
        self.assertEqual(split_wake("скай дав открой калькулятор", ph), (True, "открой калькулятор"))
        self.assertEqual(split_wake("скай дайф что там на экране", ph), (True, "что там на экране"))
        self.assertEqual(split_wake("скай дайв, закрой окно", ph), (True, "закрой окно"))
        # «дайв» после «скай» не попадает в команду
        self.assertEqual(split_wake("скай дав", ph), (True, ""))

    def test_split_wake_custom(self):
        ph = parse_wake_words("компьютер, эй компьютер")
        self.assertEqual(split_wake("компьютер открой браузер", ph), (True, "открой браузер"))
        self.assertEqual(split_wake("эй компьютер выключи звук", ph), (True, "выключи звук"))
        self.assertFalse(split_wake("скай открой браузер", ph)[0])

    def test_parse_command(self):
        self.assertEqual(parse_command("открой блокнот"), "Открой блокнот")
        self.assertEqual(parse_command("пожалуйста открой блокнот"), "Открой блокнот")
        self.assertEqual(parse_command("  ну   покажи  погоду "), "Покажи погоду")
        self.assertEqual(parse_command(""), "")
        self.assertEqual(parse_command("...!!!"), "")


class ListenerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = FakeCfg()
        self.bus = FakeBus()
        self.agent = FakeAgent()
        self.v = VoiceListener(self.cfg, self.bus, self.agent)
        p = mock.patch.object(voice, "_beep", lambda seq: None)
        p.start()
        self.addCleanup(p.stop)
        # изолируем от реального %USERPROFILE%\.sky\presets.json пользователя
        p2 = mock.patch.object(voice, "load_presets", return_value=[])
        p2.start()
        self.addCleanup(p2.stop)

    def tearDown(self):
        self.v.stop()

    def test_status_initial(self):
        st = self.v.status()
        self.assertEqual(st["state"], "off")
        self.assertFalse(st["running"])
        self.assertIn("скай", st["wake_words"])
        self.assertEqual(st["timeout"], 8)
        self.assertTrue(st["auto_start"])
        self.assertEqual(st["engine"], "tinyasr")
        self.assertEqual(st["model"], "en-ru-uk")

    def test_wake_then_command(self):
        self.v._on_final("скай")
        st = self.v.status()
        self.assertEqual(st["state"], "awake")
        self.assertEqual(st["wake_hits"], 1)
        self.assertEqual(self.agent.calls, [])

        self.v._on_final("открой блокнот")
        self.assertEqual(self.agent.calls, [("start", "Открой блокнот", False)])
        st = self.v.status()
        self.assertEqual(st["state"], "listening")
        self.assertEqual(st["commands"], 1)
        self.assertEqual(st["last_command"], "Открой блокнот")
        self.assertEqual(st["last_text"], "открой блокнот")
        self.assertTrue(any(e.get("type") == "voice" for e in self.bus.events))

    def test_single_phrase_command(self):
        self.v._on_final("скай дайв открой калькулятор")
        self.assertEqual(self.agent.calls, [("start", "Открой калькулятор", False)])
        self.assertEqual(self.v.status()["state"], "listening")

    def test_fuzzy_wake_command(self):
        self.v._on_final("скай дав открой блокнот")
        self.assertEqual(self.agent.calls, [("start", "Открой блокнот", False)])

    def test_no_wake_no_action(self):
        self.v._state = "listening"
        self.v._on_final("просто разговор про погоду")
        self.assertEqual(self.agent.calls, [])
        self.assertEqual(self.v.status()["wake_hits"], 0)
        self.assertEqual(self.v.status()["state"], "listening")

    def test_cancel_while_awake(self):
        self.v._on_final("скай")
        self.assertEqual(self.v.status()["state"], "awake")
        self.v._on_final("отмена")
        self.assertEqual(self.v.status()["state"], "listening")
        self.assertEqual(self.agent.calls, [])
        self.assertTrue(any("отмена" in m for m in self.bus.log_msgs()))

    def test_wake_only_twice_keeps_awake(self):
        self.v._on_final("скай")
        self.v._on_final("скай дайв")
        st = self.v.status()
        self.assertEqual(st["state"], "awake")
        self.assertEqual(st["wake_hits"], 2)
        self.assertEqual(self.agent.calls, [])

    def test_awake_timeout(self):
        self.v._on_final("скай")
        self.assertEqual(self.v.status()["state"], "awake")
        self.v._awake_until = time.time() - 1
        self.v._check_awake_timeout()
        self.assertEqual(self.v.status()["state"], "listening")
        # после таймаута фраза без ключевого слова игнорируется
        self.v._on_final("открой блокнот")
        self.assertEqual(self.agent.calls, [])

    def test_active_agent_controls(self):
        self.agent.active = True
        self.v._on_final("скай стоп")
        self.assertEqual(self.agent.calls, [("stop",)])
        self.v._on_final("скай пауза")
        self.assertEqual(self.agent.calls[-1], ("pause",))
        self.v._on_final("скай продолжай")
        self.assertEqual(self.agent.calls[-1], ("resume",))
        self.assertEqual(self.v.status()["state"], "listening")

    def test_active_agent_ignores_new_task(self):
        self.agent.active = True
        self.v._on_final("скай открой блокнот")
        self.assertEqual(self.agent.calls, [])
        self.assertTrue(any("агент занят" in m for m in self.bus.log_msgs()))

    def test_idle_stop_word(self):
        self.v._on_final("скай стоп")
        self.assertEqual(self.agent.calls, [])
        self.assertTrue(any("отменено" in m for m in self.bus.log_msgs()))

    def test_auto_start_disabled(self):
        self.cfg.data["voice_auto_start"] = False
        self.v._on_final("скай открой блокнот")
        self.assertEqual(self.agent.calls, [])
        st = self.v.status()
        self.assertEqual(st["last_command"], "Открой блокнот")
        self.assertEqual(st["commands"], 1)
        self.assertFalse(st["auto_start"])

    def test_no_api_key_warns(self):
        self.cfg.data["api_key"] = ""
        self.v._on_final("скай открой блокнот")
        self.assertEqual(self.agent.calls, [])
        self.assertTrue(any("API-ключ" in m for m in self.bus.log_msgs()))

    def test_stop_when_idle(self):
        self.v.stop()
        st = self.v.status()
        self.assertEqual(st["state"], "off")
        self.assertFalse(st["running"])


class PendingVoiceTests(unittest.TestCase):
    """Голосовой ответ на вопросы агента (confirm/ask) без ключевого слова."""

    def setUp(self):
        self.cfg = FakeCfg()
        self.bus = FakeBus()
        self.agent = FakeAgent()
        self.v = VoiceListener(self.cfg, self.bus, self.agent)
        p = mock.patch.object(voice, "_beep", lambda seq: None)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(voice, "load_presets", return_value=[])
        p2.start()
        self.addCleanup(p2.stop)

    def tearDown(self):
        self.v.stop()

    def test_match_option(self):
        opts = ["report.txt", "notes.txt", "photo.jpg"]
        self.assertEqual(voice._match_option("2", opts), 1)
        self.assertEqual(voice._match_option("второй", opts), 1)
        self.assertEqual(voice._match_option("выбери третий", opts), 2)
        self.assertEqual(voice._match_option("вариант 1", opts), 0)
        self.assertEqual(voice._match_option("notes.txt", opts), 1)
        self.assertEqual(voice._match_option("notes", opts), 1)
        self.assertEqual(voice._match_option("photo", opts), 2)
        self.assertEqual(voice._match_option("9", opts), -1)
        self.assertEqual(voice._match_option("непонятно", opts), -1)
        self.assertEqual(voice._match_option("", opts), -1)
        # неоднозначное частичное совпадение — не выбираем
        self.assertEqual(voice._match_option("report", ["report1.txt", "report2.txt"]), -1)

    def test_pending_confirm_yes_no_stop(self):
        self.agent.active = True
        self.agent.pending_data = {"kind": "confirm", "text": "Точно удалить файл?", "options": []}
        self.v._on_final("да")
        self.assertEqual(self.agent.calls, [("confirm", True)])
        self.v._on_final("нет")
        self.assertEqual(self.agent.calls[-1], ("confirm", False))
        self.v._on_final("давай удаляй")
        self.assertEqual(self.agent.calls[-1], ("confirm", True))
        self.v._on_final("стоп")
        self.assertEqual(self.agent.calls[-1], ("stop",))
        # непонятный ответ: не подтверждаем и не запускаем команду
        n = len(self.agent.calls)
        self.v._on_final("наверное")
        self.assertEqual(len(self.agent.calls), n)
        self.assertTrue(any("не понял ответ" in m for m in self.bus.log_msgs()))

    def test_pending_confirm_requires_active(self):
        self.agent.active = False
        self.agent.pending_data = {"kind": "confirm", "text": "Точно?", "options": []}
        self.v._on_final("да")
        self.assertEqual(self.agent.calls, [])

    def test_pending_ask_options_by_number_and_text(self):
        self.agent.active = True
        self.agent.pending_data = {
            "kind": "ask", "text": "Какой файл удалить?",
            "options": ["report.txt", "notes.txt", "photo.jpg"],
        }
        self.v._on_final("второй")
        self.assertEqual(self.agent.calls, [("answer", "notes.txt")])
        self.v._on_final("3")
        self.assertEqual(self.agent.calls[-1], ("answer", "photo.jpg"))
        self.v._on_final("report.txt")
        self.assertEqual(self.agent.calls[-1], ("answer", "report.txt"))
        # с ключевым словом: «скай notes»
        self.v._on_final("скай notes")
        self.assertEqual(self.agent.calls[-1], ("answer", "notes.txt"))
        # вариант не распознан — ответ не отправляем, агент не стартует задачу
        n = len(self.agent.calls)
        self.v._on_final("абракадабра")
        self.assertEqual(len(self.agent.calls), n)
        self.assertTrue(any("вариант не распознан" in m for m in self.bus.log_msgs()))

    def test_pending_ask_options_stop_word(self):
        self.agent.active = True
        self.agent.pending_data = {
            "kind": "ask", "text": "Какой файл удалить?",
            "options": ["a.txt", "b.txt"],
        }
        self.v._on_final("стоп")
        self.assertEqual(self.agent.calls, [("stop",)])

    def test_pending_ask_free_text(self):
        self.agent.active = True
        self.agent.pending_data = {"kind": "ask", "text": "Как назвать файл?", "options": []}
        self.v._on_final("отчёт за март")
        self.assertEqual(self.agent.calls, [("answer", "Отчет за март")])
        self.v._on_final("скай пожалуйста новый файл")
        self.assertEqual(self.agent.calls[-1], ("answer", "Новый файл"))

    def test_pending_without_keyword_does_not_start_task(self):
        self.agent.active = True
        self.agent.pending_data = {"kind": "confirm", "text": "Точно?", "options": []}
        self.v._on_final("да")
        self.assertEqual(self.agent.calls, [("confirm", True)])
        self.assertFalse(any(c[0] == "start" for c in self.agent.calls))
        self.assertEqual(self.v.status()["state"], "listening")


class LatinSpeechTests(unittest.TestCase):
    """Whisper пишет названия латиницей — они должны доходить до команды."""

    def test_norm_text_keeps_latin(self):
        self.assertEqual(norm_text("Скай, открой Steam!"), "скай открой steam")
        self.assertEqual(norm_text("включи Discord и Telegram"), "включи discord и telegram")

    def test_split_wake_with_latin_command(self):
        ph = parse_wake_words(DEFAULT_WAKE)
        self.assertEqual(split_wake("Скай, открой Steam", ph), (True, "открой steam"))
        self.assertEqual(split_wake("Sky, open Steam", ph), (True, "open steam"))
        self.assertEqual(split_wake("скай открой Steam в библиотеке", ph), (True, "открой steam в библиотеке"))


class EngineCatalogTests(unittest.TestCase):
    def test_canon_wcpp_model(self):
        self.assertEqual(voice.canon_wcpp_model("small"), "ggml-small.bin")
        self.assertEqual(voice.canon_wcpp_model("ggml-small"), "ggml-small.bin")
        self.assertEqual(voice.canon_wcpp_model("large-v3-turbo-q5_0"), "ggml-large-v3-turbo-q5_0.bin")
        self.assertEqual(voice.canon_wcpp_model(""), "")

    def test_engine_of_and_resolve_model(self):
        self.assertEqual(voice.engine_of(FakeCfg()), "tinyasr")
        self.assertEqual(voice.engine_of(FakeCfg(voice_engine="faster-whisper")), "faster-whisper")
        self.assertEqual(voice.engine_of(FakeCfg(voice_engine="whisper.cpp")), "whisper.cpp")
        self.assertEqual(voice.engine_of(FakeCfg(voice_engine="unknown")), "tinyasr")
        self.assertEqual(voice.resolve_model("vosk", ""), voice.MODEL_NAME)
        self.assertEqual(voice.resolve_model("faster-whisper", "small"), "small")
        self.assertEqual(voice.resolve_model("faster-whisper", "nope"), "small")
        self.assertEqual(voice.resolve_model("whisper.cpp", "small"), "ggml-small.bin")
        self.assertEqual(voice.resolve_model("whisper.cpp", "nope"), "ggml-small.bin")
        self.assertEqual(voice.resolve_model("vosk", "vosk-model-ru-0.42"), "vosk-model-ru-0.42")
        self.assertEqual(voice.engine_of(FakeCfg(voice_engine="tinyasr")), "tinyasr")
        self.assertEqual(voice.resolve_model("tinyasr", ""), "en-ru-uk")
        self.assertEqual(voice.resolve_model("tinyasr", "en-ru-uk"), "en-ru-uk")
        self.assertEqual(voice.resolve_model("tinyasr", "nope"), "en-ru-uk")

    def test_engines_info_catalog(self):
        info = voice.engines_info()
        ids = [e["id"] for e in info]
        self.assertEqual(ids, ["tinyasr", "vosk", "faster-whisper", "whisper.cpp"])
        for e in info:
            self.assertIn("label", e)
            self.assertIn("deps", e)
            self.assertIn("deps_hint", e)
            self.assertTrue(e["models"])
            self.assertEqual(sum(1 for m in e["models"] if m["default"]), 1)
            for m in e["models"]:
                self.assertIn("ready", m)
                self.assertIn("size_mb", m)
        fw = [e for e in info if e["id"] == "faster-whisper"][0]
        self.assertIn("large-v3-turbo", [m["id"] for m in fw["models"]])
        tz = [e for e in info if e["id"] == "tinyasr"][0]
        tz_models = {m["id"]: m for m in tz["models"]}
        self.assertIn("en-ru-uk", tz_models)
        self.assertTrue(tz_models["en-ru-uk"]["default"])
        self.assertTrue(all(m["size_mb"] > 0 for m in tz["models"]))

    def test_status_reports_engine_and_model(self):
        cfg = FakeCfg(voice_engine="faster-whisper", voice_model="tiny")
        v = VoiceListener(cfg, FakeBus(), FakeAgent())
        st = v.status()
        self.assertEqual(st["engine"], "faster-whisper")
        self.assertEqual(st["model"], "tiny")
        self.assertEqual(st["model_size_mb"], voice.FW_MODELS["tiny"]["size_mb"])
        self.assertIn("deps_hint", st)
        self.assertEqual([e["id"] for e in st["engines"]], ["tinyasr", "vosk", "faster-whisper", "whisper.cpp"])
        cfg2 = FakeCfg(voice_engine="whisper.cpp", voice_model="")
        v2 = VoiceListener(cfg2, FakeBus(), FakeAgent())
        self.assertEqual(v2.status()["model"], "ggml-small.bin")
        cfg3 = FakeCfg(voice_engine="tinyasr", voice_model="")
        v3 = VoiceListener(cfg3, FakeBus(), FakeAgent())
        self.assertEqual(v3.status()["model"], "en-ru-uk")
        self.assertEqual(v3.status()["model_size_mb"], voice.TINYASR_MODELS["en-ru-uk"]["size_mb"])

    def test_config_sanitizes_voice_engine_and_model(self):
        import tempfile
        from sky.config import Config
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "config.json")
            self.assertEqual(cfg.get("voice_engine"), "tinyasr")
            self.assertEqual(cfg.update({"voice_engine": "faster-whisper"}).get("voice_engine"), "faster-whisper")
            self.assertEqual(cfg.update({"voice_engine": "weird"}).get("voice_engine"), "tinyasr")
            self.assertEqual(cfg.update({"voice_engine": "whisper.cpp", "voice_model": " ggml-base.bin "}).get("voice_model"), "ggml-base.bin")
            self.assertEqual(cfg.update({"voice_engine": "tinyasr"}).get("voice_engine"), "tinyasr")
            self.assertEqual(cfg.update({"voice_engine": "tinyasr", "voice_model": " en-ru-uk "}).get("voice_model"), "en-ru-uk")


class AudioHelpersTests(unittest.TestCase):
    def test_resample_48k_to_16k(self):
        import numpy as np
        x = np.ones(4800, dtype=np.float32)
        y = voice._resample(x, 48000, 16000)
        self.assertEqual(len(y), 1600)
        self.assertTrue(np.allclose(y, 1.0, atol=1e-3))
        same = voice._resample(x, 16000, 16000)
        self.assertEqual(len(same), 4800)

    def test_to_float32_mono(self):
        import numpy as np
        pcm = np.array([0, 16384, -32768], dtype=np.int16).tobytes()
        y = voice._to_float32_mono(pcm)
        self.assertEqual(list(y), [0.0, 0.5, -1.0])
        self.assertEqual(len(voice._to_float32_mono(b"")), 0)

    def _speech(self, n, amp=0.2):
        import numpy as np
        t = np.arange(n, dtype=np.float32) / 16000.0
        return (amp * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)

    def _silence(self, n):
        import numpy as np
        return np.zeros(n, dtype=np.float32)

    def test_segmenter_silence_only(self):
        seg = voice.UtteranceSegmenter(16000)
        out = []
        for _ in range(20):
            out.extend(seg.feed(self._silence(2000)))
        self.assertEqual(out, [])

    def test_segmenter_speech_then_silence(self):
        seg = voice.UtteranceSegmenter(16000)
        out = []
        for _ in range(4):
            out.extend(seg.feed(self._speech(2000)))
        self.assertEqual(out, [])
        for _ in range(8):          # 1.0 с тишины > 0.9 с
            out.extend(seg.feed(self._silence(2000)))
        self.assertEqual(len(out), 1)
        self.assertGreaterEqual(len(out[0]), 4 * 2000 - 1)

    def test_segmenter_drops_too_short(self):
        seg = voice.UtteranceSegmenter(16000)
        out = []
        out.extend(seg.feed(self._speech(2000)))   # 0.125 с < 0.25 с
        for _ in range(8):
            out.extend(seg.feed(self._silence(2000)))
        self.assertEqual(out, [])

    def test_segmenter_short_pauses_do_not_split_phrase(self):
        # Короткие паузы между словами накапливаются по сумме > 0.9 с,
        # но каждая подряд меньше порога — фраза не должна резаться.
        seg = voice.UtteranceSegmenter(16000)
        out = []
        for _ in range(10):
            out.extend(seg.feed(self._speech(2000)))
            out.extend(seg.feed(self._silence(2000)))   # 0.125 с пауза
        self.assertEqual(out, [])
        for _ in range(8):
            out.extend(seg.feed(self._silence(2000)))
        self.assertEqual(len(out), 1)

    def test_segmenter_silence_counter_resets_on_speech(self):
        seg = voice.UtteranceSegmenter(16000, silence_seconds=0.5)
        out = []
        for _ in range(6):
            out.extend(seg.feed(self._speech(2000)))
            out.extend(seg.feed(self._silence(2000)))   # 3 × 0.125 = 0.375 < 0.5
        self.assertEqual(out, [])
        self.assertEqual(seg._silence, 2000)            # остался хвост последней паузы
        out.extend(seg.feed(self._silence(6000)))       # суммарно 0.5 с подряд → срез
        self.assertEqual(len(out), 1)

    def test_segmenter_set_silence_seconds(self):
        seg = voice.UtteranceSegmenter(16000)
        self.assertAlmostEqual(seg.silence_seconds, 0.9)
        seg.set_silence_seconds(1.6)
        self.assertAlmostEqual(seg.silence_seconds, 1.6)
        self.assertEqual(seg.silence_samples, int(1.6 * 16000))
        seg.set_silence_seconds(0.01)          # clamp снизу 0.2
        self.assertAlmostEqual(seg.silence_seconds, 0.2)
        out = []
        for _ in range(3):
            out.extend(seg.feed(self._speech(2000)))
        out.extend(seg.feed(self._silence(2000)))   # 0.125 с < 0.2
        self.assertEqual(out, [])
        out.extend(seg.feed(self._silence(2000)))   # 0.25 с > 0.2
        self.assertEqual(len(out), 1)

    def test_segmenter_cuts_long_utterance(self):
        seg = voice.UtteranceSegmenter(16000, max_seconds=1.0)
        out = []
        for _ in range(16):   # 2 с непрерывной речи
            out.extend(seg.feed(self._speech(2000)))
        self.assertGreaterEqual(len(out), 1)
        self.assertLessEqual(len(out[0]), 16000)


class TranscribeTests(unittest.TestCase):
    def setUp(self):
        self.v = VoiceListener(FakeCfg(), FakeBus(), FakeAgent())
        p = mock.patch.object(voice, "_beep", lambda seq: None)
        p.start()
        self.addCleanup(p.stop)

    def test_fw_transcribe(self):
        import numpy as np
        seen = {}

        class Seg:
            def __init__(self, text):
                self.text = text

        class FakeModel:
            def transcribe(self, audio, **kw):
                seen["len"] = len(audio)
                seen.update(kw)
                return iter([Seg(" Скай, открой Steam "), Seg("в библиотеке")]), None

        text = self.v._fw_transcribe(FakeModel(), np.zeros(16000, dtype=np.float32))
        self.assertEqual(text, "Скай, открой Steam в библиотеке")
        self.assertEqual(seen["language"], "ru")
        self.assertEqual(seen["beam_size"], 1)
        self.assertFalse(seen["vad_filter"])
        self.assertFalse(seen["condition_on_previous_text"])
        self.assertTrue(seen["without_timestamps"])

    def test_wcpp_transcribe_builds_command_and_cleans_output(self):
        import numpy as np
        captured = {}

        def fake_run(cmd, cwd=None, **kw):
            captured["cmd"] = cmd
            captured["cwd"] = cwd
            wav = cmd[cmd.index("-f") + 1]
            captured["wav_exists"] = Path(wav).is_file()
            with voice.wave.open(str(wav), "rb") as w:
                captured["params"] = (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes())
            captured["wav"] = wav
            return mock.Mock(returncode=0, stdout="[00:00:00.000 --> 00:00:01.000]  Скай, открой Steam\n[BLANK_AUDIO]\n".encode("utf-8"), stderr=b"")

        exe = Path("C:/fake/Release/whisper-cli.exe")
        model = Path("C:/fake/models/ggml-small.bin")
        with mock.patch.object(voice.subprocess, "run", fake_run):
            text = self.v._wcpp_transcribe(exe, model, np.zeros(16000, dtype=np.float32))
        self.assertEqual(text, "Скай, открой Steam")
        cmd = captured["cmd"]
        self.assertEqual(cmd[0], str(exe))
        self.assertEqual(cmd[cmd.index("-m") + 1], str(model))
        self.assertEqual(cmd[cmd.index("-l") + 1], "ru")
        self.assertIn("-nt", cmd)
        self.assertIn("-np", cmd)
        self.assertTrue(captured["wav_exists"])
        self.assertFalse(Path(captured["wav"]).exists())   # временный wav удалён
        self.assertEqual(captured["params"], (16000, 1, 2, 16000))
        self.assertEqual(Path(captured["cwd"]), exe.parent)

    def test_wcpp_transcribe_nonzero_exit_returns_empty(self):
        import numpy as np
        def fake_run(cmd, cwd=None, **kw):
            return mock.Mock(returncode=1, stdout=b"", stderr=b"failed to load model")
        with mock.patch.object(voice.subprocess, "run", fake_run):
            text = self.v._wcpp_transcribe(Path("C:/fake/whisper-cli.exe"), Path("C:/fake/m.bin"), np.zeros(1600, dtype=np.float32))
        self.assertEqual(text, "")


class CudaFallbackTests(unittest.TestCase):
    """faster-whisper не должен навсегда зависать на проверке CUDA."""

    def setUp(self):
        import types
        self.bus = FakeBus()
        self.v = VoiceListener(FakeCfg(voice_engine="faster-whisper", voice_model="small"), self.bus, FakeAgent())
        old_disabled = voice._FW_CUDA_DISABLED
        voice._FW_CUDA_DISABLED = ""
        self.addCleanup(setattr, voice, "_FW_CUDA_DISABLED", old_disabled)
        p = mock.patch.object(voice, "_beep", lambda seq: None)
        p.start()
        self.addCleanup(p.stop)
        self.calls = []
        calls = self.calls
        self.fw = types.ModuleType("faster_whisper")

        class FakeModel:
            def __init__(self, *a, **kw):
                calls.append((a, kw))

        self.fw.WhisperModel = FakeModel
        p2 = mock.patch.dict(sys.modules, {"faster_whisper": self.fw})
        p2.start()
        self.addCleanup(p2.stop)

    def test_missing_cublas_goes_cpu_and_skips_cuda(self):
        with mock.patch.object(voice, "_cuda_runtime_missing", return_value="не найдены cublas64_12.dll"), \
             mock.patch.object(voice, "_probe_fw_cuda") as probe:
            model = self.v._load_fw_model(Path("C:/fake/small"))
        self.assertIsNotNone(model)
        probe.assert_not_called()
        self.assertEqual(len(self.calls), 1)
        _, kw = self.calls[0]
        self.assertEqual(kw["device"], "cpu")
        self.assertEqual(kw["compute_type"], "int8")
        self.assertTrue(kw["local_files_only"])
        self.assertTrue(any("GPU недоступна" in m for m in self.bus.log_msgs()))

    def test_failed_probe_caches_disable(self):
        import types
        ct = types.ModuleType("ctranslate2")
        ct.get_cuda_device_count = lambda: 1
        with mock.patch.dict(sys.modules, {"ctranslate2": ct}), \
             mock.patch.object(voice, "_cuda_runtime_missing", return_value=""), \
             mock.patch.object(voice, "_probe_fw_cuda", return_value=(None, "Library cublas64_12.dll is not found")) as probe:
            self.v._load_fw_model(Path("C:/fake/small"))
            self.assertEqual(probe.call_count, 1)
            self.assertIn("cublas64_12", voice._FW_CUDA_DISABLED)
            # второй раз CUDA уже не пробуем
            self.v._load_fw_model(Path("C:/fake/small"))
            self.assertEqual(probe.call_count, 1)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(kw["device"] == "cpu" and kw["compute_type"] == "int8" for _, kw in self.calls))

    def test_probe_timeout_returns_error(self):
        import threading
        import types
        gate = threading.Event()
        self.addCleanup(gate.set)
        fw = types.ModuleType("faster_whisper")

        class HangingModel:
            def __init__(self, *a, **kw):
                pass

            def transcribe(self, *a, **kw):
                gate.wait(5)
                return iter([]), None

        fw.WhisperModel = HangingModel
        with mock.patch.dict(sys.modules, {"faster_whisper": fw}):
            t0 = time.time()
            model, err = voice._probe_fw_cuda(Path("C:/fake/small"), timeout=0.3)
            dt = time.time() - t0
        self.assertIsNone(model)
        self.assertIn("не завершилась", err)
        self.assertLess(dt, 3.0)

    def test_wake_words_have_no_leading_spaces(self):
        st = self.v.status()
        self.assertEqual(st["wake_words"][0], "скай")
        self.assertTrue(all(w == w.strip() for w in st["wake_words"]))


class ZombieThreadTests(unittest.TestCase):
    """Старый (зависший) поток прослушивания не должен влиять на новый."""

    def setUp(self):
        self.v = VoiceListener(FakeCfg(), FakeBus(), FakeAgent())
        p = mock.patch.object(voice, "_beep", lambda seq: None)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        try:
            del self.v._tls.gen
        except AttributeError:
            pass
        self.v.stop()

    def test_stale_generation_cannot_change_state(self):
        self.v._state = "listening"
        self.v._gen = 5
        self.v._tls.gen = 4          # «старый» поток
        self.v._set_state("error", "boom")
        self.v._fail("boom")
        self.assertEqual(self.v.status()["state"], "listening")
        self.assertEqual(self.v.status()["error"], "")

    def test_in_thread_stop_ev_is_isolated(self):
        import threading
        seen = {}

        def worker():
            seen["before"] = self.v._stop_ev
            self.v._tls.stop_ev = threading.Event()
            seen["own"] = self.v._stop_ev
            seen["own"].set()
            seen["cur"] = self.v._cur_stop_ev

        t = threading.Thread(target=worker)
        t.start()
        t.join(2)
        self.assertIs(seen["before"], self.v._cur_stop_ev)
        self.assertIsNot(seen["own"], self.v._cur_stop_ev)
        self.assertFalse(self.v._cur_stop_ev.is_set())
        self.assertTrue(seen["own"].is_set())

    def test_stop_increments_generation(self):
        import threading
        t = threading.Thread(target=lambda: time.sleep(0.05), daemon=True)
        self.v._thread = t
        t.start()
        g1 = self.v._gen
        self.v.stop()
        self.assertEqual(self.v._gen, g1 + 1)
        self.assertTrue(self.v._cur_stop_ev.is_set())


class VoicePresetTests(unittest.TestCase):
    """«Скай, включи планерку» → запуск пресета без нейросети и без API-ключа."""

    PRESETS = [
        {"id": "planerka", "name": "Планерка", "aliases": ["планёрка", "актовый зал"],
         "description": "", "delay_ms": 0, "steps": ["wait 10"]},
        {"id": "screens", "name": "Показ экрана", "aliases": ["шаринг"], "steps": ["wait 10"]},
    ]

    def setUp(self):
        self.cfg = FakeCfg()
        self.bus = FakeBus()
        self.agent = FakeAgent()
        self.v = VoiceListener(self.cfg, self.bus, self.agent)
        for p in (
            mock.patch.object(voice, "_beep", lambda seq: None),
            mock.patch.object(voice, "load_presets", side_effect=lambda: [dict(x) for x in self.PRESETS]),
        ):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.v.stop()

    def test_voice_phrase_runs_preset(self):
        self.v._on_final("скай, включи планерку")
        self.assertEqual(self.agent.calls, [("start_preset", "planerka", False)])
        self.assertTrue(any("пресет «Планерка»" in m for m in self.bus.log_msgs()))
        self.assertEqual(self.v.status()["state"], "listening")

    def test_voice_alias_runs_preset(self):
        self.v._on_final("скай актовый зал")
        self.assertEqual(self.agent.calls, [("start_preset", "planerka", False)])

    def test_voice_preset_without_api_key(self):
        self.cfg.data["api_key"] = ""
        self.v._on_final("скай запусти планёрку")
        self.assertEqual(self.agent.calls, [("start_preset", "planerka", False)])

    def test_voice_no_preset_falls_back_to_agent(self):
        self.v._on_final("скай открой блокнот")
        self.assertEqual(self.agent.calls, [("start", "Открой блокнот", False)])

    def test_voice_no_preset_requires_api_key(self):
        self.cfg.data["api_key"] = ""
        self.v._on_final("скай открой блокнот")
        self.assertEqual(self.agent.calls, [])
        self.assertTrue(any("API-ключ не задан" in m for m in self.bus.log_msgs()))

    def test_voice_preset_start_error_logged(self):
        def boom(preset, dry_run=False):
            raise RuntimeError("Агент уже работает — сначала остановите текущий запуск")
        self.agent.start_preset = boom
        self.v._on_final("скай включи планерку")
        self.assertTrue(any("не удалось запустить пресет" in m for m in self.bus.log_msgs()))
        self.assertEqual(self.v.status()["state"], "listening")

    def test_voice_preset_uses_real_storage(self):
        # с настоящим load_presets и временным SKY_HOME
        import os, tempfile
        from sky import presets as presets_mod
        with tempfile.TemporaryDirectory(prefix="sky-voice-") as tmp:
            old = os.environ.get("SKY_HOME")
            os.environ["SKY_HOME"] = tmp
            try:
                presets_mod.save_preset({"name": "Планерка", "aliases": ["планерка"], "steps": ["wait 10"]})
                with mock.patch.object(voice, "load_presets", side_effect=presets_mod.load_presets):
                    self.v._on_final("скай включи планерку")
                self.assertEqual(self.agent.calls[0][0], "start_preset")
            finally:
                if old is None:
                    os.environ.pop("SKY_HOME", None)
                else:
                    os.environ["SKY_HOME"] = old


class TinyAsrTests(unittest.TestCase):
    """Движок tinyasr: каталог, пути, скачивание с SHA-256 и потоковый цикл."""

    def _make_fake_module(self):
        import types

        mod = types.ModuleType("tinyasr")

        class Partial:
            def __init__(self, open=(), tail=()):
                self.open = tuple(open)
                self.tail = tuple(tail)

        class Commit:
            def __init__(self, words=()):
                self.words = tuple(words)

        class Language:
            def __init__(self, code):
                self.code = code

        class StreamLimitError(Exception):
            pass

        mod.Partial = Partial
        mod.Commit = Commit
        mod.Language = Language
        mod.StreamLimitError = StreamLimitError
        return mod

    def test_tinyasr_ready_and_model_paths(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "tinyasr"
            with mock.patch.object(voice, "models_root", lambda: Path(td)):
                self.assertEqual(voice.tinyasr_root(), root)
                self.assertEqual(voice.tinyasr_model_path("en-ru-uk"), root / "en-ru-uk.tzf.gz")
                self.assertEqual(voice.tinyasr_vad_path(), root / voice.TINYASR_VAD_FILE)
                self.assertFalse(voice.tinyasr_ready("en-ru-uk"))
                self.assertFalse(voice.engine_model_ready("tinyasr", "en-ru-uk"))
                root.mkdir(parents=True)
                voice.tinyasr_model_path("en-ru-uk").write_bytes(b"m")
                self.assertFalse(voice.tinyasr_ready("en-ru-uk"))   # нет VAD
                voice.tinyasr_vad_path().write_bytes(b"v")
                self.assertTrue(voice.tinyasr_ready("en-ru-uk"))
                self.assertTrue(voice.engine_model_ready("tinyasr", "en-ru-uk"))
                self.assertFalse(voice.engine_model_ready("tinyasr", "ar"))

    def test_tinyasr_models_have_sha256(self):
        for mid, info in voice.TINYASR_MODELS.items():
            self.assertEqual(len(info.get("sha256", "")), 64, mid)
            self.assertTrue(info.get("label"), mid)
            self.assertGreater(info.get("size_mb", 0), 0, mid)
        self.assertIn(voice.ENGINE_TINYASR, voice._ENGINE_MODELS)

    def test_ensure_tinyasr_model_downloads_with_sha256(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "tinyasr"
            model = root / "en-ru-uk.tzf.gz"
            vad = root / voice.TINYASR_VAD_FILE
            sha_model = hashlib.sha256(b"model-bytes").hexdigest()
            sha_vad = hashlib.sha256(b"vad-bytes").hexdigest()
            calls = []

            def fake_download(url, dest, stop_ev, on_progress=None):
                calls.append(url)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"model-bytes" if dest == model else b"vad-bytes")
                return True

            with mock.patch.object(voice, "models_root", lambda: Path(td)), \
                    mock.patch.dict(voice.TINYASR_MODELS["en-ru-uk"], {"sha256": sha_model}), \
                    mock.patch.object(voice, "TINYASR_VAD_SHA256", sha_vad), \
                    mock.patch.object(voice, "_download_file", side_effect=fake_download):
                v = VoiceListener(FakeCfg(), FakeBus(), FakeAgent())
                p = v._ensure_tinyasr_model("en-ru-uk")
                self.assertEqual(p, model)
                self.assertTrue(voice.tinyasr_ready("en-ru-uk"))
                self.assertEqual(len(calls), 2)
                # повторный вызов ничего не качает
                calls.clear()
                self.assertEqual(v._ensure_tinyasr_model("en-ru-uk"), model)
                self.assertEqual(calls, [])

    def test_ensure_tinyasr_model_rejects_bad_sha256(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            def fake_download(url, dest, stop_ev, on_progress=None):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"corrupted")
                return True

            with mock.patch.object(voice, "models_root", lambda: Path(td)), \
                    mock.patch.object(voice, "TINYASR_VAD_SHA256", "0" * 64), \
                    mock.patch.object(voice, "_download_file", side_effect=fake_download):
                v = VoiceListener(FakeCfg(), FakeBus(), FakeAgent())
                self.assertIsNone(v._ensure_tinyasr_model("en-ru-uk"))
                self.assertFalse((root / "tinyasr" / "en-ru-uk.tzf.gz").exists())
                self.assertIn("контрольная сумма", v.status()["error"])
    def test_loop_tinyasr_commits_partials_and_flushes(self):
        import types
        fake = self._make_fake_module()

        class Word:
            def __init__(self, text, join=False):
                self.text = text
                self.join = join
                self.start = 0.0
                self.end = 0.0

        counter = {"n": 0}

        class FakeStream:
            def __init__(self):
                self.closed = False
                self.finished = False

            def push(self, pcm):
                counter["n"] += 1
                n = counter["n"]
                if n == 1:
                    return (fake.Partial((Word("Скай,"), Word("введи")), ()),)
                if n == 2:
                    return (fake.Commit((Word("Скай,"), Word("введи"))),)
                if n == 3:
                    return (fake.Partial((Word("пинкод"),), ()),)
                if n == 4:
                    return (fake.Commit((Word("пинкод"), Word("2103."))), fake.Partial((), ()))
                if n == 5:
                    raise fake.StreamLimitError("limit")
                if n == 6:
                    return (fake.Partial((), (Word("пока"),)),)
                return ()

            def finish(self):
                self.finished = True
                return (fake.Commit((Word("пока"), Word("друзья."))),)

            def close(self):
                self.closed = True

        streams = []
        langs = []

        class FakeModel:
            languages = ("en", "ru", "uk")

            def stream(self, language=None):
                langs.append(language)
                s = FakeStream()
                streams.append(s)
                return s

        v = VoiceListener(FakeCfg(), FakeBus(), FakeAgent())
        finals = []
        partials = []
        v._on_final = lambda t: finals.append(t)
        v._on_partial = lambda p: partials.append(p)

        chunks = [b"\x00\x00" * 1600] * 10
        ev = v._cur_stop_ev

        def read_chunk(timeout=0.2):
            if chunks:
                return chunks.pop(0)
            ev.set()
            return None

        v._read_chunk = read_chunk
        with mock.patch.dict(sys.modules, {"tinyasr": fake}):
            v._loop_tinyasr(16000, FakeModel())

        self.assertTrue(all(l == "ru" for l in langs))
        self.assertEqual(len(streams), 2)              # пересоздан после StreamLimitError
        self.assertTrue(streams[0].closed)
        self.assertTrue(streams[1].closed)             # закрыт в finally
        self.assertEqual(finals, ["скай введи пинкод 2103", "пока друзья"])
        self.assertIn("Скай, введи", partials[0])
        self.assertIn("пинкод", " ".join(partials))


if __name__ == "__main__":
    unittest.main()
