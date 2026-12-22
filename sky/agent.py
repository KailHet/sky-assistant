# -*- coding: utf-8 -*-
"""Агент Sky: цикл «скриншот → модель → команды → выполнение → скриншот»."""

from __future__ import annotations

import copy
import json
import os
import queue
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import i18n, presets, providers, screen, tts
from .bus import Bus, RunLog
from .commands import Command, describe, kind_of, marker_of, parse_line, short
from .config import Config, app_dir
from .input_win import inp, open_target, run_command
from .prompt import SYSTEM_PROMPT, build_context

MOUSE_CMDS = {"move", "click", "double", "drag", "scroll"}
KEY_CMDS = {"type", "press", "hold", "release"}
ACTION_CMDS = MOUSE_CMDS | KEY_CMDS | {"wait", "inspect", "clip", "open", "run", "monitor"}

PLANNER_PROMPT = (
    "You are the planner for Sky, an AI agent that controls a Windows computer with mouse and keyboard commands. "
    "Given the user's task, write a short, concrete step-by-step plan for the executor: 3 to 7 numbered steps, "
    "one per line, naming windows, buttons and the order of actions. Write the plan in the language of the task. "
    "Output only the plan, no introduction or extra commentary. If the task is simple, one step is enough."
)


def _clamp_px(v: float, hi: int) -> int:
    return max(0, min(int(hi) - 1, int(round(v))))


def _scale_step_line(line: str, sx: float, sy: float, max_w: int, max_h: int) -> str:
    """Пересчитать координаты шага пресета из сетки записи (shot_size) в текущую сетку скриншота."""
    cmd = parse_line(line)
    if cmd is None or cmd.error:
        return line
    n, a = cmd.name, cmd.args

    def X(v) -> int:
        return _clamp_px(float(v) * sx, max_w)

    def Y(v) -> int:
        return _clamp_px(float(v) * sy, max_h)

    if n == "move":
        return f"move {X(a['x'])} {Y(a['y'])}"
    if n == "click":
        s = f"click {X(a['x'])} {Y(a['y'])}"
        if str(a.get("button") or "left") != "left":
            s += f" {a['button']}"
        if int(a.get("count") or 1) > 1:
            s += f" {a['count']}"
        return s
    if n == "double":
        return f"double {X(a['x'])} {Y(a['y'])}"
    if n == "drag":
        return f"drag {X(a['x1'])} {Y(a['y1'])} {X(a['x2'])} {Y(a['y2'])}"
    if n == "scroll":
        return f"scroll {X(a['x'])} {Y(a['y'])} {int(a['dx'])} {int(a['dy'])}"
    if n == "inspect":
        x, y = X(a['x']), Y(a['y'])
        w = max(1, min(max_w - x, int(round(float(a['w']) * sx))))
        h = max(1, min(max_h - y, int(round(float(a['h']) * sy))))
        return f"inspect {x} {y} {w} {h}"
    return line


def runs_dir() -> Path:
    p = app_dir() / "runs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _usage_numbers(usage: dict | None) -> tuple[int, int, int]:
    """(prompt_tokens, completion_tokens, cached_tokens) из ответа провайдера."""
    if not isinstance(usage, dict):
        return 0, 0, 0
    pt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    ct = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    cached = 0
    det = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
    if isinstance(det, dict):
        cached = int(det.get("cached_tokens") or 0)
    return pt, ct, cached


class AgentController:
    def __init__(self, cfg: Config, bus: Bus) -> None:
        self.cfg = cfg
        self.bus = bus
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._pending: dict | None = None
        self._holder: dict | None = None
        self._log: RunLog | None = None
        self._run_dir: Path | None = None
        self._run_id: str | None = None
        self._tl_id = 0
        self.timeline: list[dict] = []
        self._shot: screen.Shot | None = None
        self._shot_n = 0
        self._monitor_pin: int | None = None
        self._preset_monitor: int | None = None
        self._monitors_visited: set[int] = set()
        self._last_shot_meta: dict | None = None
        self._switched_turn: int | None = None
        self._inspect_n = 0
        self._inspect: dict | None = None
        self._turn_actions: list[str] = []
        self._inspect_only_turns = 0
        self._inspect_total = 0
        self._dry_run = False
        self._preset_mode = False
        self._notes: list[str] = []
        self._answers: list[str] = []
        self._done = False
        self._result: str | None = None
        self._last_feedback = ""
        self._executed_any = False
        self._actions_this_turn = 0
        self._limit_noted = False
        self._action_count = 0
        self._stats = self._blank_stats()
        self.state = self._blank_state()
        self._tts_err_at = 0.0
        self._speaker = tts.Speaker(cfg, on_error=self._on_tts_error)
        self._active_model = str(cfg.get("model"))
        self._plan = ""

    # ---- состояние ---------------------------------------------------------
    @staticmethod
    def _blank_stats() -> dict:
        return {
            "turns": 0, "actions": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "cached_tokens": 0, "cost": 0.0, "cost_known": False,
        }

    def _blank_state(self) -> dict:
        return {
            "status": "idle",
            "run_id": None,
            "task": "",
            "kind": "task",
            "turn": 0,
            "max_turns": int(self.cfg.get("max_turns")),
            "model": str(self.cfg.get("model")),
            "dry_run": False,
            "shot_url": None,
            "shot_size": [0, 0],
            "active_window": None,
            "cursor": None,
            "held": {"keys": [], "mouse": []},
            "stream_text": "",
            "thoughts": "",
            "pending": None,
            "result": None,
            "error": None,
            "plan": "",
            "last_feedback": "",
            "started_at": None,
            "finished_at": None,
            "stats": self._blank_stats(),
        }

    def _set(self, **fields) -> None:
        with self._lock:
            self.state.update(fields)
        self.bus.emit({"type": "patch", "fields": fields})

    def _set_when(self, expected: tuple[str, ...], **fields) -> None:
        """Обновить состояние, только если текущий статус входит в expected (атомарно)."""
        with self._lock:
            if self.state.get("status") not in expected:
                return
            self.state.update(fields)
        self.bus.emit({"type": "patch", "fields": fields})

    def _begin_stopping(self) -> None:
        """Атомарно перевести активный статус в 'stopping' (не трогая уже финальные статусы)."""
        self._set_when(("running", "paused", "waiting"), status="stopping")

    def is_active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict:
        with self._lock:
            st = copy.deepcopy(self.state)
            st["timeline"] = [dict(e) for e in self.timeline]
        logs = list(self._log.recent) if self._log else []
        return {"state": st, "logs": logs}

    # ---- язык серверных сообщений -----------------------------------------
    def _lang(self) -> str:
        return i18n.ui_language(self.cfg)

    def _t(self, key: str, **vars) -> str:
        return i18n.tr(self.cfg, key, **vars)

    # ---- управление --------------------------------------------------------
    def _begin(self, task: str, dry_run: bool, kind: str, extra_meta: dict | None = None) -> tuple[str, Path, RunLog]:
        """Создаёт запуск (каталог, лог, мета), сбрасывает состояние и шлёт reset в UI."""
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        run_dir = runs_dir() / run_id
        (run_dir / "shots").mkdir(parents=True, exist_ok=True)
        log = RunLog(run_dir, self.bus, run_id)
        meta = {
            "run_id": run_id, "task": task, "kind": kind, "model": str(self.cfg.get("model")),
            "base_url": str(self.cfg.get("base_url")), "dry_run": bool(dry_run),
            "max_turns": int(self.cfg.get("max_turns")), "started_at": time.time(),
        }
        if extra_meta:
            meta.update(extra_meta)
        (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        with self._lock:
            self._stop.clear()
            self._pause.clear()
            self._pending = None
            self._holder = None
            self._log = log
            self._run_dir = run_dir
            self._run_id = run_id
            self._tl_id = 0
            self.timeline = []
            self._shot = None
            self._shot_n = 0
            self._monitor_pin = None
            self._preset_monitor = None
            self._monitors_visited = set()
            self._last_shot_meta = None
            self._switched_turn = None
            self._inspect_n = 0
            self._inspect = None
            self._turn_actions = []
            self._inspect_only_turns = 0
            self._inspect_total = 0
            self._dry_run = bool(dry_run)
            self._preset_mode = kind == "preset"
            self._notes = []
            self._answers = []
            self._done = False
            self._result = None
            self._last_feedback = ""
            self._executed_any = False
            self._actions_this_turn = 0
            self._limit_noted = False
            self._action_count = 0
            self._stats = self._blank_stats()
            self._active_model = str(self.cfg.get("model"))
            self._plan = ""
            self.state = self._blank_state()
            self.state.update({
                "status": "running", "run_id": run_id, "task": task, "kind": kind, "dry_run": bool(dry_run),
                "model": self._active_model, "started_at": time.time(),
            })
        self.bus.emit({"type": "reset", "state": self.snapshot()["state"]})
        return run_id, run_dir, log

    def start(self, task: str, dry_run: bool = False) -> dict:
        task = (task or "").strip()
        if not task:
            raise ValueError(self._t("server.task_empty"))
        if self.is_active():
            raise RuntimeError(self._t("server.already_running"))
        if not self.cfg.get("api_key"):
            raise RuntimeError(self._t("server.no_api_key"))
        run_id, run_dir, log = self._begin(task, dry_run, "task")
        log.log("info", "system", self._t("server.task_start", task=short(task, 200)),
                run_id=run_id, dry_run=bool(dry_run))
        th = threading.Thread(target=self._run, args=(task, run_id, run_dir, log), name="sky-agent", daemon=True)
        self._thread = th
        th.start()
        return {"run_id": run_id}

    def start_preset(self, preset: dict, dry_run: bool = False, variables: dict | None = None) -> dict:
        """Запускает пресет (макрос): по шагам без нейросети или по ИИ-инструкции.

        Если у пресета заполнена «инструкция для нейросети» (instruction), пресет
        выполняется как обычная задача агента: нейросеть сама решает, что открыть
        и куда нажать (нужен API-ключ, тратятся токены). Шаги steps при этом не
        выполняются. Если инструкции нет — пресет, как раньше, отрабатывает шаги
        без нейросети и без API-ключа.

        variables — значения параметров пресета (переопределяют значения по
        умолчанию); встроенные переменные ({date}, {time}, {user} …) доступны всегда.
        """
        if not isinstance(preset, dict):
            raise ValueError(self._t("server.preset_invalid"))
        try:
            preset = presets.apply_variables(preset, variables)
        except Exception:
            pass
        name = str(preset.get("name") or self._t("server.preset_default_name")).strip() \
            or self._t("server.preset_default_name")
        instruction = str(preset.get("instruction") or "").strip()
        steps = [str(x) for x in (preset.get("steps") or []) if str(x).strip()]
        if instruction:
            if self.is_active():
                raise RuntimeError(self._t("server.already_running"))
            if not self.cfg.get("api_key"):
                raise RuntimeError(self._t("server.preset_instruction_no_key", name=name))
            extra = {"preset_id": preset.get("id"), "preset_name": name,
                     "agent_instruction": True, "steps": len(steps)}
            run_id, run_dir, log = self._begin(instruction, dry_run, "task", extra)
            log.log("info", "system", self._t("server.preset_instruction_start", name=name,
                                              instruction=short(instruction, 200)),
                    run_id=run_id, dry_run=bool(dry_run))
            th = threading.Thread(target=self._run, args=(instruction, run_id, run_dir, log),
                                  name="sky-agent", daemon=True)
            self._thread = th
            th.start()
            return {"run_id": run_id, "preset": preset.get("id")}
        if not steps:
            raise ValueError(self._t("server.preset_no_steps", name=name))
        if self.is_active():
            raise RuntimeError(self._t("server.already_running"))
        task = self._t("server.preset_name", name=name)
        extra = {"preset_id": preset.get("id"), "preset_name": name, "steps": len(steps)}
        run_id, run_dir, log = self._begin(task, dry_run, "preset", extra)
        log.log("info", "system", self._t("server.preset_start", name=name, steps=len(steps)),
                run_id=run_id, dry_run=bool(dry_run))
        th = threading.Thread(target=self._run_preset, args=(preset, run_id, run_dir, log), name="sky-preset", daemon=True)
        self._thread = th
        th.start()
        return {"run_id": run_id, "preset": preset.get("id")}

    def last_actions(self) -> list[str]:
        """Команды-действия последнего запуска (для записи пресета)."""
        out: list[str] = []
        with self._lock:
            tl = [dict(e) for e in self.timeline]
        for e in tl:
            if e.get("kind") != "action":
                continue
            if e.get("status") not in ("ok", "dry"):
                continue
            if e.get("name") in ("inspect", "done"):
                continue
            raw = str(e.get("raw") or "").strip()
            if raw:
                out.append(raw)
        return out

    def last_actions_meta(self) -> dict:
        """На каком мониторе и в какой сетке скриншота выполнены действия последнего запуска."""
        coord_cmds = MOUSE_CMDS
        with self._lock:
            tl = [dict(e) for e in self.timeline]
            last = dict(self._last_shot_meta or {})
        for e in tl:
            if e.get("kind") != "action" or e.get("status") not in ("ok", "dry"):
                continue
            if e.get("name") not in coord_cmds:
                continue
            size = e.get("shot_size")
            if size:
                mon = e.get("shot_monitor")
                return {"monitor": int(mon) if isinstance(mon, int) and not isinstance(mon, bool) else None,
                        "shot_size": [int(size[0]), int(size[1])]}
        size = last.get("shot_size")
        mon = last.get("monitor")
        return {"monitor": int(mon) if isinstance(mon, int) and not isinstance(mon, bool) else None,
                "shot_size": [int(size[0]), int(size[1])] if size else None}

    def stop(self) -> bool:
        if not self.is_active():
            return False
        self._stop.set()
        self._pause.clear()
        try:
            self._speaker.stop()
        except Exception:
            pass
        with self._lock:
            p = self._pending
            holder = self._holder
            was_waiting = p is not None
        # Статус «stopping» выставляем сразу и атомарно — до любых медленных операций.
        # Иначе поток агента успевает завершиться и выставить финальный статус ('stopped'),
        # а stop() потом перезаписывает его обратно на 'stopping' — и тот «зависает» навсегда.
        self._begin_stopping()
        if p is not None:
            p["event"].set()
        if holder is not None:
            resp = holder.get("response")
            if resp is not None:
                providers.abort_response(resp)
        try:
            inp().release_all()
        except Exception:
            pass
        if was_waiting and self._log:
            self._log.log("warn", "agent", self._t("server.stop_requested"))
        return True

    def pause(self) -> bool:
        if not self.is_active() or self._pause.is_set():
            return False
        self._pause.set()
        if self.state.get("status") == "running":
            self._set(status="paused")
        if self._log:
            self._log.log("info", "agent", self._t("server.paused"))
        return True

    def resume(self) -> bool:
        if not self._pause.is_set():
            return False
        self._pause.clear()
        if self.state.get("status") == "paused":
            self._set(status="running")
        if self._log:
            self._log.log("info", "agent", self._t("server.resumed"))
        return True

    def answer(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            raise ValueError(self._t("server.empty_answer"))
        with self._lock:
            p = self._pending
            if not p or p["kind"] != "ask":
                raise RuntimeError(self._t("server.no_question"))
            p["box"]["answer"] = text
            p["event"].set()
        return True

    def confirm(self, allow: bool) -> bool:
        with self._lock:
            p = self._pending
            if not p or p["kind"] != "confirm":
                raise RuntimeError(self._t("server.no_confirm"))
            p["box"]["allow"] = bool(allow)
            p["event"].set()
        return True

    def pending(self) -> dict | None:
        """Текущий вопрос агента к пользователю (ask/confirm) или None."""
        with self._lock:
            p = self._pending
            if not p:
                return None
            return {"kind": p.get("kind"), "text": p.get("text") or "",
                    "options": list(p.get("options") or [])}

    # ---- внутренние помощники ----------------------------------------------
    def _on_tts_error(self, message: str) -> None:
        """Ошибка синтеза речи: в подробный лог, но не чаще раза в 15 секунд."""
        now = time.time()
        if now - self._tts_err_at < 15:
            return
        self._tts_err_at = now
        log = self._log
        if log is not None:
            try:
                log.log("warn", "tts", self._t("server.tts_failed", error=short(message, 200)))
            except Exception:
                pass

    def _speak(self, text: str) -> None:
        """Озвучить фразу серверным TTS (если включён tts_enabled)."""
        try:
            if self._speaker.enabled():
                self._speaker.speak(text)
        except Exception:
            pass

    def shutdown(self) -> None:
        try:
            self._speaker.shutdown()
        except Exception:
            pass

    def _wait_if_paused(self) -> None:
        if not self._pause.is_set():
            return
        while self._pause.is_set() and not self._stop.is_set():
            time.sleep(0.05)
        if not self._stop.is_set() and self.state.get("status") == "paused":
            self._set(status="running")

    def _sleep(self, seconds: float) -> None:
        end = time.time() + max(0.0, seconds)
        while True:
            if self._stop.is_set():
                return
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def _tl(self, kind: str, **kw) -> dict:
        with self._lock:
            self._tl_id += 1
            entry = {"id": self._tl_id, "kind": kind, "ts": time.time(), "turn": self.state.get("turn"), **kw}
            self.timeline.append(entry)
            if len(self.timeline) > 600:
                del self.timeline[:100]
        self.bus.emit({"type": "step", "entry": dict(entry)})
        return entry

    def _tl_update(self, entry: dict, **kw) -> None:
        with self._lock:
            entry.update(kw)
            snap = dict(entry)
        self.bus.emit({"type": "step", "entry": snap})

    def _push_stats(self) -> None:
        with self._lock:
            self._stats["actions"] = self._action_count
            snap = dict(self._stats)
        self._set(stats=snap)

    def _add_usage(self, usage: dict | None, model: str) -> None:
        pt, ct, cached = _usage_numbers(usage)
        if not (pt or ct):
            return
        info = providers.find_model(str(self.cfg.get("base_url")), model, str(self.cfg.get("api_key")))
        with self._lock:
            self._stats["prompt_tokens"] += pt
            self._stats["completion_tokens"] += ct
            self._stats["cached_tokens"] += cached
            if info and info.get("price_prompt") is not None and info.get("price_completion") is not None:
                cost = pt * float(info["price_prompt"]) + ct * float(info["price_completion"])
                self._stats["cost"] = float(self._stats.get("cost") or 0.0) + cost
                self._stats["cost_known"] = True
        self._push_stats()

    # ---- экран -------------------------------------------------------------
    def _capture_plan(self) -> tuple[list[dict], dict | None, tuple[int, int, int, int] | None]:
        """(все мониторы, выбранный монитор, rect для захвата)."""
        try:
            monitors = screen.list_monitors() or []
        except Exception:
            monitors = []
        mode = str(self.cfg.get("capture_mode") or "monitor").strip().lower()
        if self._preset_monitor is not None and len(monitors) > 1:
            # пресет записан на конкретном мониторе — всегда снимаем именно его
            mon = screen.pick_monitor(self._preset_monitor, monitors)
            if mon is not None:
                return monitors, mon, screen.monitor_rect(mon)
        if mode == "desktop" or len(monitors) <= 1:
            # один монитор — снимаем весь рабочий стол; несколько, но desktop-режим — тоже
            mon = monitors[0] if (len(monitors) == 1 and mode != "desktop") else None
            return monitors, mon, None
        mon = screen.pick_monitor(self._monitor_pin, monitors)
        if mon is None:
            return monitors, None, None
        return monitors, mon, screen.monitor_rect(mon)

    def _take_shot(self) -> screen.Shot:
        monitors, mon, rect = self._capture_plan()
        shot = screen.capture(max_side=int(self.cfg.get("screenshot_max_side")),
                              quality=int(self.cfg.get("jpeg_quality")), rect=rect)
        shot.monitors = monitors if (rect is not None or len(monitors) <= 1) else []
        shot.monitor = mon if rect is not None else (monitors[0] if len(monitors) == 1 else None)
        if shot.monitor and len(shot.monitors or []) > 1:
            idx = shot.monitor.get("index")
            if isinstance(idx, int) and not isinstance(idx, bool):
                self._monitors_visited.add(idx)
        self._shot = shot
        try:
            mon_idx = (shot.monitor or {}).get("index") if len(shot.monitors or []) > 1 else None
        except Exception:
            mon_idx = None
        self._last_shot_meta = {"monitor": mon_idx, "shot_size": [shot.sw, shot.sh]}
        with self._lock:
            self._shot_n += 1
            n = self._shot_n
            run_id = self._run_id
            run_dir = self._run_dir
        url = None
        if run_dir is not None and run_id:
            fname = f"shot-{n:03d}.jpg"
            try:
                (run_dir / "shots" / fname).write_bytes(shot.jpeg)
                url = f"/shots/{run_id}/{fname}"
            except Exception:
                url = None
        w = screen.win()
        try:
            cursor = w.cursor_pos()
            active = w.active_window()
        except Exception:
            cursor, active = None, None
        try:
            held = inp().state()
        except Exception:
            held = {"keys": [], "mouse": []}
        self._set(shot_url=url, shot_size=[shot.sw, shot.sh], active_window=active, cursor=cursor, held=held)
        self.bus.emit({"type": "shot", "url": url, "w": shot.sw, "h": shot.sh, "ts": shot.ts})
        if self._log:
            mon = shot.monitor
            where = (self._t("server.shot_where_monitor", index=mon.get("index"),
                             w=shot.rect[2], h=shot.rect[3])
                     if (mon and len(shot.monitors or []) > 1)
                     else self._t("server.shot_where_desktop", w=shot.rect[2], h=shot.rect[3]))
            self._log.log("debug", "screen", self._t("server.shot_taken", sw=shot.sw, sh=shot.sh,
                                                      where=where, kb=len(shot.jpeg) // 1024))
        return shot

    def _settle_and_shot(self, prev: screen.Shot) -> tuple[screen.Shot, bool]:
        settle_ms = int(self.cfg.get("settle_ms") or 0)
        if settle_ms:
            self._sleep(settle_ms / 1000.0)
        if self._stop.is_set():
            return prev, False
        new_shot = self._take_shot()
        prev_thumb = screen.thumb(prev.img)
        new_thumb = screen.thumb(new_shot.img)
        ratio = screen.changed_ratio(prev_thumb, new_thumb)
        changed = screen.is_screen_changed(prev_thumb, new_thumb)
        if not changed and self._executed_any and not self._stop.is_set():
            # интерфейсу нужно чуть больше времени (анимация, загрузка)
            self._sleep(0.45)
            if self._stop.is_set():
                return new_shot, changed
            new_shot = self._take_shot()
            new_thumb = screen.thumb(new_shot.img)
            ratio = screen.changed_ratio(prev_thumb, new_thumb)
            changed = screen.is_screen_changed(prev_thumb, new_thumb)
        if self._log:
            self._log.log("debug", "screen", self._t(
                "server.screen_after_turn", pct=f"{ratio * 100:.2f}",
                state=self._t("server.screen_changed" if changed else "server.screen_unchanged")))
        return new_shot, changed

    # ---- вопросы пользователю ----------------------------------------------
    def _ask_user(self, kind: str, text: str, options: list[str] | None = None) -> tuple[bool, str | bool | None]:
        """kind: 'ask' -> (False, answer|None); 'confirm' -> (True, allow).

        options — варианты ответа для ask (кнопки в интерфейсе и выбор голосом).
        """
        opts = [str(o) for o in (options or []) if str(o).strip()] if kind == "ask" else []
        entry = self._tl(kind, text=text, status="waiting", options=opts)
        box: dict = {"answer": None, "allow": None}
        ev = threading.Event()
        pending: dict = {"id": entry["id"], "kind": kind, "text": text}
        if opts:
            pending["options"] = opts
        with self._lock:
            self._pending = {"kind": kind, "text": text, "event": ev, "box": box, "id": entry["id"],
                             "options": opts}
        self._set(pending=pending, status="waiting")
        self.bus.emit({"type": "pending", "pending": pending})
        spoken = text
        if opts:
            spoken = text + ". " + "; ".join(f"{i + 1}. {o}" for i, o in enumerate(opts))
        self._speak(spoken)
        if self._log:
            self._log.log("info", "user", self._t("server.ask_question" if kind == "ask" else "server.ask_confirm",
                                                  text=short(text, 200)))
        while not ev.wait(0.1):
            if self._stop.is_set():
                break
        with self._lock:
            self._pending = None
        stopped = self._stop.is_set()
        self._set(pending=None)
        if stopped or self._stop.is_set():
            self._begin_stopping()
        else:
            self._set_when(("waiting",), status="running")
        self.bus.emit({"type": "pending", "pending": None})
        if kind == "ask":
            if stopped and box["answer"] is None:
                self._tl_update(entry, status="cancelled")
                return False, None
            ans = str(box["answer"] or "")
            self._tl_update(entry, status="answered", answer=ans)
            self._tl("answer", text=ans)
            if self._log:
                self._log.log("info", "user", self._t("server.user_answer", text=short(ans, 300)))
            return False, ans
        if stopped and box["allow"] is None:
            self._tl_update(entry, status="cancelled")
            return True, False
        allow = bool(box["allow"])
        self._tl_update(entry, status="allowed" if allow else "denied")
        if self._log:
            self._log.log("info", "user", self._t("server.user_confirmed" if allow else "server.user_denied",
                                                  text=short(text, 160)))
        return True, allow

    # ---- разбор и исполнение команд ----------------------------------------
    def _process_line(self, line: str, turn: int, fb: list[str]) -> bool:
        cmd = parse_line(line, self._lang())
        if cmd is None:
            return False
        if self._stop.is_set() or self._done:
            return False
        self._wait_if_paused()
        if self._stop.is_set() or self._done:
            return False

        if cmd.error:
            self._tl("action", name=cmd.name or "?", icon="error",
                     desc=self._t("server.invalid_command", raw=short(cmd.raw, 90)),
                     raw=cmd.raw, status="fail", detail=cmd.error)
            fb.append(f"`{short(cmd.raw, 120)}` -> invalid command: {cmd.error}")
            if self._log:
                self._log.log("warn", "action", self._t("server.invalid_command_detail",
                                                         raw=short(cmd.raw, 120), error=cmd.error), raw=cmd.raw)
            return True

        name = cmd.name
        args = cmd.args

        # --- не-действия: заметки, реплики, завершение, вопросы ---
        if name == "note":
            text = args["text"]
            self._notes.append(text)
            if len(self._notes) > 30:
                del self._notes[:-30]
            self._tl("note", text=text)
            if self._log:
                self._log.log("info", "agent", self._t("server.note", text=short(text, 300)))
            return True

        if name == "say":
            text = args["text"]
            self._tl("say", text=text)
            self._speak(text)
            if self._log:
                self._log.log("info", "agent", self._t("server.agent_says", text=short(text, 300)))
            fb.append("Message shown to the user.")
            return True

        if name == "done":
            text = args["text"]
            self._result = text
            self._done = True
            self._tl("done", text=text, ok=True)
            self._speak(text)
            if self._log:
                self._log.log("info", "agent", self._t("server.task_done", text=short(text, 400)))
            fb.append("You called done. The run ends after this turn.")
            return True

        if name in ("ask", "confirm"):
            text = args["text"]
            options = args.get("options") if name == "ask" else None
            is_confirm, value = self._ask_user(name, text, options)
            if name == "ask":
                if value is None:
                    fb.append("User did not answer (the run is stopping).")
                else:
                    self._answers.append(str(value))
                    if len(self._answers) > 20:
                        del self._answers[:-20]
                    fb.append(f"User answered your question \"{short(text, 160)}\": {value}")
            else:
                fb.append("User confirmed." if value else "User denied the action; do not do it.")
            return True

        # --- действия ---
        max_actions = int(self.cfg.get("max_actions_per_turn") or 8)
        if self._actions_this_turn >= max_actions:
            if not self._limit_noted:
                self._limit_noted = True
                fb.append(f"Command limit for this turn reached ({max_actions}); remaining commands were ignored.")
                if self._log:
                    self._log.log("warn", "agent", self._t("server.command_limit", max_actions=max_actions))
            return True

        self._actions_this_turn += 1
        icon = kind_of(cmd)
        desc = describe(cmd, self._lang())
        shot_meta: dict = {}
        cur_shot = self._shot
        if cur_shot is not None:
            try:
                smon = (cur_shot.monitor or {}).get("index") if len(cur_shot.monitors or []) > 1 else None
            except Exception:
                smon = None
            shot_meta = {"shot_monitor": smon, "shot_size": [cur_shot.sw, cur_shot.sh]}
        entry = self._tl("action", name=name, icon=icon, desc=desc, raw=cmd.raw, status="running",
                         marker=marker_of(cmd, self._lang()), **shot_meta)
        if self._log:
            self._log.log("info", "action", desc, raw=cmd.raw)
        started = time.time()
        try:
            res = self._perform(cmd, turn)
        except Exception as e:  # noqa: BLE001
            res = {"status": "fail", "detail": str(e), "fb": f"`{cmd.raw}` -> FAILED: {e}"}
            if self._log:
                self._log.log("error", "action", self._t("server.action_error", raw=repr(cmd.raw), error=e))
        self._turn_actions.append(name)
        if res["status"] in ("ok", "dry"):
            self._action_count += 1
            if res["status"] == "ok":
                self._executed_any = True
        upd = {"status": res["status"], "detail": res.get("detail") or "", "ms": int((time.time() - started) * 1000)}
        if res.get("image"):
            upd["image"] = res["image"]
        self._tl_update(entry, **upd)
        self._push_stats()
        if res.get("fb"):
            fb.append(res["fb"])
        if self._log:
            lvl = "info" if res["status"] in ("ok", "dry") else "warn"
            extra = ""
            if res.get("status") == "ok" and res.get("detail"):
                extra = " — " + short(res["detail"], 200)
            elif res["status"] == "fail":
                extra = self._t("server.result_error", detail=short(res.get("detail") or "", 200))
            elif res["status"] == "dry":
                extra = self._t("server.result_dry")
            self._log.log(lvl, "action", self._t("server.result", status=res["status"], extra=extra), raw=cmd.raw,
                          status=res["status"], ms=upd["ms"])
        return True

    def _not_executed(self, cmd: Command, fb: str) -> dict:
        return {"status": "dry", "detail": self._t("server.dry_detail"), "fb": "DRY RUN: not executed — " + fb}

    def _outside_shot(self, shot: screen.Shot, x: int, y: int, what: str) -> dict | None:
        """Проверка, что точка лежит внутри скриншота; иначе — отказ с понятной подсказкой."""
        if 0 <= x < shot.sw and 0 <= y < shot.sh:
            return None
        hint = ""
        if len(shot.monitors or []) > 1:
            idx = shot.monitor.get("index") if shot.monitor else "?"
            hint = (f" The screenshot shows monitor #{idx} of {len(shot.monitors)};"
                    f" if the target is on another monitor, run `monitor N` first.")
        msg = (f"{what} ({x}, {y}) is outside the screenshot ({shot.sw}x{shot.sh} px) — command NOT executed."
               f" Coordinates must be pixels of the screenshot you see.{hint}")
        return {"status": "fail", "detail": self._t("server.outside_shot", x=x, y=y, sw=shot.sw, sh=shot.sh),
                "fb": msg}

    def _perform(self, cmd: Command, turn: int) -> dict:
        """Выполнить команду-действие. Возвращает {status, detail, fb, image?}."""
        n = cmd.name
        a = cmd.args
        dry = self._dry_run
        shot = self._shot
        if shot is None:
            raise RuntimeError(self._t("server.no_shot"))
        w = inp()

        if self._switched_turn == turn and n in (MOUSE_CMDS | {"inspect"}):
            return {"status": "fail", "detail": self._t("server.need_new_shot"),
                    "fb": f"`{cmd.raw}` was NOT executed: the screenshot was switched by `monitor` during this turn "
                          f"and you have not seen the new one yet. Look at the new screenshot in the next turn, "
                          f"then give coordinates on it."}

        if n in ("move", "click", "double", "scroll"):
            bad = self._outside_shot(shot, int(a["x"]), int(a["y"]), n)
            if bad:
                return bad
        if n == "drag":
            bad = (self._outside_shot(shot, int(a["x1"]), int(a["y1"]), "drag start")
                   or self._outside_shot(shot, int(a["x2"]), int(a["y2"]), "drag end"))
            if bad:
                return bad

        if n == "monitor":
            idx = a.get("index")
            monitors = screen.list_monitors() or []
            if len(monitors) <= 1:
                return {"status": "ok", "detail": self._t("server.one_monitor"),
                        "fb": "There is only one monitor; `monitor` has no effect."}
            if idx is None:
                pin = None
                label = "auto (follows the active window)"
            else:
                if not (1 <= int(idx) <= len(monitors)):
                    return {"status": "fail", "detail": self._t("server.no_monitor", idx=idx),
                            "fb": f"monitor FAILED: there are only {len(monitors)} monitor(s) (valid numbers: 1..{len(monitors)})."}
                pin = int(idx)
                label = f"monitor #{pin}"
            if dry:
                return self._not_executed(cmd, f"monitor selection -> {label}")
            self._monitor_pin = pin
            self._preset_monitor = None
            self._switched_turn = turn
            new_shot = self._take_shot()
            shown = new_shot.monitor.get("index") if new_shot.monitor else None
            return {"status": "ok", "detail": self._t("server.showing_monitor", shown=shown),
                    "fb": f"Monitor selection: {label}. The screenshot is now monitor #{shown} "
                          f"({new_shot.sw}x{new_shot.sh} px); it is attached to the NEXT message. "
                          f"Do not click yet — wait for the next turn and give coordinates on the new screenshot."}

        if n == "move":
            rx, ry = shot.to_real(a["x"], a["y"])
            fb = f"moved pointer to ({a['x']}, {a['y']})"
            if dry:
                return self._not_executed(cmd, fb)
            w.move_to(rx, ry)
            return {"status": "ok", "detail": self._t("server.detail_cursor", rx=f"{rx:.0f}", ry=f"{ry:.0f}"),
                    "fb": fb}

        if n in ("click", "double"):
            count = 2 if n == "double" else int(a.get("count") or 1)
            button = a.get("button") or "left"
            rx, ry = shot.to_real(a["x"], a["y"])
            fb = f"{'double-clicked' if count == 2 and button == 'left' else 'clicked'} ({a['x']}, {a['y']}) button={button}" + (f" x{count}" if count > 1 and n != "double" else "")
            if dry:
                return self._not_executed(cmd, fb)
            w.click(rx, ry, button=button, count=count)
            return {"status": "ok", "detail": self._t("server.detail_screen", rx=f"{rx:.0f}", ry=f"{ry:.0f}"),
                    "fb": fb}

        if n == "drag":
            p1 = shot.to_real(a["x1"], a["y1"])
            p2 = shot.to_real(a["x2"], a["y2"])
            fb = f"dragged from ({a['x1']}, {a['y1']}) to ({a['x2']}, {a['y2']})"
            if dry:
                return self._not_executed(cmd, fb)
            w.drag(p1[0], p1[1], p2[0], p2[1])
            return {"status": "ok", "detail": self._t("server.detail_drag", x1=f"{p1[0]:.0f}", y1=f"{p1[1]:.0f}",
                                                      x2=f"{p2[0]:.0f}", y2=f"{p2[1]:.0f}"), "fb": fb}

        if n == "scroll":
            rx, ry = shot.to_real(a["x"], a["y"])
            fb = f"scrolled at ({a['x']}, {a['y']}) dx={a['dx']} dy={a['dy']}"
            if dry:
                return self._not_executed(cmd, fb)
            w.scroll(rx, ry, int(a["dx"]), int(a["dy"]))
            return {"status": "ok", "detail": "", "fb": fb}

        if n == "type":
            text = a["text"]
            fb = f"typed {len(text)} characters"
            if dry:
                return self._not_executed(cmd, fb)
            w.type_text(text)
            time.sleep(0.06)
            return {"status": "ok", "detail": self._t("server.detail_chars", n=len(text)), "fb": fb}

        if n == "press":
            from .keys import pretty_combo
            combo = pretty_combo(a["keys"])
            fb = f"pressed {combo}"
            if dry:
                return self._not_executed(cmd, fb)
            w.press_combo(a["keys"])
            time.sleep(0.05)
            return {"status": "ok", "detail": "", "fb": fb}

        if n == "hold":
            if a["target"] == "mouse":
                fb = f"holding mouse {a['button']} button"
                if dry:
                    return self._not_executed(cmd, fb)
                w.button_down(a["button"])
            else:
                fb = f"holding key {a['key']}"
                if dry:
                    return self._not_executed(cmd, fb)
                w.hold(a["key"])
            self._set(held=w.state())
            return {"status": "ok", "detail": "", "fb": fb}

        if n == "release":
            if a["target"] == "mouse":
                fb = f"released mouse {a['button']} button"
                if dry:
                    return self._not_executed(cmd, fb)
                w.button_up(a["button"])
            else:
                fb = f"released key {a['key']}"
                if dry:
                    return self._not_executed(cmd, fb)
                w.release(a["key"])
            self._set(held=w.state())
            return {"status": "ok", "detail": "", "fb": fb}

        if n == "wait":
            fb = f"waited {a['ms']} ms"
            if dry:
                return self._not_executed(cmd, fb)
            self._sleep(a["ms"] / 1000.0)
            return {"status": "ok", "detail": "", "fb": fb}

        if n == "inspect":
            return self._do_inspect(shot, a)

        if n == "clip":
            text = a["text"]
            fb = f"copied {len(text)} characters to the clipboard"
            if dry:
                return self._not_executed(cmd, fb)
            w.clipboard_set(text)
            return {"status": "ok", "detail": self._t("server.detail_clip", n=len(text)), "fb": fb}

        if n == "open":
            target = a["text"]
            fb = f"opened {short(target, 120)}"
            if dry:
                return self._not_executed(cmd, fb)
            res = open_target(target)
            return {"status": "ok", "detail": res, "fb": fb}

        if n == "run":
            cmdline = a["text"]
            fb = f"ran shell command `{short(cmdline, 160)}`"
            if dry:
                return self._not_executed(cmd, fb)
            if bool(self.cfg.get("confirm_shell")) and not self._preset_mode:
                _, allow = self._ask_user("confirm", self._t("server.confirm_shell", cmdline=cmdline))
                if not allow:
                    return {"status": "blocked", "detail": self._t("server.denied_by_user"),
                            "fb": "User denied the shell command; it was NOT executed."}
            if self._log:
                self._log.log("info", "exec", self._t("server.exec_start", cmdline=cmdline))
            res = run_command(cmdline)
            out = res.get("output") or ""
            if self._log:
                self._log.log("info", "exec", self._t(
                    "server.exec_done", code=res.get("code"),
                    suffix=self._t("server.exec_still_running") if res.get("running") else ""),
                              command=cmdline, code=res.get("code"), output=out, pid=res.get("pid"))
            if res.get("running"):
                fb_out = f"`{short(cmdline, 120)}` is still running in the background (pid {res.get('pid')}). Partial output: {short(out, 400) or '(none)'}"
                detail = self._t("server.exec_background", pid=res.get("pid"))
                return {"status": "ok", "detail": detail, "fb": fb_out, "output": out}
            status = "ok" if res.get("ok") else "fail"
            fb_out = f"`{short(cmdline, 120)}` exited with code {res.get('code')}. Output: {out[:1500] or '(no output)'}"
            return {"status": status,
                    "detail": self._t("server.exec_result", code=res.get("code"), output=short(out, 200)),
                    "fb": fb_out, "output": out}

        raise RuntimeError(self._t("server.command_not_supported", name=n))

    def _do_inspect(self, shot: screen.Shot, a: dict) -> dict:
        x, y, w_, h_ = int(a["x"]), int(a["y"]), int(a["w"]), int(a["h"])
        rx1, ry1 = shot.to_real(x, y)
        rx2, ry2 = shot.to_real(x + w_, y + h_)
        left, top, _, _ = shot.rect
        full = shot.full
        fx1 = int(max(0, min(full.width, round(rx1 - left))))
        fy1 = int(max(0, min(full.height, round(ry1 - top))))
        fx2 = int(max(0, min(full.width, round(rx2 - left))))
        fy2 = int(max(0, min(full.height, round(ry2 - top))))
        if fx2 - fx1 < 8 or fy2 - fy1 < 8:
            return {"status": "fail", "detail": self._t("server.inspect_small"),
                    "fb": "inspect FAILED: the region is outside the screen or too small."}
        crop = full.crop((fx1, fy1, fx2, fy2))
        # маленькие области увеличиваем, чтобы модель разглядела детали
        max_side = int(self.cfg.get("screenshot_max_side"))
        scale = max_side / max(crop.width, crop.height)
        if scale > 1.0:
            new_size = (max(1, int(crop.width * min(scale, 3.0))), max(1, int(crop.height * min(scale, 3.0))))
            crop = crop.resize(new_size, screen.Image.LANCZOS)
        elif scale < 1.0:
            crop = screen.downscale(crop, max_side)
        jpeg = screen.to_jpeg(crop, int(self.cfg.get("jpeg_quality")))
        url = None
        if self._run_dir is not None and self._run_id:
            with self._lock:
                self._inspect_n += 1
                n = self._inspect_n
            fname = f"inspect-{n:03d}.jpg"
            try:
                (self._run_dir / "shots" / fname).write_bytes(jpeg)
                url = f"/shots/{self._run_id}/{fname}"
            except Exception:
                url = None
        import base64
        data_url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        note = (f"Zoomed crop of the region x={x}, y={y}, w={w_}, h={h_} from the previous screenshot "
                f"({crop.width}x{crop.height} px). It is attached as the FIRST image; the full current screenshot "
                f"of monitor is attached as the SECOND image after it. The crop is magnified and has its own pixel grid: "
                f"use it only to read small details, and take click coordinates ONLY from the full screenshot.")
        self._inspect = {"data_url": data_url, "w": crop.width, "h": crop.height, "note": note}
        self._inspect_total += 1
        if self._log:
            self._log.log("info", "screen", self._t("server.inspect_log", x=x, y=y, w=w_, h=h_,
                                                    cw=crop.width, ch=crop.height))
        res = {"status": "ok", "detail": self._t("server.inspect_detail", cw=crop.width, ch=crop.height),
               "fb": f"inspect: zoomed crop of ({x}, {y}, {w_}x{h_}) will be attached to the next message."}
        if url:
            res["image"] = url
        return res

    # ---- общение с моделью -------------------------------------------------
    def _reset_stream_ui(self) -> None:
        with self._lock:
            self.state["stream_text"] = ""
            self.state["thoughts"] = ""
        self.bus.emit({"type": "text_reset"})
        self.bus.emit({"type": "thought_reset"})

    def _append_text(self, text: str) -> None:
        with self._lock:
            self.state["stream_text"] = str(self.state.get("stream_text") or "") + text
        self.bus.emit({"type": "text_delta", "text": text})

    def _append_thought(self, text: str) -> None:
        with self._lock:
            self.state["thoughts"] = str(self.state.get("thoughts") or "") + text
        self.bus.emit({"type": "thought_delta", "text": text})

    def _reader(self, payload: dict, q: "queue.Queue", holder: dict) -> None:
        base = str(self.cfg.get("base_url"))
        key = str(self.cfg.get("api_key"))
        try:
            for ev in providers.stream_chat(base, key, payload, stop_event=self._stop, holder=holder):
                q.put(ev)
        except providers.ProviderError as e:
            q.put({"type": "error", "error": e})
        except Exception as e:  # noqa: BLE001
            q.put({"type": "error", "error": providers.ProviderError(self._t("server.stream_error", error=e))})
        finally:
            q.put({"type": "end"})

    def _trim_messages(self, messages: list[dict]) -> list[dict]:
        keep = int(self.cfg.get("history_turns") or 0)
        rest = messages[1:]          # без системного промпта
        if keep <= 0:
            body = rest[-1:]
        else:
            body = rest[-(keep * 2):]
        out: list[dict] = [messages[0]]
        for i, m in enumerate(body):
            if m.get("role") == "user" and isinstance(m.get("content"), list):
                if i != len(body) - 1:
                    txt = "\n".join(p.get("text", "") for p in m["content"] if isinstance(p, dict) and p.get("type") == "text")
                    m = {"role": "user", "content": txt + "\n[previous screenshot omitted from history]"}
            elif m.get("role") == "assistant":
                c = str(m.get("content") or "")
                if len(c) > 6000:
                    m = {"role": "assistant", "content": c[:6000] + "\n...(truncated)"}
            out.append(m)
        return out

    def _model_chain(self) -> list[str]:
        """Цепочка моделей: текущая (или основная) + запасные из fallback_models."""
        primary = str(self.cfg.get("model") or "").strip()
        active = str(getattr(self, "_active_model", "") or "").strip()
        raw = list(self.cfg.get("fallback_models") or [])
        chain: list[str] = []
        for m in [active or primary, primary] + raw:
            s = str(m or "").strip()
            if s and s not in chain:
                chain.append(s)
        return chain

    def _stream_turn(self, messages: list[dict], turn: int, fb: list[str]) -> tuple[str, dict | None, str]:
        """Ход модели с fallback-цепочкой: при ошибке пробуем следующую модель."""
        chain = self._model_chain()
        last_err: providers.ProviderError | None = None
        for idx, model in enumerate(chain):
            if self._stop.is_set():
                return "", None, ""
            try:
                res = self._stream_turn_model(model, messages, turn, fb)
                if model != self._active_model:
                    self._active_model = model
                return res
            except providers.ProviderError as e:
                last_err = e
                if self._stop.is_set() or e.status in (401, 403) or fb or idx >= len(chain) - 1:
                    raise
                nxt = chain[idx + 1]
                if self._log:
                    self._log.log("warn", "model", self._t(
                        "server.fallback_switch", model=model, next=nxt, error=short(e.message or str(e), 200)),
                        detail=e.detail)
                self._tl("info", text=self._t("server.fallback_note", model=model, next=nxt))
                self._active_model = nxt
                self._set(model=nxt)
        if last_err is not None:
            raise last_err
        return "", None, ""

    def _stream_turn_model(self, model: str, messages: list[dict], turn: int, fb: list[str]) -> tuple[str, dict | None, str]:
        base = str(self.cfg.get("base_url"))
        key = str(self.cfg.get("api_key"))
        info = providers.find_model(base, model, key)
        payload: dict = {"model": model, "messages": self._trim_messages(messages), "stream": True}
        if info is None or info.get("supports_temperature"):
            payload["temperature"] = float(self.cfg.get("temperature"))
        if str(self.cfg.get("reasoning_mode") or "auto") == "off":
            # routerai: reasoning.enabled=false отключает «размышления» и экономит токены
            payload["reasoning"] = {"enabled": False}
        payload["stream_options"] = {"include_usage": True}

        if self._log:
            self._log.log("info", "model", self._t("server.request_model", model=model, turn=turn,
                                                    n=len(payload["messages"]), sw=self._shot.sw,
                                                    sh=self._shot.sh, kb=len(self._shot.jpeg) // 1024))
            self._log.log("debug", "model", self._t("server.request_params", params=json.dumps(
                {k: v for k, v in payload.items() if k != "messages"}, ensure_ascii=False)))
            try:
                self._log.log("debug", "model", self._t(
                    "server.turn_context", context=payload["messages"][-1]["content"][0]["text"]))
            except Exception:
                pass

        last_err: providers.ProviderError | None = None
        for attempt in range(5):
            if self._stop.is_set():
                return "", None, ""
            try:
                if payload.get("stream"):
                    return self._consume_stream(payload, turn, fb)
                return self._consume_sync(payload, turn, fb)
            except providers.ProviderError as e:
                last_err = e
                detail = ((e.detail or "") + " " + (e.message or "")).lower()
                changed = False
                if e.status == 400 and "stream_options" in payload and (
                        "stream_options" in detail or "include_usage" in detail or "unknown" in detail
                        or "unrecognized" in detail or "extra" in detail):
                    payload.pop("stream_options", None)
                    changed = True
                    note = self._t("server.retry_stream_options")
                elif e.status == 400 and "temperature" in payload and "temperature" in detail:
                    payload.pop("temperature", None)
                    changed = True
                    note = self._t("server.retry_temperature")
                elif e.status in (400, 422) and "reasoning" in payload and "reasoning" in detail:
                    payload.pop("reasoning", None)
                    changed = True
                    note = self._t("server.retry_reasoning")
                elif e.status in (400, 422) and payload.get("stream") and "stream" in detail:
                    payload.pop("stream", None)
                    payload.pop("stream_options", None)
                    changed = True
                    note = self._t("server.retry_no_stream")
                elif e.status in (429, 500, 502, 503, 504) and attempt < 2 and not fb:
                    self._sleep(2 + attempt * 2)
                    if self._stop.is_set():
                        return "", None, ""
                    note = self._t("server.retry_temp_error", status=e.status)
                    changed = True
                if not changed or fb:
                    raise
                if self._log:
                    self._log.log("warn", "model", self._t("server.retry_request", attempt=attempt + 2, note=note),
                                  detail=e.detail)
        if last_err:
            raise last_err
        raise providers.ProviderError(self._t("server.no_model_answer"))

    def _consume_stream(self, payload: dict, turn: int, fb: list[str]) -> tuple[str, dict | None, str]:
        q: "queue.Queue" = queue.Queue()
        holder: dict = {}
        self._holder = holder
        self._reset_stream_ui()
        started = time.time()
        first_at: float | None = None
        th = threading.Thread(target=self._reader, args=(payload, q, holder), name="sky-stream", daemon=True)
        th.start()
        buffer = ""
        assistant_text = ""
        thoughts = ""
        usage: dict | None = None
        error: providers.ProviderError | None = None
        lines_done = 0
        while True:
            if self._stop.is_set():
                break
            self._wait_if_paused()
            try:
                ev = q.get(timeout=0.1)
            except queue.Empty:
                continue
            t = ev.get("type")
            if t == "content":
                if first_at is None:
                    first_at = time.time()
                    if self._log:
                        self._log.log("debug", "model", self._t("server.first_token", t=f"{first_at - started:.2f}"))
                text = ev.get("text") or ""
                assistant_text += text
                buffer += text
                self._append_text(text)
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    if self._process_line(line, turn, fb):
                        lines_done += 1
            elif t == "reasoning":
                text = ev.get("text") or ""
                thoughts += text
                self._append_thought(text)
            elif t == "usage":
                if isinstance(ev.get("usage"), dict):
                    usage = ev["usage"]
            elif t == "error":
                error = ev.get("error")
            elif t in ("end", "done"):
                break
        self._holder = None
        if self._stop.is_set():
            resp = holder.get("response")
            if resp is not None:
                providers.abort_response(resp)
        if buffer.strip() and not self._stop.is_set():
            self._process_line(buffer, turn, fb)
            lines_done += 1
        if error is not None and not self._stop.is_set():
            raise error
        dt = time.time() - started
        if self._stop.is_set() and not assistant_text.strip():
            if self._log:
                self._log.log("warn", "model", self._t("server.stream_aborted"))
            return assistant_text, usage, thoughts
        if self._log:
            self._log.log("info", "model", self._t("server.answer_stream", dt=f"{dt:.1f}",
                                                    chars=len(assistant_text), thoughts=len(thoughts),
                                                    cmds=lines_done))
            if assistant_text.strip():
                self._log.log("debug", "model", self._t("server.raw_answer", text=assistant_text.strip()))
        if usage:
            self._add_usage(usage, str(payload.get("model")))
            if self._log:
                pt, ct, cached = _usage_numbers(usage)
                self._log.log("info", "model", self._t("server.tokens", pt=pt, ct=ct)
                              + (self._t("server.tokens_cached", cached=cached) if cached else ""),
                              usage=usage)
        return assistant_text, usage, thoughts

    def _consume_sync(self, payload: dict, turn: int, fb: list[str]) -> tuple[str, dict | None, str]:
        self._reset_stream_ui()
        started = time.time()
        p = dict(payload)
        p.pop("stream", None)
        p.pop("stream_options", None)
        base = str(self.cfg.get("base_url"))
        key = str(self.cfg.get("api_key"))
        holder: dict = {}
        self._holder = holder
        q: "queue.Queue" = queue.Queue()

        def _worker() -> None:
            try:
                q.put(("ok", providers.chat_once(base, key, p, holder=holder)))
            except providers.ProviderError as e:
                q.put(("error", e))
            except Exception as e:  # noqa: BLE001
                q.put(("error", providers.ProviderError(self._t("server.request_error", error=e))))

        threading.Thread(target=_worker, name="sky-sync", daemon=True).start()
        data: dict | None = None
        err: providers.ProviderError | None = None
        while True:
            if self._stop.is_set():
                # Прерываем долгий обычный запрос: «дёргаем» сокет, чтобы поток чтения проснулся.
                resp = holder.get("response")
                if resp is not None:
                    providers.abort_response(resp)
                break
            self._wait_if_paused()
            try:
                kind, val = q.get(timeout=0.1)
            except queue.Empty:
                continue
            if kind == "ok":
                data = val
            else:
                err = val
            break
        self._holder = None
        if data is None:
            if self._stop.is_set():
                if self._log:
                    self._log.log("warn", "model", self._t("server.request_aborted"))
                return "", None, ""
            if err is not None:
                raise err
            raise providers.ProviderError(self._t("server.no_model_answer"))
        content = data.get("content") or ""
        reasoning = data.get("reasoning") or ""
        usage = data.get("usage") or None
        if reasoning:
            self._append_thought(reasoning)
        if content:
            self._append_text(content)
        lines_done = 0
        if not self._stop.is_set():
            for line in content.split("\n"):
                if self._process_line(line, turn, fb):
                    lines_done += 1
        if self._log:
            self._log.log("info", "model", self._t("server.answer_sync", dt=f"{time.time() - started:.1f}",
                                                    chars=len(content), cmds=lines_done))
            if content.strip():
                self._log.log("debug", "model", self._t("server.raw_answer", text=content.strip()))
        if usage:
            self._add_usage(usage, str(payload.get("model")))
        return content, usage, reasoning

    # ---- основной цикл запуска ---------------------------------------------
    def _make_plan(self, task: str, log: RunLog) -> str:
        """Планировщик: отдельный короткий текстовый вызов модели перед работой.

        Ошибка планировщика не валит задачу — просто работаем без плана.
        """
        if not bool(self.cfg.get("planner_enabled")):
            return ""
        base = str(self.cfg.get("base_url"))
        key = str(self.cfg.get("api_key"))
        model = str(self.cfg.get("planner_model") or "").strip() or self._active_model or str(self.cfg.get("model"))
        payload: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": PLANNER_PROMPT},
                {"role": "user", "content": task},
            ],
            "stream": False,
        }
        try:
            info = providers.find_model(base, model, key)
            if info is None or info.get("supports_temperature"):
                payload["temperature"] = float(self.cfg.get("temperature"))
        except Exception:
            pass
        holder: dict = {}
        with self._lock:
            self._holder = holder
        try:
            log.log("info", "planner", self._t("server.planner_start", model=model))
            data = providers.chat_once(base, key, payload, timeout=60.0, holder=holder)
        except providers.ProviderError as e:
            if not self._stop.is_set():
                log.log("warn", "planner", self._t("server.planner_failed", error=short(e.message or str(e), 200)))
            return ""
        except Exception as e:  # noqa: BLE001
            log.log("warn", "planner", self._t("server.planner_failed", error=short(str(e), 200)))
            return ""
        finally:
            with self._lock:
                if self._holder is holder:
                    self._holder = None
        if self._stop.is_set():
            return ""
        if isinstance(data.get("usage"), dict):
            self._add_usage(data.get("usage"), model)
        content = str(data.get("content") or "").strip()
        if not content:
            return ""
        if len(content) > 2000:
            content = content[:2000].rstrip()
        log.log("info", "planner", self._t("server.planner_ready", plan=short(content, 600)))
        self._tl("plan", text=content, model=model)
        self._set(plan=content)
        return content

    def _run(self, task: str, run_id: str, run_dir: Path, log: RunLog) -> None:
        status = "error"
        err_msg: str | None = None
        max_turns = int(self.cfg.get("max_turns"))
        started = time.time()
        last_turn = 0
        try:
            shot = self._take_shot()
            messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
            feedback = ""
            turn = 0
            self._plan = self._make_plan(task, log)
            while turn < max_turns:
                if self._stop.is_set():
                    break
                self._wait_if_paused()
                if self._stop.is_set():
                    break
                turn += 1
                last_turn = turn
                self._actions_this_turn = 0
                self._limit_noted = False
                self._executed_any = False
                self._turn_actions = []
                self._set(turn=turn, stats={**self._stats, "turns": turn})
                with self._lock:
                    self._stats["turns"] = turn
                self._tl("turn", text=self._t("server.turn_of", turn=turn, max_turns=max_turns))
                log.log("info", "agent", self._t("server.turn_header", turn=turn, max_turns=max_turns))

                w = screen.win()
                try:
                    cursor_raw = w.cursor_pos()
                    active = w.active_window()
                except Exception:
                    cursor_raw, active = None, None
                cursor: tuple[int, int] | None = None
                cursor_hidden = False
                if cursor_raw is not None:
                    left, top, width, height = shot.rect
                    rx, ry = cursor_raw
                    if left <= rx < left + width and top <= ry < top + height:
                        ix, iy = shot.to_image(rx, ry)
                        cursor = (int(round(ix)), int(round(iy)))
                    else:
                        cursor_hidden = True
                try:
                    held = inp().state()
                except Exception:
                    held = {"keys": [], "mouse": []}
                ctx = build_context(
                    task=task, turn=turn, max_turns=max_turns,
                    shot_w=shot.sw, shot_h=shot.sh,
                    active_window=active, cursor=cursor, cursor_hidden=cursor_hidden,
                    monitor=shot.monitor, monitors=shot.monitors, monitor_pin=self._monitor_pin,
                    monitors_visited=self._monitors_visited,
                    held=held,
                    feedback=feedback, notes=self._notes, answers=self._answers,
                    plan=self._plan,
                    dry_run=self._dry_run,
                    remaining_actions=int(self.cfg.get("max_actions_per_turn") or 8),
                )
                content: list[dict] = [{"type": "text", "text": ctx}]
                if self._inspect:
                    ins = self._inspect
                    self._inspect = None
                    content.append({"type": "text", "text": ins["note"]})
                    content.append({"type": "image_url", "image_url": {"url": ins["data_url"]}})
                content.append({"type": "image_url", "image_url": {"url": shot.data_url}})
                messages.append({"role": "user", "content": content})

                fb: list[str] = []
                self._reset_stream_ui()
                assistant_text, _usage, _thoughts = self._stream_turn(messages, turn, fb)
                messages.append({"role": "assistant", "content": assistant_text.strip() or "(no commands)"})

                if self._done:
                    break
                if self._stop.is_set():
                    break

                shot, changed = self._settle_and_shot(shot)
                if self._stop.is_set():
                    break
                fb.append("Screen after your commands: " + ("changed." if changed else "did not change noticeably."))
                # --- защита от «зума без действий»: лишние inspect жгут токены ---
                if self._turn_actions:
                    if all(x == "inspect" for x in self._turn_actions):
                        self._inspect_only_turns += 1
                    else:
                        self._inspect_only_turns = 0
                if self._inspect_only_turns == 1:
                    fb.append("You only zoomed in without acting this turn. If the previous real action already "
                              "did the job and the goal is visible, reply ONLY `done \"summary\"`. Otherwise act now.")
                elif self._inspect_only_turns >= 2:
                    fb.append(f"You have only zoomed in for {self._inspect_only_turns} turns in a row without "
                              f"acting — zooming is not progress. Issue the real command now, or reply ONLY "
                              f"`done \"summary\"` if the task is already complete.")
                if self._inspect_total >= 5:
                    fb.append(f"Zoom budget: you already used {self._inspect_total} inspect calls in this run. "
                              f"Do not inspect again unless absolutely necessary.")
                feedback = "\n".join(f"- {x}" for x in fb if x) or "- (no commands were executed)"
                if len(feedback) > 6000:
                    feedback = feedback[:6000] + "\n...(truncated)"
                self._last_feedback = feedback
                self._set(last_feedback=feedback)

            if self._stop.is_set():
                status = "stopped"
                log.log("warn", "agent", self._t("server.stopped_by_user"))
            elif self._done:
                status = "done"
                log.log("info", "agent", self._t("server.task_done", text=short(self._result or "", 400)))
            else:
                status = "done"
                if self._result is None:
                    self._result = self._t("server.turn_limit_result", max_turns=max_turns)
                    log.log("warn", "agent", self._t("server.turn_limit", max_turns=max_turns))
                    self._tl("info", text=self._result)
        except providers.ProviderError as e:
            status = "error"
            err_msg = e.message + (f" — {short(e.detail, 200)}" if e.detail and e.detail.lower() not in e.message.lower() else "")
            log.log("error", "model", self._t("server.model_error", error=err_msg), status=e.status, detail=e.detail)
            self._tl("error", text=err_msg)
        except Exception as e:  # noqa: BLE001
            status = "error"
            err_msg = self._t("server.internal_error", error=e)
            log.log("error", "system", err_msg, traceback=traceback.format_exc())
            self._tl("error", text=err_msg)
        finally:
            try:
                inp().release_all()
            except Exception:
                pass
            with self._lock:
                self._stats["turns"] = last_turn
                self._stats["actions"] = self._action_count
                stats = dict(self._stats)
            elapsed = time.time() - started
            result = None
            if self._result is not None and status in ("done",):
                result = {"ok": bool(self._done), "text": self._result}
            elif status == "stopped":
                result = {"ok": False, "text": self._result or self._t("server.stopped_by_user")}
            self._pending = None
            self._holder = None
            self.bus.emit({"type": "pending", "pending": None})
            self._set(
                status=status, error=err_msg, result=result, pending=None, stats=stats,
                finished_at=time.time(), stream_text="", thoughts="",
            )
            summary = {
                "run_id": run_id, "status": status, "task": task, "kind": "task",
                "result": result, "error": err_msg, "turns": last_turn,
                "actions": self._action_count, "action_edits": None,
                "prompt_tokens": stats["prompt_tokens"], "completion_tokens": stats["completion_tokens"],
                "cost": stats["cost"] if stats["cost_known"] else None,
                "elapsed": round(elapsed, 2), "model": self._active_model or str(self.cfg.get("model")),
                "dry_run": self._dry_run, "finished_at": time.time(),
            }
            summary.pop("action_edits", None)
            try:
                (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
            log.log("info", "system", self._t("server.session_done", status=status, turns=last_turn,
                                              actions=self._action_count, elapsed=f"{elapsed:.1f}"))
            # финальное событие для UI
            self.bus.emit({"type": "finished", "status": status, "result": result, "error": err_msg})
            self._thread = None
            log.close()

    # ---- запуск пресета (макрос, без нейросети) ----------------------------
    def _run_preset(self, preset: dict, run_id: str, run_dir: Path, log: RunLog) -> None:
        status = "error"
        err_msg: str | None = None
        started = time.time()
        last_turn = 0
        name = str(preset.get("name") or self._t("server.preset_default_name")).strip() \
            or self._t("server.preset_default_name")
        steps = [str(x).strip() for x in (preset.get("steps") or []) if str(x).strip()]
        try:
            delay_ms = max(0, min(10000, int(preset.get("delay_ms") or 0)))
        except (TypeError, ValueError):
            delay_ms = 0
        total = len(steps)
        failed = 0
        # монитор, на котором записан пресет: снимаем именно его, иначе клики уезжают не туда
        pm = preset.get("monitor")
        if isinstance(pm, int) and not isinstance(pm, bool) and pm >= 1:
            self._preset_monitor = pm
            self._monitor_pin = pm
        try:
            self._take_shot()
            self._tl("turn", text=self._t("server.preset_tl", name=name, steps=total))
            log.log("info", "agent", self._t("server.preset_header", name=name, steps=total, delay=delay_ms))
            try:
                grid = preset.get("shot_size")
                grid = (int(grid[0]), int(grid[1])) if isinstance(grid, (list, tuple)) and len(grid) == 2 else None
            except (TypeError, ValueError):
                grid = None
            if grid:
                cur = self._shot
                if cur is not None and (cur.sw, cur.sh) != grid:
                    log.log("info", "agent", self._t("server.preset_grid", gw=grid[0], gh=grid[1],
                                                     sw=cur.sw, sh=cur.sh))
            for i, line in enumerate(steps):
                if self._stop.is_set():
                    break
                self._wait_if_paused()
                if self._stop.is_set():
                    break
                cmd = parse_line(line, self._lang())
                if cmd is None:
                    continue
                if cmd.name in ("done", "inspect"):
                    # служебные команды нейросети в пресете не нужны
                    continue
                turn = i + 1
                last_turn = turn
                self._actions_this_turn = 0
                self._limit_noted = False
                self._executed_any = False
                self._turn_actions = []
                self._set(turn=turn, stats={**self._stats, "turns": turn})
                with self._lock:
                    self._stats["turns"] = turn
                if i > 0 and delay_ms > 0:
                    self._sleep(delay_ms / 1000.0)
                    if self._stop.is_set():
                        break
                with self._lock:
                    before = len(self.timeline)
                fb: list[str] = []
                run_line = line
                if grid:
                    cur = self._shot
                    if cur is not None and (cur.sw, cur.sh) != grid:
                        sx, sy = cur.sw / float(grid[0]), cur.sh / float(grid[1])
                        run_line = _scale_step_line(line, sx, sy, cur.sw, cur.sh)
                self._process_line(run_line, turn, fb)
                with self._lock:
                    new_entries = [dict(e) for e in self.timeline[before:]]
                bad = [e for e in new_entries if e.get("kind") == "action" and e.get("status") == "fail"]
                if bad:
                    failed += 1
                    log.log("warn", "agent", self._t(
                        "server.preset_step_failed", i=i + 1, total=total, line=short(line, 120),
                        detail=short(str(bad[-1].get("detail") or ""), 160)))
            if self._stop.is_set():
                status = "stopped"
                self._result = self._t("server.preset_stopped", name=name)
                log.log("warn", "agent", self._t("server.stopped_by_user"))
            else:
                status = "done"
                self._done = True
                if failed:
                    self._result = self._t("server.preset_done_errors", name=name, failed=failed, total=total)
                else:
                    self._result = self._t("server.preset_done", name=name, steps=total)
                log.log("info", "agent", self._t("server.preset_finished", result=short(self._result, 300)))
                self._tl("done", text=self._result, ok=(failed == 0))
            if not self._stop.is_set():
                try:
                    self._take_shot()
                except Exception:
                    pass
        except Exception as e:  # noqa: BLE001
            status = "error"
            err_msg = self._t("server.preset_error", error=e)
            log.log("error", "system", err_msg, traceback=traceback.format_exc())
            self._tl("error", text=err_msg)
        finally:
            try:
                inp().release_all()
            except Exception:
                pass
            with self._lock:
                self._stats["turns"] = last_turn
                self._stats["actions"] = self._action_count
                stats = dict(self._stats)
            elapsed = time.time() - started
            result = None
            if status == "done" and self._result is not None:
                result = {"ok": failed == 0, "text": self._result}
            elif status == "stopped":
                result = {"ok": False, "text": self._result or self._t("server.stopped_by_user")}
            if result and status == "done":
                self._speak(str(result.get("text") or ""))
            self._pending = None
            self._holder = None
            self.bus.emit({"type": "pending", "pending": None})
            self._set(
                status=status, error=err_msg, result=result, pending=None, stats=stats,
                finished_at=time.time(), stream_text="", thoughts="",
            )
            summary = {
                "run_id": run_id, "status": status, "kind": "preset",
                "task": self._t("server.preset_name", name=name),
                "preset_id": preset.get("id"), "preset_name": name, "steps": total, "failed_steps": failed,
                "result": result, "error": err_msg, "turns": last_turn,
                "actions": self._action_count,
                "prompt_tokens": stats["prompt_tokens"], "completion_tokens": stats["completion_tokens"],
                "cost": stats["cost"] if stats["cost_known"] else None,
                "elapsed": round(elapsed, 2), "model": "",
                "dry_run": self._dry_run, "finished_at": time.time(),
            }
            try:
                (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
            log.log("info", "system", self._t("server.session_done_preset", status=status, steps=total,
                                              actions=self._action_count, elapsed=f"{elapsed:.1f}"))
            self.bus.emit({"type": "finished", "status": status, "result": result, "error": err_msg})
            self._thread = None
            log.close()
