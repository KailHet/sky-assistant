# -*- coding: utf-8 -*-
"""Веб-сервер Sky: статика, JSON API и SSE-поток событий."""

from __future__ import annotations

import json
import mimetypes
import queue
import re
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import VERSION, i18n, providers, screen
from . import backup, updater
from .agent import AgentController, runs_dir
from .bus import Bus
from .commands import ACTION_CATALOG
from .config import Config
from .presets import delete_preset, find_preset, load_presets, save_preset
from .triggers import PresetTriggers
from .voice import VoiceListener, list_input_devices, model_ready

STATIC_DIR = Path(__file__).resolve().parent / "static"
_SAFE = re.compile(r"^[A-Za-z0-9._\-]+$")


class App:
    def __init__(self, cfg: Config, bus: Bus, agent: AgentController) -> None:
        self.cfg = cfg
        i18n.set_language(i18n.ui_language(cfg))
        self.bus = bus
        self.agent = agent
        self.hotkeys: dict = {"stop": False, "pause": False}
        self.shutdown_event = threading.Event()
        self.voice = VoiceListener(cfg, bus, agent)
        self.triggers = PresetTriggers(cfg, agent, bus)
        self.triggers.start()
        self.restart_event = threading.Event()
        self.server = None
        self.last_update: dict | None = None

    def attach_hotkeys(self, hotkeys) -> None:
        """Подключить глобальные горячие клавиши (Hotkeys) для триггеров пресетов."""
        if hotkeys is not None:
            self.hotkeys = {
                "stop": bool(getattr(hotkeys, "stop_ok", False)),
                "pause": bool(getattr(hotkeys, "pause_ok", False)),
                "stop_combo": getattr(hotkeys, "stop_combo", "") or "F12",
                "pause_combo": getattr(hotkeys, "pause_combo", "") or "Ctrl+Alt+P",
            }
        self.triggers.attach_hotkeys(hotkeys)

    def refresh_triggers(self) -> None:
        try:
            self.triggers.refresh()
        except Exception:  # noqa: BLE001
            pass

    def request_restart(self, delay: float = 1.2) -> None:
        """Запросить перезапуск сервера (после установки обновления)."""
        self.restart_event.set()

        def _shutdown() -> None:
            try:
                if self.server is not None:
                    self.server.shutdown()
                else:
                    self.shutdown_event.set()
            except Exception:  # noqa: BLE001
                pass

        threading.Timer(max(0.0, delay), _shutdown).start()

    def shutdown(self) -> None:
        self.shutdown_event.set()
        try:
            self.triggers.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.voice.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.agent.shutdown()
        except Exception:  # noqa: BLE001
            pass

    def sync_voice(self, prev: dict) -> None:
        """Приводит голосовой модуль в соответствие с настройками после /api/config."""
        try:
            v = self.voice
            want = bool(self.cfg.get("voice_enabled"))
            st = v.status()
            running = bool(st.get("running"))
            dev_changed = str(prev.get("voice_device") or "") != str(self.cfg.get("voice_device") or "")
            engine_changed = (
                str(prev.get("voice_engine") or "vosk") != str(self.cfg.get("voice_engine") or "vosk")
                or str(prev.get("voice_model") or "") != str(self.cfg.get("voice_model") or "")
            )
            if want and not running:
                if not prev.get("voice_enabled") or st.get("state") == "off":
                    v.start()
            elif not want and running:
                v.stop()
            elif want and running and (dev_changed or engine_changed):
                v.restart()
            else:
                v._emit()
        except Exception:  # noqa: BLE001
            pass


class Handler(BaseHTTPRequestHandler):
    server_version = "Sky/" + VERSION
    protocol_version = "HTTP/1.1"
    app: App  # заполняется в make_server

    # ---- утилиты -----------------------------------------------------------
    def log_message(self, fmt, *args) -> None:  # тише в консоли
        return

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _json(self, data, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400, **extra) -> None:
        self._json({"ok": False, "error": message, **extra}, status=status)

    def _body_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > 2_000_000:
            raise ValueError("Слишком большое тело запроса")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            raise ValueError("Тело запроса не JSON")
        return data if isinstance(data, dict) else {}

    def _serve_file(self, path: Path, ctype: str | None = None) -> None:
        try:
            if not path.is_file():
                self._error("Файл не найден", 404)
                return
            data = path.read_bytes()
        except OSError:
            self._error("Не удалось прочитать файл", 500)
            return
        if ctype is None:
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if path.suffix in (".html", ".css", ".js", ".svg"):
                ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    # ---- GET ---------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            try:
                self._error(f"Внутренняя ошибка сервера: {e}", 500)
            except Exception:
                pass

    def _route_get(self) -> None:
        app = self.app
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._serve_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            ico = STATIC_DIR / "favicon.svg"
            if ico.is_file():
                self._serve_file(ico, "image/svg+xml")
            else:
                self._send(204, b"", "image/x-icon")
            return
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if not _SAFE.match(name) or name.startswith("."):
                self._error("Недопустимое имя файла", 400)
                return
            self._serve_file(STATIC_DIR / name)
            return
        if path.startswith("/shots/"):
            parts = path[len("/shots/"):].split("/")
            if len(parts) != 2 or not all(_SAFE.match(p) and not p.startswith(".") for p in parts):
                self._error("Недопустимый путь", 400)
                return
            run_id, fname = parts
            self._serve_file(runs_dir() / run_id / "shots" / fname)
            return
        if path == "/api/i18n":
            # строки интерфейса на выбранном языке; язык — из ?lang=, настройки ui_language или Accept-Language
            req_lang = (qs.get("lang") or [""])[0].strip() or str(app.cfg.get("ui_language") or "auto")
            lang = i18n.resolve_language(req_lang, self.headers.get("Accept-Language"))
            self._json({
                "ok": True, "lang": lang, "default": i18n.DEFAULT_LANGUAGE,
                "languages": i18n.available_languages(),
                "strings": i18n.load(lang),
                "fallback": i18n.load(i18n.DEFAULT_LANGUAGE),
            })
            return
        if path == "/api/state":
            snap = app.agent.snapshot()
            self._json({
                "ok": True, "version": VERSION, "state": snap["state"], "logs": snap["logs"],
                "config": app.cfg.public(), "hotkeys": app.hotkeys, "voice": app.voice.status(),
                "triggers": app.triggers.status(),
            })
            return
        if path == "/api/export":
            include_key = (qs.get("key") or ["0"])[0].strip().lower() in ("1", "true", "yes")
            data = backup.build_export(app.cfg, include_key=include_key)
            body = json.dumps(data, ensure_ascii=False, indent=2, default=str).encode("utf-8")
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self._send(200, body, "application/json; charset=utf-8", {
                "Content-Disposition": f'attachment; filename="sky-settings-{stamp}.json"',
            })
            return
        if path == "/api/update/check":
            q_url = (qs.get("url") or [""])[0].strip() or None
            info = updater.check_for_update(app.cfg, q_url)
            app.last_update = info
            self._json(info)
            return
        if path == "/api/voice/status":
            self._json({"ok": True, "voice": app.voice.status()})
            return
        if path == "/api/presets":
            try:
                mons = [{"index": int(m.get("index") or i + 1), "width": int(m.get("width") or 0),
                         "height": int(m.get("height") or 0), "primary": bool(m.get("primary"))}
                        for i, m in enumerate(screen.list_monitors() or [])]
            except Exception:
                mons = []
            self._json({
                "ok": True, "presets": load_presets(),
                "last_actions": app.agent.last_actions(), "last_meta": app.agent.last_actions_meta(),
                "monitors": mons, "agent_active": app.agent.is_active(),
                "actions": ACTION_CATALOG, "triggers": app.triggers.status(),
            })
            return
        if path == "/api/voice/devices":
            self._json({"ok": True, "devices": list_input_devices(), "model_ready": model_ready()})
            return
        if path == "/api/screen/shot":
            # скриншот для «пипетки» координат в редакторе пресета
            raw_m = (qs.get("monitor") or [""])[0].strip().lower()
            pin = None
            if raw_m and raw_m not in ("auto", "0", "none", "авто"):
                try:
                    pin = int(raw_m)
                except ValueError:
                    pin = None
            try:
                monitors = screen.list_monitors() or []
            except Exception:
                monitors = []
            mon = screen.pick_monitor(pin, monitors) if monitors else None
            rect = screen.monitor_rect(mon) if (mon is not None and len(monitors) > 1) else None
            shot = screen.capture(max_side=int(app.cfg.get("screenshot_max_side")),
                                  quality=int(app.cfg.get("jpeg_quality")), rect=rect)
            self._json({
                "ok": True, "data_url": shot.data_url, "width": shot.sw, "height": shot.sh,
                "monitor": mon.get("index") if mon else None, "rect": list(shot.rect),
                "monitors": [{"index": m.get("index"), "width": m.get("width"), "height": m.get("height"),
                              "primary": bool(m.get("primary"))} for m in monitors],
            })
            return
        if path == "/api/events":
            self._sse()
            return
        if path == "/api/config":
            self._json({"ok": True, "config": app.cfg.public()})
            return
        if path == "/api/models":
            force = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            key = str(app.cfg.get("api_key") or "")
            # если ключ передан в query (для проверки «до сохранения») — не используем
            try:
                data = providers.fetch_models(str(app.cfg.get("base_url")), key, force=force)
                self._json({"ok": True, **data})
            except providers.ProviderError as e:
                self._error(e.message, 502, detail=e.detail, models=[])
            return
        if path == "/api/runs":
            self._json({"ok": True, "runs": self._list_runs()})
            return
        m = re.match(r"^/api/runs/([A-Za-z0-9._\-]+)/log$", path)
        if m:
            run_id = m.group(1)
            log_path = runs_dir() / run_id / "session.jsonl"
            if not log_path.is_file():
                self._error("Лог не найден", 404)
                return
            entries = []
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            entries.append(json.loads(line))
                        except Exception:
                            pass
            except OSError as e:
                self._error(f"Не удалось прочитать лог: {e}", 500)
                return
            self._json({"ok": True, "run_id": run_id, "entries": entries})
            return
        m = re.match(r"^/api/runs/([A-Za-z0-9._\-]+)$", path)
        if m:
            run_id = m.group(1)
            d = runs_dir() / run_id
            if not d.is_dir():
                self._error("Запуск не найден", 404)
                return
            out: dict = {"run_id": run_id}
            for name in ("meta.json", "summary.json"):
                try:
                    out[name[:-5]] = json.loads((d / name).read_text(encoding="utf-8"))
                except Exception:
                    out[name[:-5]] = None
            self._json({"ok": True, **out})
            return
        self._error("Не найдено", 404)

    def _list_runs(self) -> list[dict]:
        out: list[dict] = []
        base = runs_dir()
        try:
            dirs = [p for p in base.iterdir() if p.is_dir()]
        except OSError:
            return out
        for d in dirs:
            meta = summary = None
            try:
                meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            except Exception:
                pass
            try:
                summary = json.loads((d / "summary.json").read_text(encoding="utf-8"))
            except Exception:
                pass
            if meta is None and summary is None:
                continue
            out.append({
                "run_id": d.name,
                "task": (meta or {}).get("task") or (summary or {}).get("task") or "",
                "model": (meta or {}).get("model") or (summary or {}).get("model") or "",
                "dry_run": bool((meta or {}).get("dry_run")),
                "started_at": (meta or {}).get("started_at") or (summary or {}).get("finished_at") or 0,
                "status": (summary or {}).get("status") or "running",
                "turns": (summary or {}).get("turns"),
                "actions": (summary or {}).get("actions"),
                "result": (summary or {}).get("result"),
                "error": (summary or {}).get("error"),
                "has_log": (d / "session.jsonl").is_file(),
            })
        out.sort(key=lambda r: r.get("started_at") or 0, reverse=True)
        return out[:100]

    # ---- SSE ---------------------------------------------------------------
    def _sse(self) -> None:
        app = self.app
        q = app.bus.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 1500\n\n")
            snap = app.agent.snapshot()
            initial = {"type": "snapshot", "state": snap["state"], "logs": snap["logs"], "config": app.cfg.public(),
                       "hotkeys": app.hotkeys, "voice": app.voice.status(), "version": VERSION}
            self.wfile.write(b"data: " + json.dumps(initial, ensure_ascii=False, default=str).encode("utf-8") + b"\n\n")
            self.wfile.flush()
            self.close_connection = True
            while not app.shutdown_event.is_set():
                try:
                    ev = q.get(timeout=10.0)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                payload = json.dumps(ev, ensure_ascii=False, default=str).encode("utf-8")
                self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass
        finally:
            app.bus.unsubscribe(q)

    # ---- POST --------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        try:
            self._route_post()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        except ValueError as e:
            try:
                self._error(str(e), 400)
            except Exception:
                pass
        except (RuntimeError, providers.ProviderError) as e:
            try:
                self._error(str(e), 409)
            except Exception:
                pass
        except Exception as e:  # noqa: BLE001
            try:
                self._error(f"Внутренняя ошибка сервера: {e}", 500)
            except Exception:
                pass

    def _route_post(self) -> None:
        app = self.app
        path = urlparse(self.path).path
        body = self._body_json()

        if path == "/api/config":
            patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
            patch = {k: v for k, v in patch.items() if k in app.cfg.snapshot() or k == "api_key"}
            prev = app.cfg.snapshot()
            try:
                pub = app.cfg.update(patch)
            except ValueError as e:
                self._error(str(e), 400)
                return
            i18n.set_language(i18n.ui_language(app.cfg))
            if not app.agent.is_active():
                app.agent._set(model=str(app.cfg.get("model")), max_turns=int(app.cfg.get("max_turns")))
            app.bus.emit({"type": "config", "config": pub})
            app.sync_voice(prev)
            self._json({"ok": True, "config": pub})
            return

        if path == "/api/voice/start":
            pub = app.cfg.update({"voice_enabled": True})
            app.bus.emit({"type": "config", "config": pub})
            st = app.voice.start()
            self._json({"ok": True, "voice": st})
            return

        if path == "/api/voice/stop":
            pub = app.cfg.update({"voice_enabled": False})
            app.bus.emit({"type": "config", "config": pub})
            app.voice.stop()
            self._json({"ok": True, "voice": app.voice.status()})
            return

        if path == "/api/key/check":
            key = str(body.get("api_key") or "").strip()
            base = str(body.get("base_url") or app.cfg.get("base_url"))
            if not key or "•" in key or key.startswith("…"):
                key = str(app.cfg.get("api_key") or "")
            res = providers.check_key(base, key)
            self._json({"ok": True, **res})
            return

        if path == "/api/tts/models":
            key = str(body.get("api_key") or "").strip()
            if not key or "•" in key or key.startswith("…"):
                key = str(app.cfg.get("tts_api_key") or app.cfg.get("api_key") or "")
            base = str(body.get("base_url") or "").strip()
            if not (base.startswith("http://") or base.startswith("https://")):
                base = str(app.cfg.get("tts_base_url") or app.cfg.get("base_url") or "")
            if not base:
                self._error(i18n.t("server.tts_api_no_url"), 400, models=[])
                return
            try:
                data = providers.fetch_all_models(base.rstrip("/"), key)
                self._json({"ok": True, **data})
            except providers.ProviderError as e:
                self._error(e.message, 502, detail=e.detail, models=[])
            return

        if path == "/api/start":
            task = str(body.get("task") or "")
            dry = bool(body.get("dry_run"))
            res = app.agent.start(task, dry_run=dry)
            self._json({"ok": True, **res})
            return

        if path == "/api/presets/save":
            data = body.get("preset") if isinstance(body.get("preset"), dict) else body
            if not isinstance(data, dict):
                raise ValueError("Некорректный пресет")
            pr = save_preset(data)
            app.refresh_triggers()
            self._json({"ok": True, "preset": pr, "presets": load_presets()})
            return

        if path == "/api/presets/delete":
            pid = str(body.get("id") or "").strip()
            if not pid:
                raise ValueError("Не указан id пресета")
            if not delete_preset(pid):
                self._error("Пресет не найден", 404)
                return
            app.refresh_triggers()
            self._json({"ok": True, "presets": load_presets()})
            return

        if path == "/api/presets/run":
            key = str(body.get("id") or body.get("name") or "").strip()
            preset = find_preset(load_presets(), key) if key else None
            if preset is None:
                raise ValueError("Пресет не найден — укажите id или название")
            variables = body.get("variables") if isinstance(body.get("variables"), dict) else (
                body.get("vars") if isinstance(body.get("vars"), dict) else None)
            res = app.agent.start_preset(preset, dry_run=bool(body.get("dry_run")), variables=variables)
            self._json({"ok": True, **res, "preset": preset})
            return

        if path == "/api/import":
            prev = app.cfg.snapshot()
            data = body.get("data") if isinstance(body.get("data"), dict) and "config" not in body else body
            res = backup.apply_import(app.cfg, data, mode=str(body.get("mode") or "merge"))
            i18n.set_language(i18n.ui_language(app.cfg))
            if not app.agent.is_active():
                app.agent._set(model=str(app.cfg.get("model")), max_turns=int(app.cfg.get("max_turns")))
            app.bus.emit({"type": "config", "config": res["config"]})
            app.sync_voice(prev)
            app.refresh_triggers()
            self._json({"ok": True, **res})
            return

        if path == "/api/update/apply":
            url = str(body.get("url") or "").strip() or str((app.last_update or {}).get("url") or "").strip()
            res = updater.apply_update(app.cfg, url or None)
            if res.get("ok"):
                app.request_restart(1.5)
            self._json(res)
            return

        if path == "/api/restart":
            app.request_restart(0.8)
            self._json({"ok": True})
            return

        if path == "/api/stop":
            self._json({"ok": True, "stopped": app.agent.stop()})
            return

        if path == "/api/pause":
            self._json({"ok": True, "paused": app.agent.pause()})
            return

        if path == "/api/resume":
            self._json({"ok": True, "resumed": app.agent.resume()})
            return

        if path == "/api/answer":
            app.agent.answer(str(body.get("text") or ""))
            self._json({"ok": True})
            return

        if path == "/api/confirm":
            app.agent.confirm(bool(body.get("allow")))
            self._json({"ok": True})
            return

        self._error("Не найдено", 404)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host: str, port: int, app: App) -> _Server:
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = _Server((host, port), handler)
    app.server = srv
    return srv
