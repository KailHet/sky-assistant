# -*- coding: utf-8 -*-
"""Интеграционные тесты агента без сети и без реального управления мышью.

Подменяются: providers.stream_chat / providers.find_model, screen.capture,
screen.win и inp(). Настройки и логи пишутся во временный SKY_HOME.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402

import sky.agent as agent_mod  # noqa: E402
from sky import providers, screen  # noqa: E402
from sky.agent import AgentController  # noqa: E402
from sky.bus import Bus  # noqa: E402
from sky.config import Config  # noqa: E402


def make_shot(color=(40, 90, 160), size=(640, 360)) -> screen.Shot:
    full = Image.new("RGB", size, color)
    img = screen.downscale(full, 1400)
    jpeg = screen.to_jpeg(img, 78)
    return screen.Shot(img=img, jpeg=jpeg, full=full, rect=(0, 0, size[0], size[1]), ts=time.time())


class FakeWin:
    def __init__(self, cursor=(123, 45)):
        self._cursor = cursor

    def cursor_pos(self):
        return self._cursor

    def active_window(self):
        return {"title": "Test window", "exe": "test.exe", "pid": 1}


class FakeInput:
    def __init__(self):
        self.calls = []

    def state(self):
        return {"keys": [], "mouse": []}

    def release_all(self):
        self.calls.append(("release_all",))

    def __getattr__(self, name):
        def boom(*a, **kw):
            raise AssertionError(f"dry-run не должен вызывать inp().{name}")
        return boom


class RecordingInput(FakeInput):
    """Ввод, который записывает реальные вызовы (координаты в пикселях рабочего стола)."""

    def __init__(self):
        super().__init__()
        self.ops = []

    def move_to(self, x, y, settle=0.02):
        self.ops.append(("move_to", x, y))

    def click(self, x, y, button="left", count=1):
        self.ops.append(("click", x, y, button, count))

    def drag(self, x1, y1, x2, y2, button="left", steps=18):
        self.ops.append(("drag", x1, y1, x2, y2))

    def scroll(self, x, y, dx, dy):
        self.ops.append(("scroll", x, y, dx, dy))


def wait_until(pred, timeout=15.0, what="условие"):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(0.02)
    raise AssertionError(f"Не дождались: {what}")


class AgentTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sky-test-")
        self._old_home = os.environ.get("SKY_HOME")
        os.environ["SKY_HOME"] = self.tmp.name
        self.cfg = Config(Path(self.tmp.name) / "config.json")
        self.cfg.update({
            "api_key": "sk-test-0123456789",
            "model": "~openai/gpt-latest",
            "settle_ms": 0,
            "max_turns": 6,
            "max_actions_per_turn": 8,
            "history_turns": 4,
        })
        self.bus = Bus()
        self.agent = AgentController(self.cfg, self.bus)
        self.events: list[dict] = []
        q = self.bus.subscribe()
        self._q = q

        self.fake_inp = FakeInput()
        self.script: list = []          # очередь ответов модели (строки или callable)
        self.calls: list[dict] = []     # payload'ы, ушедшие в «модель»
        self.model_info = {
            "supports_temperature": False,
            "price_prompt": 0.0001,
            "price_completion": 0.0002,
        }
        self.shot_color = (40, 90, 160)
        self.usage_seq = [(1000, 100, 0), (500, 50, 0)]
        self.monitors = [{
            "index": 1, "left": 0, "top": 0, "width": 640, "height": 360,
            "work": (0, 0, 640, 360), "primary": True, "device": "TEST1",
        }]
        self.cursor = (123, 45)

        patches = [
            mock.patch.object(agent_mod, "inp", lambda: self.fake_inp),
            mock.patch.object(agent_mod, "run_command", side_effect=AssertionError("run_command не должен вызываться")),
            mock.patch.object(screen, "win", lambda: FakeWin(self.cursor)),
            mock.patch.object(screen, "capture", self._fake_capture),
            mock.patch.object(screen, "list_monitors", lambda: [dict(m) for m in self.monitors]),
            mock.patch.object(providers, "find_model", self._fake_find_model),
            mock.patch.object(providers, "stream_chat", self._fake_stream),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        try:
            if self.agent.is_active():
                self.agent.stop()
                self.agent._thread and self.agent._thread.join(timeout=5)
        finally:
            self.bus.unsubscribe(self._q)
            if self._old_home is None:
                os.environ.pop("SKY_HOME", None)
            else:
                os.environ["SKY_HOME"] = self._old_home
            self.tmp.cleanup()

    # ---- подмены --------------------------------------------------------
    def _fake_capture(self, max_side=1400, quality=78, rect=None):
        return make_shot(self.shot_color)

    def _fake_find_model(self, base_url, model_id, api_key=""):
        return dict(self.model_info) if self.model_info else None

    def _fake_stream(self, base_url, api_key, payload, *, timeout=120, stop_event=None, holder=None):
        self.calls.append(json.loads(json.dumps(payload)))
        idx = len(self.calls) - 1
        item = self.script[idx] if idx < len(self.script) else 'done "script exhausted"'
        if callable(item):
            item = item(payload)
        reasoning, content = item if isinstance(item, tuple) else ("", item)
        pt, ct, cached = self.usage_seq[min(idx, len(self.usage_seq) - 1)]
        for i in range(0, len(reasoning), 7):
            yield {"type": "reasoning", "text": reasoning[i:i + 7]}
        for i in range(0, len(content), 9):
            yield {"type": "content", "text": content[i:i + 9]}
        usage = {"prompt_tokens": pt, "completion_tokens": ct}
        if cached:
            usage["prompt_tokens_details"] = {"cached_tokens": cached}
        yield {"type": "usage", "usage": usage}
        yield {"type": "done"}

    # ---- помощники ------------------------------------------------------
    def run_task(self, task="тест", dry_run=True):
        res = self.agent.start(task, dry_run=dry_run)
        run_id = res["run_id"]
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение агента")
        run_dir = Path(self.tmp.name) / "runs" / run_id
        return run_id, run_dir

    def timeline(self, kind=None):
        return [e for e in self.agent.snapshot()["state"]["timeline"] if kind is None or e.get("kind") == kind]


class DryRunTests(AgentTestBase):
    def test_full_dry_run_flow(self):
        self.script = [
            'note "Сначала посмотрю на экран"\n'
            'move 10 20\n'
            'click 30 40 right\n'
            'type "привет"\n'
            'wait 100\n'
            'say "Привет, пользователь!"\n'
            'inspect 10 10 100 60\n',
            'done "Всё готово"',
        ]
        run_id, run_dir = self.run_task("проверка", dry_run=True)
        st = self.agent.snapshot()["state"]

        self.assertEqual(st["status"], "done")
        self.assertEqual(st["result"], {"ok": True, "text": "Всё готово"})
        self.assertEqual(st["turn"], 2)
        self.assertTrue(st["dry_run"])

        # ни одно действие не выполнено реально
        self.assertEqual([c for c in self.fake_inp.calls if c[0] != "release_all"], [])

        # лента событий
        actions = self.timeline("action")
        self.assertEqual([a["name"] for a in actions], ["move", "click", "type", "wait", "inspect"])
        self.assertTrue(all(a["status"] == "dry" for a in actions[:4]))
        # inspect — только чтение скриншота, поэтому работает и в dry-run
        self.assertEqual(actions[4]["status"], "ok")
        self.assertEqual(actions[1]["marker"]["button"], "right")
        self.assertIn("inspect-001.jpg", actions[4].get("image", ""))
        notes = self.timeline("note")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["text"], "Сначала посмотрю на экран")
        says = self.timeline("say")
        self.assertEqual(says[0]["text"], "Привет, пользователь!")
        done = self.timeline("done")
        self.assertEqual(done[0]["text"], "Всё готово")

        # запросы к модели
        self.assertEqual(len(self.calls), 2)
        p0 = self.calls[0]
        self.assertEqual(p0["model"], "~openai/gpt-latest")
        self.assertTrue(p0["stream"])
        self.assertNotIn("temperature", p0)       # модель не поддерживает temperature
        self.assertEqual(p0["stream_options"], {"include_usage": True})
        user0 = p0["messages"][-1]
        self.assertEqual(user0["role"], "user")
        self.assertEqual([c["type"] for c in user0["content"]], ["text", "image_url"])
        self.assertTrue(user0["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("проверка", user0["content"][0]["text"])
        self.assertIn("DRY RUN", user0["content"][0]["text"])

        # во втором запросе — ответ модели в истории, отчёт о выполнении и увеличенная вырезка
        p1 = self.calls[1]
        roles = [m["role"] for m in p1["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertIsInstance(p1["messages"][1]["content"], str)       # старый скриншот вырезан из истории
        self.assertIn("[previous screenshot omitted from history]", p1["messages"][1]["content"])
        self.assertIn("note", p1["messages"][2]["content"])
        user1 = p1["messages"][-1]
        types = [c["type"] for c in user1["content"]]
        self.assertEqual(types, ["text", "text", "image_url", "image_url"])
        self.assertIn("zoomed crop", user1["content"][1]["text"].lower())
        self.assertIn("x=10, y=10, w=100, h=60", user1["content"][1]["text"])
        ctx1 = user1["content"][0]["text"]
        self.assertIn("DRY RUN", ctx1)
        self.assertIn("did not change noticeably", ctx1)
        self.assertIn("moved pointer", ctx1)
        self.assertIn("Сначала посмотрю на экран", ctx1)   # заметки попадают в контекст

        # статистика и стоимость
        stats = st["stats"]
        self.assertEqual(stats["turns"], 2)
        self.assertEqual(stats["actions"], 5)
        self.assertEqual(stats["prompt_tokens"], 1500)
        self.assertEqual(stats["completion_tokens"], 150)
        self.assertTrue(stats["cost_known"])
        self.assertAlmostEqual(stats["cost"], 1500 * 0.0001 + 150 * 0.0002, places=9)

        # файлы запуска
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "done")
        self.assertEqual(summary["result"]["text"], "Всё готово")
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(summary["actions"], 5)
        self.assertTrue(summary["dry_run"])
        self.assertTrue((run_dir / "meta.json").exists())
        self.assertTrue((run_dir / "shots" / "shot-001.jpg").exists())
        self.assertTrue((run_dir / "shots" / "shot-002.jpg").exists())
        self.assertTrue((run_dir / "shots" / "inspect-001.jpg").exists())
        lines = (run_dir / "session.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertGreater(len(lines), 5)
        entries = [json.loads(x) for x in lines]
        self.assertTrue(all("seq" in e and "cat" in e and "msg" in e for e in entries))
        cats = {e["cat"] for e in entries}
        self.assertTrue({"agent", "model", "action", "system"} <= cats)

    def test_invalid_command_and_limit(self):
        self.cfg.update({"max_actions_per_turn": 2})
        self.script = [
            'jump 1 2\n'
            'move 1 1\n'
            'move 2 2\n'
            'move 3 3\n'
            'move 4 4\n',
            'done "хватит"',
        ]
        run_id, _ = self.run_task("лимит", dry_run=True)
        actions = self.timeline("action")
        self.assertEqual(actions[0]["name"], "jump")
        self.assertEqual(actions[0]["status"], "fail")
        self.assertIn("unknown command", actions[0]["detail"])
        self.assertEqual([a["name"] for a in actions[1:]], ["move", "move"])
        ctx1 = self.calls[1]["messages"][-1]["content"][0]["text"]
        self.assertIn("invalid command", ctx1)
        self.assertIn("Command limit", ctx1)
        self.assertEqual(self.agent.state["result"]["text"], "хватит")

    def test_screen_change_detected(self):
        self.script = ['click 5 5\n', 'done "ok"']
        orig = self._fake_capture

        def changing(max_side=1400, quality=78, rect=None):
            # после первого хода экран «меняется» (синий → почти белый: важен контраст по яркости)
            if len(self.calls) >= 1:
                self.shot_color = (245, 245, 245)
            return orig(max_side=max_side, quality=quality, rect=rect)

        with mock.patch.object(screen, "capture", changing):
            self.run_task("изменение", dry_run=True)
        # dry-run: _executed_any = False, но снимок всё равно сравнивается
        ctx1 = self.calls[1]["messages"][-1]["content"][0]["text"]
        self.assertIn("Screen after your commands: changed.", ctx1)


class InteractionTests(AgentTestBase):
    def test_ask_answer_reaches_next_turn(self):
        self.script = [
            'note "нужно имя"\nask "Как вас зовут?"\n',
            'done "Привет, Алиса"',
        ]
        self.agent.start("спросить имя", dry_run=True)
        wait_until(lambda: (self.agent.state.get("pending") or {}).get("kind") == "ask", what="вопрос ask")
        self.assertEqual(self.agent.state["status"], "waiting")
        self.assertEqual(self.agent.state["pending"]["text"], "Как вас зовут?")
        self.assertTrue(self.agent.answer("Алиса"))

        wait_until(lambda: not self.agent.is_active() and self.agent.state["status"] in ("done", "error", "stopped"),
                   what="завершение после ответа")
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done", st.get("error"))
        self.assertEqual(st["result"], {"ok": True, "text": "Привет, Алиса"})
        self.assertIsNone(st["pending"])

        asks = self.timeline("ask")
        self.assertEqual(asks[0]["status"], "answered")
        self.assertEqual(asks[0]["answer"], "Алиса")
        self.assertEqual(self.timeline("answer")[0]["text"], "Алиса")

        ctx1 = self.calls[1]["messages"][-1]["content"][0]["text"]
        self.assertIn("Как вас зовут?", ctx1)
        self.assertIn("Алиса", ctx1)
        self.assertIn('User answered your question "Как вас зовут?": Алиса', ctx1)

    def test_stop_while_waiting_for_answer(self):
        self.script = ['ask "Ждём?"\n']
        self.agent.start("остановка", dry_run=True)
        wait_until(lambda: (self.agent.state.get("pending") or {}).get("kind") == "ask", what="вопрос ask")
        self.assertTrue(self.agent.stop())
        wait_until(lambda: not self.agent.is_active(), what="остановка агента")
        st = self.agent.state
        self.assertEqual(st["status"], "stopped")
        self.assertIsNone(st["pending"])
        self.assertEqual(self.timeline("ask")[0]["status"], "cancelled")

    def test_stop_during_reasoning_does_not_stick_in_stopping(self):
        class SlowResp:
            def close(self):
                time.sleep(0.5)   # как настоящий close() у потока, застрявшего в readline()

        def slow_reasoning(base_url, api_key, payload, *, timeout=120, stop_event=None, holder=None):
            if holder is not None:
                holder["response"] = SlowResp()
            try:
                while not (stop_event is not None and stop_event.is_set()):
                    yield {"type": "reasoning", "text": "думаю... "}
                    time.sleep(0.02)
            finally:
                if holder is not None:
                    holder.pop("response", None)

        with mock.patch.object(providers, "stream_chat", slow_reasoning):
            self.agent.start("думай", dry_run=True)
            wait_until(lambda: "думаю" in str(self.agent.state.get("thoughts") or ""), what="размышления модели")
            t0 = time.time()
            self.assertTrue(self.agent.stop())
            self.assertLess(time.time() - t0, 0.4, "stop() не должен ждать close() ответа")
            wait_until(lambda: not self.agent.is_active(), what="остановка агента")
            time.sleep(0.6)   # даём «медленному» close() доработать
        st = self.agent.state
        self.assertEqual(st["status"], "stopped")
        self.assertIsNone(st.get("error"))
        self.assertFalse(self.agent.stop())

    def test_stop_during_sync_request(self):
        def no_stream(base_url, api_key, payload, *, timeout=120, stop_event=None, holder=None):
            raise providers.ProviderError("Неверный запрос (400)", status=400, detail="stream is not supported")
            yield  # pragma: no cover

        called = threading.Event()
        release = threading.Event()

        def blocking_chat_once(base_url, api_key, payload, *, timeout=180.0, holder=None):
            called.set()
            release.wait(5)
            return {"content": 'done "поздно"', "reasoning": "", "usage": {}}

        try:
            with mock.patch.object(providers, "stream_chat", no_stream), \
                 mock.patch.object(providers, "chat_once", blocking_chat_once):
                self.agent.start("обычный запрос", dry_run=True)
                wait_until(called.is_set, what="обычный запрос к модели")
                t0 = time.time()
                self.assertTrue(self.agent.stop())
                self.assertLess(time.time() - t0, 0.4)
                wait_until(lambda: not self.agent.is_active(), what="остановка агента")
            self.assertEqual(self.agent.state["status"], "stopped")
            self.assertIsNone(self.agent.state.get("error"))
        finally:
            release.set()

    def test_stop_after_finished_thread_is_noop(self):
        self.script = ['done "готово"']
        self.run_task("готово", dry_run=True)
        self.assertEqual(self.agent.state["status"], "done")
        self.assertFalse(self.agent.stop())
        self.assertEqual(self.agent.state["status"], "done")

    def test_run_requires_confirmation_and_denied_is_blocked(self):
        self.script = ['run "echo hi"\n', 'done "не стал выполнять"']
        self.agent.start("команда", dry_run=False)
        wait_until(lambda: (self.agent.state.get("pending") or {}).get("kind") == "confirm", what="запрос confirm")
        self.assertEqual(self.agent.state["status"], "waiting")
        self.assertIn("echo hi", self.agent.state["pending"]["text"])
        self.assertTrue(self.agent.confirm(False))
        wait_until(lambda: not self.agent.is_active() and self.agent.state["status"] in ("done", "error", "stopped"),
                   what="завершение после отказа")
        actions = self.timeline("action")
        self.assertEqual(actions[0]["name"], "run")
        self.assertEqual(actions[0]["status"], "blocked")
        ctx1 = self.calls[1]["messages"][-1]["content"][0]["text"]
        self.assertIn("User denied the shell command", ctx1)
        self.assertEqual(self.agent.state["status"], "done")

    def test_pause_and_resume(self):
        self.script = ['note "один"\nmove 1 1\n', 'done "готово"']
        self.agent.start("пауза", dry_run=True)
        wait_until(lambda: len(self.calls) >= 1, what="первый запрос")
        self.agent.pause()
        # агент либо уже успел закончить ход, либо стоит на паузе; в обоих случаях resume() возвращает управление
        self.agent.resume()
        wait_until(lambda: not self.agent.is_active() and self.agent.state["status"] in ("done", "error", "stopped"),
                   what="завершение после паузы")
        self.assertEqual(self.agent.state["status"], "done", self.agent.state.get("error"))
        self.assertEqual(self.agent.state["result"]["text"], "готово")

    def test_model_error_reported(self):
        def failing(base_url, api_key, payload, *, timeout=120, stop_event=None, holder=None):
            raise providers.ProviderError("Ключ отклонён (401)", status=401, detail="401 Unauthorized")
            yield  # pragma: no cover

        self.script = []
        with mock.patch.object(providers, "stream_chat", failing):
            run_id, run_dir = self.run_task("ошибка", dry_run=True)
        st = self.agent.state
        self.assertEqual(st["status"], "error")
        self.assertIn("401", st["error"])
        self.assertIsNone(st["result"])
        self.assertEqual(self.timeline("error")[0]["text"], st["error"])
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "error")
        self.assertIn("401", summary["error"])

    def test_stream_retry_without_stream_options(self):
        attempts = {"n": 0}

        def picky(base_url, api_key, payload, *, timeout=120, stop_event=None, holder=None):
            attempts["n"] += 1
            if "stream_options" in payload:
                raise providers.ProviderError("Неверный запрос (400)", status=400,
                                              detail="Unknown parameter: stream_options")
            yield {"type": "content", "text": 'done "ок после ретрая"'}
            yield {"type": "done"}

        with mock.patch.object(providers, "stream_chat", picky):
            run_id, _ = self.run_task("ретрай", dry_run=True)
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(self.agent.state["status"], "done")
        self.assertEqual(self.agent.state["result"]["text"], "ок после ретрая")


class MultiMonitorTests(AgentTestBase):
    """Два монитора 2560×1440: снимается один монитор, координаты — в пикселях его скриншота."""

    def setUp(self):
        super().setUp()
        self.monitors = [
            {"index": 1, "left": 0, "top": 0, "width": 2560, "height": 1440,
             "work": (0, 0, 2560, 1400), "primary": True, "device": "TEST1"},
            {"index": 2, "left": 2560, "top": 0, "width": 2560, "height": 1440,
             "work": (2560, 0, 5120, 1400), "primary": False, "device": "TEST2"},
        ]
        self.capture_rects = []
        for p in (
            mock.patch.object(screen, "capture", self._monitor_capture),
            mock.patch.object(screen, "pick_monitor", self._pick),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _monitor_capture(self, max_side=1400, quality=78, rect=None):
        self.capture_rects.append(rect)
        r = rect or (0, 0, 5120, 1440)
        full = Image.new("RGB", (r[2], r[3]), self.shot_color)
        img = screen.downscale(full, max_side)
        jpeg = screen.to_jpeg(img, quality)
        return screen.Shot(img=img, jpeg=jpeg, full=full, rect=r, ts=time.time())

    def _pick(self, pin=None, monitors=None):
        monitors = monitors or self.monitors
        if isinstance(pin, int):
            for m in monitors:
                if m["index"] == pin:
                    return m
        return monitors[0]

    @staticmethod
    def ctx_of(call: dict) -> str:
        return call["messages"][-1]["content"][0]["text"]

    def test_auto_shows_single_monitor_and_context_lists_monitors(self):
        self.script = ['note "смотрю"\n', 'done "ok"']
        self.run_task("монитор", dry_run=True)
        # снимается только монитор №1 (2560×1440), а не весь рабочий стол 5120×1440
        self.assertEqual(self.capture_rects[0], (0, 0, 2560, 1440))
        ctx = self.ctx_of(self.calls[0])
        self.assertIn("Screenshot: 1400x788 px", ctx)
        self.assertIn("monitor #1 of 2", ctx)
        self.assertIn("Monitors: #1 2560x1440 at (0,0) primary, shown now; #2 2560x1440 at (2560,0).", ctx)
        self.assertIn("Monitor selection: auto (follows active window)", ctx)
        # курсор переведён в пиксели скриншота: (123, 45) при масштабе 1400/2560 и 788/1440
        self.assertIn("Mouse pointer (screenshot px): 67, 25", ctx)

    def test_desktop_mode_captures_whole_desktop(self):
        self.cfg.update({"capture_mode": "desktop"})
        self.script = ['note "смотрю"\n', 'done "ok"']
        self.run_task("весь стол", dry_run=True)
        self.assertIsNone(self.capture_rects[0])
        ctx = self.ctx_of(self.calls[0])
        self.assertIn("Screenshot: 1400x394 px", ctx)
        self.assertIn("shows the whole desktop", ctx)
        self.assertNotIn("Monitors:", ctx)

    def test_click_is_translated_from_screenshot_px_to_desktop_px(self):
        rec = RecordingInput()
        with mock.patch.object(agent_mod, "inp", lambda: rec):
            self.script = ['click 100 200\n', 'done "ok"']
            self.run_task("клик", dry_run=False)
        self.assertEqual(len(rec.ops), 1)
        op = rec.ops[0]
        self.assertEqual(op[0], "click")
        exp_x = (100 + 0.5) * 2560 / 1400
        exp_y = (200 + 0.5) * 1440 / 788
        self.assertAlmostEqual(op[1], exp_x, delta=0.2)
        self.assertAlmostEqual(op[2], exp_y, delta=0.2)

    def test_out_of_screenshot_coordinates_are_rejected(self):
        rec = RecordingInput()
        with mock.patch.object(agent_mod, "inp", lambda: rec):
            self.script = ['click 1500 900\nmove -5 10\nclick 100 200\n', 'done "ок"']
            self.run_task("границы", dry_run=False)
        actions = self.timeline("action")
        self.assertEqual([a["status"] for a in actions], ["fail", "fail", "ok"])
        # ни «клик вне экрана», ни «move за край» не дошли до ввода — только валидный клик
        self.assertEqual([op[0] for op in rec.ops], ["click"])
        ctx1 = self.ctx_of(self.calls[1])
        self.assertIn("outside the screenshot (1400x788 px)", ctx1)
        self.assertIn("monitor #1 of 2", ctx1)
        self.assertIn("monitor N", ctx1)

    def test_monitor_command_switches_monitor_and_blocks_same_turn_clicks(self):
        rec = RecordingInput()
        with mock.patch.object(agent_mod, "inp", lambda: rec):
            self.script = ['monitor 2\nclick 100 200\n', 'click 100 200\ndone "ok"']
            self.run_task("переключение", dry_run=False)
        self.assertEqual(self.capture_rects[0], (0, 0, 2560, 1440))
        self.assertEqual(self.capture_rects[1], (2560, 0, 2560, 1440))
        actions = self.timeline("action")
        self.assertEqual([a["name"] for a in actions], ["monitor", "click", "click"])
        self.assertEqual([a["status"] for a in actions], ["ok", "fail", "ok"])
        # клик из того же хода после monitor не выполнен; клик из следующего хода ушёл на монитор №2
        self.assertEqual(len(rec.ops), 1)
        op = rec.ops[0]
        exp_x = 2560 + (100 + 0.5) * 2560 / 1400
        exp_y = (200 + 0.5) * 1440 / 788
        self.assertAlmostEqual(op[1], exp_x, delta=0.2)
        self.assertAlmostEqual(op[2], exp_y, delta=0.2)
        ctx1 = self.ctx_of(self.calls[1])
        self.assertIn("you have not seen the new one yet", ctx1)
        self.assertIn("Monitor selection: #2 (pinned)", ctx1)
        self.assertIn("monitor #2 of 2", ctx1)
        # курсор (123, 45) остался на мониторе №1 — в контексте помечен как невидимый
        self.assertIn("Mouse pointer: on another monitor", ctx1)
        self.assertIn("Monitor selection: monitor #2", ctx1)
        self.assertIn("The screenshot is now monitor #2", ctx1)

    def test_monitor_invalid_number_and_auto(self):
        rec = RecordingInput()
        self.script = ['monitor 9\n', 'monitor 2\n', 'monitor auto\n', 'done "ok"']
        with mock.patch.object(agent_mod, "inp", lambda: rec):
            self.run_task("мониторы", dry_run=False)
        actions = self.timeline("action")
        self.assertEqual([a["name"] for a in actions], ["monitor", "monitor", "monitor"])
        self.assertEqual([a["status"] for a in actions], ["fail", "ok", "ok"])
        ctx1 = self.ctx_of(self.calls[1])
        self.assertIn("only 2 monitor(s)", ctx1)
        ctx4 = self.ctx_of(self.calls[3])
        self.assertIn("Monitor selection: auto (follows the active window)", ctx4)
        self.assertIn("monitor #1 of 2", ctx4)
        self.assertIsNone(self.agent._monitor_pin)
        # последний снимок снова с монитора №1
        self.assertEqual(self.capture_rects[-1], (0, 0, 2560, 1440))


class TokenBudgetTests(AgentTestBase):
    """Защита от лишних inspect и компактный системный промпт."""

    @staticmethod
    def ctx_of(call: dict) -> str:
        return call["messages"][-1]["content"][0]["text"]

    def test_system_prompt_has_finish_early_and_is_compact(self):
        from sky.prompt import SYSTEM_PROMPT
        self.assertLessEqual(len(SYSTEM_PROMPT), 6500)
        self.assertIn("FINISH EARLY", SYSTEM_PROMPT)
        self.assertIn("Keep your thinking short", SYSTEM_PROMPT)
        self.assertIn("inspect` is expensive", SYSTEM_PROMPT)

    def test_inspect_only_turns_get_warnings(self):
        self.script = [
            "inspect 0 0 100 100\n",
            "inspect 0 0 100 100\n",
            "inspect 0 0 100 100\n",
            'done "ok"',
        ]
        self.run_task("зум", dry_run=True)
        # после 1-го хода — мягкое напоминание
        self.assertIn("You only zoomed in without acting", self.ctx_of(self.calls[1]))
        self.assertNotIn("zooming is not progress", self.ctx_of(self.calls[1]))
        # после 2-го и 3-го подряд — жёсткое предупреждение
        self.assertIn("zoomed in for 2 turns in a row", self.ctx_of(self.calls[2]))
        self.assertIn("zooming is not progress", self.ctx_of(self.calls[2]))
        self.assertIn("zoomed in for 3 turns in a row", self.ctx_of(self.calls[3]))
        self.assertEqual(self.agent._inspect_only_turns, 3)
        self.assertEqual(self.agent._inspect_total, 3)

    def test_real_action_resets_inspect_streak(self):
        self.script = [
            "inspect 0 0 100 100\n",
            "wait 10\ninspect 0 0 100 100\n",
            "inspect 0 0 100 100\n",
            'done "ok"',
        ]
        self.run_task("зум и действие", dry_run=True)
        # ход 2: было действие wait → серия сброшена, предупреждения нет
        self.assertNotIn("zoomed in", self.ctx_of(self.calls[2]))
        # ход 3: снова только inspect → мягкое напоминание (серия = 1)
        ctx3 = self.ctx_of(self.calls[3])
        self.assertIn("You only zoomed in without acting", ctx3)
        self.assertNotIn("zooming is not progress", ctx3)

    def test_zoom_budget_reminder_after_five_inspects(self):
        self.script = [
            "inspect 0 0 100 100\nwait 10\n",
            "inspect 0 0 100 100\nwait 10\n",
            "inspect 0 0 100 100\nwait 10\n",
            "inspect 0 0 100 100\nwait 10\n",
            "inspect 0 0 100 100\nwait 10\n",
            'done "ok"',
        ]
        self.run_task("бюджет зума", dry_run=True)
        self.assertNotIn("Zoom budget", self.ctx_of(self.calls[4]))
        ctx5 = self.ctx_of(self.calls[5])
        self.assertIn("Zoom budget: you already used 5 inspect calls", ctx5)
        self.assertEqual(self.agent._inspect_total, 5)

    def test_reasoning_mode_off_sends_reasoning_disabled(self):
        self.cfg.update({"reasoning_mode": "off"})
        self.script = ['note "x"\n', 'done "ok"']
        self.run_task("без размышлений", dry_run=True)
        self.assertEqual(self.calls[0].get("reasoning"), {"enabled": False})

    def test_reasoning_mode_auto_does_not_send_reasoning_param(self):
        self.script = ['note "x"\n', 'done "ok"']
        self.run_task("обычный режим", dry_run=True)
        self.assertNotIn("reasoning", self.calls[0])

    def test_config_sanitizes_reasoning_mode(self):
        self.assertEqual(self.cfg.update({"reasoning_mode": "off"}).get("reasoning_mode"), "off")
        self.assertEqual(self.cfg.update({"reasoning_mode": "weird"}).get("reasoning_mode"), "auto")


class HistoryTrimTests(AgentTestBase):
    def test_trim_messages_replaces_old_screenshots(self):
        self.cfg.update({"history_turns": 2})
        shot = make_shot()
        img = {"type": "image_url", "image_url": {"url": shot.data_url}}
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "dropped ctx"}, img]},
            {"role": "assistant", "content": "first answer"},
            {"role": "user", "content": [{"type": "text", "text": "old ctx"}, img]},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": [{"type": "text", "text": "newest ctx"}, img]},
        ]
        out = self.agent._trim_messages(msgs)
        # system + последние 4 сообщения (2 хода); первый ход целиком отброшен
        self.assertEqual(out[0]["role"], "system")
        self.assertEqual(len(out), 5)
        self.assertEqual(out[1]["content"], "first answer")
        # у старой пользовательской реплики картинка вырезается
        old_user = out[2]
        self.assertIsInstance(old_user["content"], str)
        self.assertIn("old ctx", old_user["content"])
        self.assertIn("[previous screenshot omitted from history]", old_user["content"])
        self.assertNotIn("data:image", old_user["content"])
        self.assertEqual(out[3]["content"], "old answer")
        # последняя реплика остаётся с картинкой
        last_user = out[4]
        self.assertIsInstance(last_user["content"], list)
        self.assertEqual(last_user["content"][0]["text"], "newest ctx")
        self.assertEqual(last_user["content"][1]["type"], "image_url")

        # очень длинный ответ ассистента обрезается
        long_msgs = [
            {"role": "system", "content": "sys"},
            {"role": "assistant", "content": "x" * 7000},
            {"role": "user", "content": [{"type": "text", "text": "go"}]},
        ]
        out3 = self.agent._trim_messages(long_msgs)
        self.assertLessEqual(len(out3[1]["content"]), 6000 + 40)
        self.assertTrue(out3[1]["content"].endswith("...(truncated)"))


class FeatureTests(AgentTestBase):
    """Fallback моделей, планировщик, вопросы с вариантами, TTS."""

    @staticmethod
    def ctx_of(call: dict) -> str:
        return call["messages"][-1]["content"][0]["text"]

    @staticmethod
    def raise_error(status: int, message: str = "boom"):
        def fn(_payload):
            raise providers.ProviderError(message, status=status)
        return fn

    # ---- fallback цепочка ------------------------------------------------
    def test_fallback_switches_model_on_error(self):
        self.cfg.update({"fallback_models": "~openai/backup1, ~openai/backup2"})
        self.script = [
            self.raise_error(404, "model not found"),
            'done "готово"',
        ]
        rid, run_dir = self.run_task("задача", dry_run=True)
        self.assertEqual(self.agent.snapshot()["state"]["status"], "done")
        self.assertEqual([c["model"] for c in self.calls], ["~openai/gpt-latest", "~openai/backup1"])
        self.assertEqual(self.agent._active_model, "~openai/backup1")
        self.assertEqual(self.agent.snapshot()["state"].get("model"), "~openai/backup1")
        notes = [e.get("text", "") for e in self.timeline("info")]
        self.assertTrue(any("backup1" in n for n in notes), notes)
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["model"], "~openai/backup1")
        self.assertEqual(summary["status"], "done")

    def test_fallback_is_sticky_within_run(self):
        self.cfg.update({"fallback_models": ["~openai/backup1", "~openai/backup2"]})
        self.script = [
            self.raise_error(404, "primary down"),
            'note "думаю"\n',
            'done "готово"',
        ]
        self.run_task("длинная задача", dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        # после переключения на запасную модель следующие ходы идут через неё
        self.assertEqual([c["model"] for c in self.calls], [
            "~openai/gpt-latest", "~openai/backup1", "~openai/backup1",
        ])
        self.assertEqual(self.agent._model_chain(), ["~openai/backup1", "~openai/gpt-latest", "~openai/backup2"])

    def test_fallback_tries_all_models_then_fails(self):
        self.cfg.update({"fallback_models": "~openai/backup1"})
        self.script = [
            self.raise_error(404, "primary down"),
            self.raise_error(404, "backup down"),
        ]
        self.run_task("задача", dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "error")
        self.assertEqual([c["model"] for c in self.calls], ["~openai/gpt-latest", "~openai/backup1"])
        self.assertIn("backup down", st.get("error") or "")

    def test_fallback_does_not_switch_on_auth_error(self):
        self.cfg.update({"fallback_models": "~openai/backup1"})
        self.script = [self.raise_error(401, "bad key")]
        self.run_task("задача", dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "error")
        self.assertEqual([c["model"] for c in self.calls], ["~openai/gpt-latest"])
        self.assertEqual(self.agent._active_model, "~openai/gpt-latest")

    # ---- планировщик -----------------------------------------------------
    def test_planner_builds_plan_and_passes_to_executor(self):
        self.cfg.update({"planner_enabled": True, "planner_model": "~openai/planner"})
        planner_calls = []

        def fake_chat_once(base, key, payload, timeout=60, holder=None):
            planner_calls.append(json.loads(json.dumps(payload)))
            return {"content": "1. Open the window\n2. Click OK", "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

        self.script = ['note "работаю"\n', 'done "готово"']
        with mock.patch.object(providers, "chat_once", side_effect=fake_chat_once):
            self.run_task("открой окно", dry_run=True)
        self.assertEqual(len(planner_calls), 1)
        pl = planner_calls[0]
        self.assertEqual(pl["model"], "~openai/planner")
        self.assertFalse(pl["stream"])
        self.assertEqual(pl["messages"][0]["role"], "system")
        self.assertEqual(pl["messages"][0]["content"], agent_mod.PLANNER_PROMPT)
        self.assertEqual(pl["messages"][1]["content"], "открой окно")
        # план попал в контекст исполнителя
        ctx1 = self.ctx_of(self.calls[0])
        self.assertIn("Plan (follow it", ctx1)
        self.assertIn("Open the window", ctx1)
        self.assertIn("Click OK", ctx1)
        self.assertEqual(self.agent._plan, "1. Open the window\n2. Click OK")
        plans = self.timeline("plan")
        self.assertEqual(len(plans), 1)
        self.assertIn("Open the window", plans[0].get("text") or "")
        self.assertIn("Click OK", plans[0].get("text") or "")
        self.assertEqual(plans[0].get("model"), "~openai/planner")

    def test_planner_disabled_makes_no_extra_call(self):
        planner_calls = []
        with mock.patch.object(providers, "chat_once", side_effect=lambda *a, **k: planner_calls.append(a) or {}):
            self.script = ['done "готово"']
            self.run_task("задача", dry_run=True)
        self.assertEqual(planner_calls, [])
        self.assertEqual(self.agent._plan, "")
        self.assertNotIn("Plan (follow it", self.ctx_of(self.calls[0]))

    def test_planner_failure_does_not_break_task(self):
        self.cfg.update({"planner_enabled": True})
        self.script = ['done "готово"']
        with mock.patch.object(providers, "chat_once",
                               side_effect=providers.ProviderError("planner down", status=500)):
            self.run_task("задача", dry_run=True)
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "done")
        self.assertEqual(self.agent._plan, "")
        self.assertNotIn("Plan (follow it", self.ctx_of(self.calls[0]))
        self.assertEqual(self.agent.snapshot()["state"]["status"], "done")

    # ---- вопросы с вариантами -------------------------------------------
    def test_ask_with_options_and_answer(self):
        self.script = [
            'ask "Какой файл удалить?" [report.txt | notes.txt | photo.jpg]',
            'done "Удалён notes.txt"',
        ]
        res = self.agent.start("удали файл", dry_run=True)
        wait_until(lambda: self.agent.pending() is not None, what="вопрос агенту")
        p = self.agent.pending()
        self.assertEqual(p["kind"], "ask")
        self.assertEqual(p["text"], "Какой файл удалить?")
        self.assertEqual(p["options"], ["report.txt", "notes.txt", "photo.jpg"])
        st = self.agent.snapshot()["state"]
        self.assertEqual(st["status"], "waiting")
        self.assertEqual(st["pending"]["options"], ["report.txt", "notes.txt", "photo.jpg"])
        # неверные вызовы, пока висит ask
        with self.assertRaises(ValueError):
            self.agent.answer("   ")
        with self.assertRaises(RuntimeError):
            self.agent.confirm(True)
        self.agent.answer("notes.txt")
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение агента")
        self.assertEqual(self.agent.snapshot()["state"]["status"], "done")
        self.assertIsNone(self.agent.pending())
        # ответ попал в контекст второго хода
        self.assertEqual(len(self.calls), 2)
        ctx2 = self.ctx_of(self.calls[1])
        self.assertIn("User answered your question", ctx2)
        self.assertIn("notes.txt", ctx2)
        asks = self.timeline("ask")
        self.assertEqual(len(asks), 1)
        self.assertEqual(asks[0]["options"], ["report.txt", "notes.txt", "photo.jpg"])
        self.assertEqual(asks[0]["status"], "answered")
        self.assertEqual(asks[0]["answer"], "notes.txt")
        self.assertEqual([e["text"] for e in self.timeline("answer")], ["notes.txt"])

    def test_ask_without_options(self):
        self.script = ['ask "Как назвать файл?"', 'done "Готово"']
        self.agent.start("создай файл", dry_run=True)
        wait_until(lambda: self.agent.pending() is not None, what="вопрос агенту")
        p = self.agent.pending()
        self.assertEqual(p["kind"], "ask")
        self.assertEqual(p["options"], [])
        self.agent.answer("отчёт 2026")
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение агента")
        self.assertIn("отчёт 2026", self.ctx_of(self.calls[1]))
        self.assertEqual(self.timeline("ask")[0].get("options"), [])

    def test_confirm_yes_and_no(self):
        for allow, expect in ((False, "User denied"), (True, "User confirmed")):
            self.agent._active_model = str(self.cfg.get("model"))
            self.calls.clear()
            self.script = ['confirm "Точно удалить файл?"', 'done "Готово"']
            self.agent.start("удали файл", dry_run=True)
            wait_until(lambda: self.agent.pending() is not None, what="подтверждение")
            p = self.agent.pending()
            self.assertEqual(p["kind"], "confirm")
            self.assertEqual(p["options"], [])
            with self.assertRaises(RuntimeError):
                self.agent.answer("да")
            self.agent.confirm(allow)
            wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                       what="завершение агента")
            self.assertIn(expect, self.ctx_of(self.calls[1]))
            conf = self.timeline("confirm")
            self.assertEqual(conf[-1]["status"], "allowed" if allow else "denied")

    def test_answer_and_confirm_without_pending_raise(self):
        with self.assertRaises(RuntimeError):
            self.agent.answer("да")
        with self.assertRaises(RuntimeError):
            self.agent.confirm(True)
        with self.assertRaises(ValueError):
            self.agent.answer("")

    # ---- TTS -------------------------------------------------------------
    def test_tts_speaks_say_done_and_ask_options(self):
        class FakeSpeaker:
            def __init__(self):
                self.spoken = []

            def enabled(self):
                return True

            def speak(self, text):
                self.spoken.append(text)
                return True

            def shutdown(self):
                pass

        speaker = FakeSpeaker()
        self.agent._speaker = speaker
        self.script = ['say "Привет, пользователь"\n', 'done "Всё готово"']
        self.run_task("скажи привет", dry_run=True)
        self.assertEqual(speaker.spoken, ["Привет, пользователь", "Всё готово"])

    def test_tts_speaks_ask_and_options(self):
        class FakeSpeaker:
            def __init__(self):
                self.spoken = []

            def enabled(self):
                return True

            def speak(self, text):
                self.spoken.append(text)
                return True

            def shutdown(self):
                pass

        speaker = FakeSpeaker()
        self.agent._speaker = speaker
        self.script = ['ask "Какой файл удалить?" [a.txt|b.txt]', 'done "ок"']
        self.agent.start("удали", dry_run=True)
        wait_until(lambda: self.agent.pending() is not None, what="вопрос")
        self.agent.answer("b.txt")
        wait_until(lambda: not self.agent.is_active() and self.agent.state.get("status") in ("done", "stopped", "error"),
                   what="завершение агента")
        self.assertTrue(speaker.spoken)
        spoken = speaker.spoken[0]
        self.assertIn("Какой файл удалить?", spoken)
        self.assertIn("1. a.txt", spoken)
        self.assertIn("2. b.txt", spoken)

    def test_tts_disabled_does_not_speak(self):
        class FakeSpeaker:
            def __init__(self):
                self.spoken = []

            def enabled(self):
                return False

            def speak(self, text):
                self.spoken.append(text)
                return True

            def shutdown(self):
                pass

        speaker = FakeSpeaker()
        self.agent._speaker = speaker
        self.script = ['say "Привет"\n', 'done "Готово"']
        self.run_task("задача", dry_run=True)
        self.assertEqual(speaker.spoken, [])


if __name__ == "__main__":
    unittest.main()
