# -*- coding: utf-8 -*-
"""Триггеры пресетов: глобальные горячие клавиши и расписание.

Триггеры хранятся в самом пресете (поле ``triggers``) и задаются в редакторе:

    hotkey ctrl+alt+1          — запуск пресета по горячей клавише
    schedule 09:00             — каждый день в 09:00
    schedule 09:00 mon-fri     — по будням

Горячие клавиши регистрируются через ``Hotkeys.set_dynamic`` (если модуль
горячих клавиш доступен), расписание проверяет фоновый поток раз в несколько
секунд. Если агент в этот момент занят — триггер пропускается с записью в лог.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from . import i18n
from .presets import find_preset, load_presets


class PresetTriggers:
    """Менеджер триггеров пресетов (горячие клавиши + расписание)."""

    def __init__(self, cfg, agent, bus, hotkeys=None, log=None) -> None:
        self.cfg = cfg
        self.agent = agent
        self.bus = bus
        self.hotkeys = hotkeys
        self._log = log
        self._lock = threading.RLock()
        self._hotkey_map: dict[str, dict] = {}     # combo.lower() -> preset
        self._schedule_map: list[dict] = []        # [{preset, time, days}]
        self._fired: set[str] = set()              # "YYYY-MM-DD HH:MM|preset_id"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error = ""

    # ---- настройка ------------------------------------------------------
    def attach_hotkeys(self, hotkeys) -> None:
        """Подключить модуль глобальных горячих клавиш (Hotkeys) и обновить триггеры."""
        self.hotkeys = hotkeys
        self.refresh()

    def start(self) -> None:
        """Запустить фоновый поток расписания (идемпотентно)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="sky-triggers", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)

    # ---- обновление списка триггеров -------------------------------------
    def refresh(self) -> None:
        """Перечитать пресеты и перерегистрировать горячие клавиши."""
        try:
            presets = load_presets()
        except Exception:  # noqa: BLE001
            presets = []
        hmap: dict[str, dict] = {}
        smap: list[dict] = []
        for pr in presets:
            for trg in pr.get("triggers") or []:
                kind = str(trg.get("type") or "")
                if kind == "hotkey":
                    combo = str(trg.get("combo") or "").strip()
                    if combo and combo.lower() not in hmap:
                        hmap[combo.lower()] = {"combo": combo, "preset": pr}
                elif kind == "schedule":
                    tm = str(trg.get("time") or "").strip()
                    if tm:
                        smap.append({"preset": pr, "time": tm, "days": list(trg.get("days") or [])})
        with self._lock:
            self._hotkey_map = hmap
            self._schedule_map = smap
        hk = self.hotkeys
        if hk is not None:
            specs = []
            for key, item in hmap.items():
                pr = item["preset"]

                def cb(p=pr):
                    self._fire(p, "hotkey")

                specs.append((item["combo"], cb))
            try:
                hk.set_dynamic(specs)
            except Exception as e:  # noqa: BLE001
                self._last_error = str(e)
                self._log_msg(i18n.tr(self.cfg, "server.trigger_error", error=str(e)), "warn")

    # ---- состояние -------------------------------------------------------
    def status(self) -> dict:
        hk_status: dict[str, bool] = {}
        hk = self.hotkeys
        if hk is not None:
            try:
                hk_status = dict(hk.dynamic_status() or {})
            except Exception:  # noqa: BLE001
                hk_status = {}
        hotkeys_out = []
        with self._lock:
            for item in self._hotkey_map.values():
                combo = item["combo"]
                ok = bool(hk_status.get(combo, False)) if hk is not None else False
                hotkeys_out.append({
                    "combo": combo, "ok": ok, "registered": hk is not None,
                    "preset_id": item["preset"].get("id"), "preset_name": item["preset"].get("name"),
                })
            schedules_out = [{
                "preset_id": s["preset"].get("id"), "preset_name": s["preset"].get("name"),
                "time": s["time"], "days": list(s.get("days") or []),
            } for s in self._schedule_map]
        return {
            "hotkeys": hotkeys_out,
            "schedules": schedules_out,
            "available": hk is not None,
            "error": self._last_error,
        }

    # ---- запуск ----------------------------------------------------------
    def _log_msg(self, msg: str, level: str = "info") -> None:
        entry = {"seq": 0, "ts": time.time(), "clock": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                 "level": level, "cat": "trigger", "msg": msg}
        try:
            self.bus.emit({"type": "log", "entry": entry})
        except Exception:  # noqa: BLE001
            pass
        if self._log:
            try:
                self._log.log(level, "trigger", msg)
            except Exception:  # noqa: BLE001
                pass

    def _fire(self, preset: dict, reason: str) -> bool:
        """Запустить пресет по триггеру (в отдельном потоке, если агент занят — пропустить)."""
        if not isinstance(preset, dict):
            return False
        name = str(preset.get("name") or preset.get("id") or "?")
        if self.agent.is_active():
            self._log_msg(i18n.tr(self.cfg, "server.trigger_busy", name=name, reason=reason), "warn")
            return False
        try:
            # пресет мог измениться с момента refresh — берём свежую версию по id
            fresh = find_preset(load_presets(), str(preset.get("id") or "")) or preset
            self._log_msg(i18n.tr(self.cfg, "server.trigger_start", name=name, reason=reason))
            self.agent.start_preset(fresh, dry_run=False)
            return True
        except Exception as e:  # noqa: BLE001
            self._log_msg(i18n.tr(self.cfg, "server.trigger_failed", name=name, error=str(e)), "error")
            return False

    def _fire_async(self, preset: dict, reason: str) -> None:
        threading.Thread(target=self._fire, args=(preset, reason), name="sky-trigger", daemon=True).start()

    # ---- расписание ------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.wait(5.0):
            try:
                self._tick(datetime.now())
            except Exception as e:  # noqa: BLE001
                self._last_error = str(e)

    def _tick(self, now: datetime | None = None) -> list[str]:
        """Проверить расписание на текущую минуту; вернуть id запущенных пресетов."""
        now = now or datetime.now()
        hm = now.strftime("%H:%M")
        day = now.isoweekday()
        stamp = now.strftime("%Y-%m-%d ") + hm
        fired: list[str] = []
        with self._lock:
            schedules = list(self._schedule_map)
        # чистим старые отметки о срабатывании
        if len(self._fired) > 500:
            self._fired = {x for x in self._fired if x.startswith(now.strftime("%Y-%m-%d"))}
        for item in schedules:
            if item["time"] != hm:
                continue
            days = item.get("days") or []
            if days and day not in days:
                continue
            pr = item["preset"]
            key = stamp + "|" + str(pr.get("id"))
            with self._lock:
                if key in self._fired:
                    continue
                self._fired.add(key)
            if self._fire(pr, "schedule " + hm):
                fired.append(str(pr.get("id")))
        return fired
