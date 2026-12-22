#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Sky — ИИ-агент, который управляет компьютером Windows через нейросеть.

Запуск:  python sky.py [--port 8765] [--no-browser] [--no-hotkeys]
Открывает веб-интерфейс в браузере: вставка API-ключа, наблюдение за агентом, логи.
"""

from __future__ import annotations

import argparse
import os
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


def _notify(text: str) -> None:
    """Напечатать сообщение и, если консоли нет, показать окно-сообщение Windows."""
    print(text)
    try:
        from sky import tray as _tray

        if sys.platform == "win32" and not _tray.has_console():
            _tray.message_box(text, "Sky", error=True)
    except Exception:  # noqa: BLE001
        pass


def _relaunch_without_console() -> bool:
    """Перезапустить Sky под pythonw.exe, если он был запущен из консоли."""
    if sys.platform != "win32":
        return False
    if os.environ.get("SKY_NO_RELAUNCH") == "1":
        return False
    argv = sys.argv[1:]
    if any(a in ("--console", "--no-tray", "-h", "--help") for a in argv):
        return False
    try:
        from sky import tray as tray_mod
    except Exception:  # noqa: BLE001
        return False
    if not tray_mod.has_console():
        return False  # консоли и так нет (pythonw.exe)
    exe = tray_mod.pythonw_path()
    if exe is None:
        return False
    return tray_mod.relaunch_hidden(exe, ROOT / "sky.py", argv, cwd=ROOT)


def main() -> int:
    if _relaunch_without_console():
        return 0
    _fix_console()
    parser = argparse.ArgumentParser(description="Sky — ИИ-агент для управления компьютером (Windows)")
    parser.add_argument("--host", default="127.0.0.1", help="адрес веб-интерфейса (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="порт веб-интерфейса (по умолчанию 8765)")
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    parser.add_argument("--no-hotkeys", action="store_true", help="не регистрировать глобальные горячие клавиши")
    parser.add_argument("--console", action="store_true", help="не скрывать консольное окно (оставить лог в консоли)")
    parser.add_argument("--no-tray", action="store_true", help="не создавать иконку в системном трее")
    args = parser.parse_args()

    if sys.platform != "win32":
        print("Sky работает только на Windows (используется GDI-захват экрана и SendInput).")
        return 1
    try:
        import PIL  # noqa: F401
    except ImportError:
        _notify("Не установлена библиотека Pillow. Установите её командой:  python -m pip install pillow")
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
        _notify(f"Не удалось занять порт {args.port}–{args.port + 24}: {last_err}")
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
    app.attach_hotkeys(hotkeys)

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

    # ---- иконка в трее и скрытие консоли --------------------------------
    tray = None
    tray_mod = None
    if not args.no_tray:
        try:
            from sky import i18n, tray as tray_mod
            from sky.config import app_dir as _app_dir

            def _toggle_pause() -> None:
                if agent.state.get("status") == "paused":
                    agent.resume()
                else:
                    agent.pause()

            def _on_exit() -> None:
                app.shutdown_event.set()
                try:
                    agent.stop()
                except Exception:  # noqa: BLE001
                    pass
                if server is not None:
                    threading.Thread(target=server.shutdown, daemon=True).start()

            icon = tray_mod.make_tray_icon(_app_dir() / "tray.ico")
            tray = tray_mod.TrayIcon(
                url, on_open=lambda: webbrowser.open(url), on_stop=agent.stop,
                on_pause=_toggle_pause, on_exit=_on_exit, icon_path=icon,
                open_label=i18n.tr(cfg, "ui.tray.open"), stop_label=i18n.tr(cfg, "ui.tray.stop"),
                pause_label=i18n.tr(cfg, "ui.tray.pause"), exit_label=i18n.tr(cfg, "ui.tray.exit"),
                balloon=i18n.tr(cfg, "ui.tray.balloon", version=VERSION, url=url),
            )
            tray.start()
            if not tray.wait_ready(1.5):
                print(f"Трей-иконка недоступна: {tray.error or 'нет ответа'}")
                tray = None
        except Exception as e:  # noqa: BLE001
            print(f"Трей-иконка недоступна: {e}")
            tray = None
    if not args.console and tray is not None and tray_mod is not None:
        try:
            tray_mod.hide_console()
        except Exception:  # noqa: BLE001
            pass

    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\nЗавершение работы…")
    finally:
        if tray is not None:
            try:
                tray.shutdown()
            except Exception:  # noqa: BLE001
                pass
        try:
            app.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            agent.stop()
        except Exception:  # noqa: BLE001
            pass
        th = agent._thread
        if th is not None:
            th.join(timeout=4.0)
        if hotkeys is not None:
            hotkeys.shutdown()
        try:
            server.shutdown()
        except Exception:  # noqa: BLE001
            pass
        server.server_close()
        if app.restart_event.is_set():
            # перезапуск после установки обновления: новый процесс с теми же аргументами
            try:
                import subprocess
                flags = 0
                if sys.platform == "win32":
                    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | \
                        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                subprocess.Popen(
                    [sys.executable, str(ROOT / "sky.py"), *sys.argv[1:]], cwd=str(ROOT),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=flags, close_fds=True,
                )
            except Exception as e:  # noqa: BLE001
                _notify(f"Не удалось перезапустить Sky: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
