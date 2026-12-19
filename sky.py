#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Sky — ИИ-агент, который управляет компьютером Windows через нейросеть.

Запуск:  python sky.py [--port 8765] [--no-browser] [--no-hotkeys]
Открывает веб-интерфейс в браузере: вставка API-ключа, наблюдение за агентом, логи.
"""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fix_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def main() -> int:
    _fix_console()
    parser = argparse.ArgumentParser(description="Sky — ИИ-агент для управления компьютером (Windows)")
    parser.add_argument("--host", default="127.0.0.1", help="адрес веб-интерфейса (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="порт веб-интерфейса (по умолчанию 8765)")
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    parser.add_argument("--no-hotkeys", action="store_true", help="не регистрировать глобальные горячие клавиши")
    args = parser.parse_args()

    if sys.platform != "win32":
        print("Sky работает только на Windows (используется GDI-захват экрана и SendInput).")
        return 1
    try:
        import PIL  # noqa: F401
    except ImportError:
        print("Не установлена библиотека Pillow. Установите её командой:  python -m pip install pillow")
        return 1

    from sky import VERSION
    from sky.agent import AgentController
    from sky.bus import Bus
    from sky.config import Config
    from sky.server import App, make_server

    cfg = Config()
    bus = Bus()
    agent = AgentController(cfg, bus)
    app = App(cfg, bus, agent)

    port = args.port
    server = None
    last_err: Exception | None = None
    for candidate in range(port, port + 25):
        try:
            server = make_server(args.host, candidate, app)
            port = candidate
            break
        except OSError as e:
            last_err = e
            continue
    if server is None:
        print(f"Не удалось занять порт {args.port}–{args.port + 24}: {last_err}")
        return 1

    url = f"http://{args.host}:{port}/"

    hotkeys = None
    if not args.no_hotkeys:
        try:
            from sky.hotkeys import Hotkeys

            def on_stop() -> None:
                agent.stop()

            def on_pause() -> None:
                if agent.state.get("status") == "paused":
                    agent.resume()
                else:
                    agent.pause()

            hotkeys = Hotkeys(on_stop, on_pause)
            hotkeys.start()
            hotkeys.wait_ready()
            app.hotkeys = {
                "stop": bool(hotkeys.stop_ok),
                "pause": bool(hotkeys.pause_ok),
                "stop_combo": hotkeys.stop_combo or "F12",
                "pause_combo": hotkeys.pause_combo or "Ctrl+Alt+P",
            }
        except Exception as e:  # noqa: BLE001
            print(f"Горячие клавиши недоступны: {e}")

    print("=" * 64)
    print(f"  Sky v{VERSION} — ИИ-агент для управления компьютером")
    print(f"  Веб-интерфейс:  {url}")
    parts = []
    if app.hotkeys.get("stop"):
        parts.append(f"{app.hotkeys.get('stop_combo', 'F12')} — экстренный стоп")
    if app.hotkeys.get("pause"):
        parts.append(f"{app.hotkeys.get('pause_combo', 'Ctrl+Alt+P')} — пауза/продолжить")
    if parts:
        print("  Горячие клавиши: " + ", ".join(parts))
    elif not args.no_hotkeys:
        print("  Горячие клавиши: не удалось зарегистрировать (комбинации заняты) — управляйте из веб-интерфейса")
    if not cfg.get("api_key"):
        print("  API-ключ не задан — вставьте его в веб-интерфейсе (кнопка «Настройки»).")
    if cfg.get("voice_enabled"):
        print("  Голос: слушаю микрофон (ключевое слово: " + ", ".join(
            w.strip() for w in str(cfg.get("voice_wake_words") or "").split(",") if w.strip()) + ")")
    else:
        print("  Голос: выключен — включите кнопкой «🎤 Голос» в веб-интерфейсе.")
    print("  Ctrl+C в этом окне — завершить работу сервера.")
    print("=" * 64)

    if cfg.get("voice_enabled"):
        try:
            app.voice.start()
        except Exception as e:  # noqa: BLE001
            print(f"Не удалось включить голосовой модуль: {e}")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nЗавершение работы…")
    finally:
        app.shutdown_event.set()
        try:
            app.voice.stop()
        except Exception:
            pass
        try:
            agent.stop()
        except Exception:
            pass
        th = agent._thread
        if th is not None:
            th.join(timeout=4.0)
        if hotkeys is not None:
            hotkeys.shutdown()
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
