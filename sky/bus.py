# -*- coding: utf-8 -*-
"""Шина событий для веб-интерфейса (SSE) и журнал сессии (JSONL)."""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path


class Bus:
    """Раздаёт события JSON всем подключённым SSE-клиентам."""

    def __init__(self) -> None:
        self._subs: set[queue.Queue] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4000)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def emit(self, event: dict) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                # медленный клиент — выкидываем самое старое событие
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                except queue.Full:
                    pass


def _decode_console(text: str) -> str:
    enc = (getattr(sys.stdout, "encoding", None) or "utf-8").lower()
    try:
        return text.encode(enc, errors="replace").decode(enc, errors="replace")
    except Exception:
        return text


class RunLog:
    """Пишет подробные логи хода в session.jsonl и рассылает их в UI."""

    def __init__(self, run_dir: Path, bus: Bus, run_id: str) -> None:
        self.run_dir = Path(run_dir)
        self.bus = bus
        self.run_id = run_id
        self.path = self.run_dir / "session.jsonl"
        self._f = open(self.path, "a", encoding="utf-8")
        self._lock = threading.Lock()
        self._seq = 0
        self.recent: deque = deque(maxlen=400)

    def log(self, level: str, cat: str, msg: str, **data) -> dict:
        with self._lock:
            self._seq += 1
            entry = {
                "seq": self._seq,
                "ts": time.time(),
                "clock": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "level": level,      # debug | info | warn | error
                "cat": cat,          # agent | model | action | screen | exec | user | system
                "msg": msg,
            }
            if data:
                entry["data"] = data
            try:
                self._f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
                self._f.flush()
            except Exception:
                pass
            self.recent.append(entry)
        self.bus.emit({"type": "log", "entry": entry})
        self._console(entry)
        return entry

    @staticmethod
    def _console(entry: dict) -> None:
        if entry["level"] == "debug":
            return
        line = f"[{entry['clock'][:8]}] [{entry['cat']}] {entry['msg']}"
        try:
            print(_decode_console(line), flush=True)
        except Exception:
            pass

    def close(self) -> None:
        try:
            self._f.close()
        except Exception:
            pass
