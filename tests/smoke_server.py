# -*- coding: utf-8 -*-
"""Дымовая проверка реального сервера Sky: HTTP API, SSE, захват экрана, ошибка 401."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8791
BASE = f"http://127.0.0.1:{PORT}"


def req(path, data=None, timeout=30):
    url = BASE + path
    if data is not None:
        r = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                   headers={"Content-Type": "application/json"}, method="POST")
    else:
        r = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, resp.headers.get("Content-Type", ""), body
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()


def main():
    home = tempfile.mkdtemp(prefix="sky-smoke-")
    env = dict(os.environ, SKY_HOME=home, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    log = open(os.path.join(home, "server.log"), "wb")
    proc = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(ROOT, "sky.py"),
                             "--port", str(PORT), "--no-browser", "--no-hotkeys", "--no-tray"],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    ok = True
    try:
        # 1. ждём сервер
        deadline = time.time() + 20
        state = None
        while time.time() < deadline:
            try:
                code, _, body = req("/api/state", timeout=3)
                if code == 200:
                    state = json.loads(body)
                    break
            except Exception:
                pass
            time.sleep(0.3)
        assert state is not None, "сервер не поднялся"
        print("server up; version =", state.get("version"), "status =", state["state"]["status"],
              "has_key =", state["config"]["has_key"], "hotkeys =", state.get("hotkeys"))
        assert state["state"]["status"] == "idle"

        # 2. статика
        for p, ctype in [("/", "text/html"), ("/static/app.js", "javascript"),
                         ("/static/styles.css", "text/css"), ("/static/favicon.svg", "svg")]:
            code, ct, body = req(p)
            print(f"GET {p}: {code} {ct} {len(body)}b")
            assert code == 200 and ctype in ct.lower() and len(body) > 100
        code, ct, _ = req("/static/../config.json")
        print("path traversal:", code)
        assert code in (400, 403, 404)

        # 2b. скриншот для пипетки координат пресетов + поля /api/presets
        code, _, body = req("/api/screen/shot?monitor=1")
        d = json.loads(body)
        print("GET /api/screen/shot?monitor=1:", code, "monitor =", d.get("monitor"),
              "size =", d.get("width"), "x", d.get("height"), "monitors =", len(d.get("monitors", [])),
              "data_url =", str(d.get("data_url", ""))[:23])
        assert code == 200 and d.get("ok") and d["data_url"].startswith("data:image/jpeg;base64,")
        assert d["width"] > 0 and d["height"] > 0 and d.get("monitor") == 1
        code, _, body = req("/api/screen/shot")
        d0 = json.loads(body)
        print("GET /api/screen/shot (auto):", code, "monitor =", d0.get("monitor"))
        assert code == 200 and d0.get("ok") and d0.get("monitor") is not None
        code, _, body = req("/api/presets")
        pr = json.loads(body)
        print("GET /api/presets keys:", sorted(pr.keys()))
        assert code == 200 and "last_meta" in pr and "monitors" in pr
        assert "monitor" in pr["last_meta"] and "shot_size" in pr["last_meta"]

        # 3. модели (реальный запрос к routerai, публичный)
        t0 = time.time()
        code, _, body = req("/api/models", timeout=60)
        data = json.loads(body)
        print(f"GET /api/models: {code} total={data.get('total')} cached={data.get('cached')} "
              f"t={time.time()-t0:.1f}s first={[m['id'] for m in data.get('models', [])[:5]]}")
        assert code == 200 and data.get("total", 0) > 0
        m0 = data["models"][0]
        print("  model sample:", {k: m0.get(k) for k in ("id", "name", "context", "prompt_per_m", "completion_per_m",
                                                          "supports_temperature", "supports_reasoning")})
        code, _, body = req("/api/models")
        d2 = json.loads(body)
        print("  second call cached =", d2.get("cached"))
        assert d2.get("cached") is True

        # 4. неверный ключ: проверка и сохранение
        code, _, body = req("/api/config", {"patch": {"api_key": "sk-invalid-key-1234567890"}})
        pub = json.loads(body)
        print("POST /api/config:", code, "has_key =", pub.get("config", {}).get("has_key"))
        assert code == 200 and pub["ok"] and pub["config"]["has_key"] is True
        assert "sk-invalid" not in body.decode("utf-8")
        code, _, body = req("/api/key/check", {}, timeout=40)
        print("POST /api/key/check:", code, json.loads(body))
        kc = json.loads(body)
        assert code == 200 and kc.get("ok") is False and kc.get("status") == 401

        # 5. SSE + реальный запуск задачи (ожидаем 401 от модели, но скриншот должен сняться)
        events = []
        stop_sse = threading.Event()

        def sse():
            try:
                with urllib.request.urlopen(BASE + "/api/events", timeout=120) as resp:
                    for raw in resp:
                        if stop_sse.is_set():
                            break
                        line = raw.decode("utf-8", "replace").strip()
                        if line.startswith("data:"):
                            try:
                                events.append(json.loads(line[5:].strip()))
                            except Exception:
                                pass
            except Exception as e:
                print("sse ended:", e)

        th = threading.Thread(target=sse, daemon=True)
        th.start()
        time.sleep(0.5)
        assert any(e.get("type") == "snapshot" for e in events), "нет snapshot в SSE"
        code, _, body = req("/api/start", {"task": "smoke test", "dry_run": True})
        print("POST /api/start:", code, body.decode("utf-8")[:200])
        assert code == 200
        run_id = json.loads(body)["run_id"]
        deadline = time.time() + 60
        while time.time() < deadline:
            if any(e.get("type") == "finished" for e in events):
                break
            time.sleep(0.2)
        stop_sse.set()
        types = [e.get("type") for e in events]
        print("SSE events:", {t: types.count(t) for t in sorted(set(types))})
        assert "snapshot" in types and "shot" in types and "log" in types and "finished" in types
        fin = [e for e in events if e.get("type") == "finished"][0]
        print("finished:", fin)
        shot_ev = [e for e in events if e.get("type") == "shot"][0]
        print("shot:", shot_ev)
        assert shot_ev["w"] > 0 and shot_ev["h"] > 0

        # скриншот отдаётся сервером
        code, ct, body = req(shot_ev["url"])
        print("GET shot:", code, ct, len(body), "bytes")
        assert code == 200 and "jpeg" in ct and body[:2] == b"\xff\xd8"

        # состояние и логи
        code, _, body = req("/api/state")
        st = json.loads(body)
        print("after run: status =", st["state"]["status"], "error =", str(st["state"].get("error"))[:160],
              "logs =", len(st["logs"]), "timeline =", len(st["state"]["timeline"]))
        assert st["state"]["status"] == "error"
        assert any(l["cat"] == "screen" for l in st["logs"])

        # список запусков и лог запуска
        code, _, body = req("/api/runs")
        runs = json.loads(body)
        print("GET /api/runs:", code, "count =", len(runs.get("runs", [])) if isinstance(runs, dict) else len(runs))
        code, _, body = req(f"/api/runs/{run_id}")
        print("GET /api/runs/<id>:", code, body.decode("utf-8")[:160].replace("\n", " "))
        code, _, body = req(f"/api/runs/{run_id}/log")
        lj = json.loads(body)
        print("GET /api/runs/<id>/log: entries =", len(lj.get("entries", [])))
        assert code == 200 and len(lj.get("entries", [])) > 3

        # 6. остановка при простое и повторный запуск не падает
        code, _, body = req("/api/stop")
        print("POST /api/stop (idle):", code, body.decode("utf-8")[:120])

        # 7. конфиг не отдаёт ключ
        code, _, body = req("/api/config")
        cfg = json.loads(body)["config"]
        assert "api_key" not in cfg and cfg["has_key"] is True
        print("config public ok, key_hint =", cfg.get("key_hint"))

        # 8. пресеты (макросы): сохранить → список → запуск dry-run → удалить
        code, _, body = req("/api/presets")
        d = json.loads(body)
        print("GET /api/presets:", code, "presets =", len(d.get("presets", [])), "last_actions =", d.get("last_actions"))
        assert code == 200 and d["ok"] and d["presets"] == []
        code, _, body = req("/api/presets/save", {"preset": {"name": "", "steps": []}})
        print("POST /api/presets/save (invalid):", code, body.decode("utf-8")[:120])
        assert code == 400
        code, _, body = req("/api/presets/save", {"preset": {
            "name": "Планерка", "aliases": ["планерка", "актовый зал"], "delay_ms": 0,
            "steps": ["wait 10", "move 10 20"]}})
        d = json.loads(body)
        print("POST /api/presets/save:", code, d.get("preset", {}).get("id"), len(d.get("presets", [])))
        assert code == 200 and d["ok"] and d["preset"]["name"] == "Планерка"
        pid = d["preset"]["id"]
        code, _, body = req("/api/presets")
        d = json.loads(body)
        assert code == 200 and len(d["presets"]) == 1
        code, _, body = req("/api/presets/run", {"id": "нет такого"})
        print("POST /api/presets/run (unknown):", code, body.decode("utf-8")[:120])
        assert code == 400
        code, _, body = req("/api/presets/run", {"id": pid, "dry_run": True})
        d = json.loads(body)
        print("POST /api/presets/run (dry-run):", code, d.get("run_id"), d.get("preset", {}).get("name"))
        assert code == 200 and d["ok"] and d.get("run_id")
        deadline = time.time() + 30
        while time.time() < deadline:
            code, _, body = req("/api/state")
            st = json.loads(body)["state"]
            if st["run_id"] == d["run_id"] and st["status"] in ("done", "stopped", "error") and st.get("kind") == "preset":
                break
            time.sleep(0.2)
        print("  preset finished: status =", st["status"], "kind =", st.get("kind"), "result =", st.get("result"))
        assert st["status"] == "done" and st.get("kind") == "preset" and st["result"]["ok"] is True
        code, _, body = req(f"/api/runs/{d['run_id']}")
        print("  GET /api/runs/<preset run>:", code, body.decode("utf-8")[:160].replace("\n", " "))
        assert code == 200
        code, _, body = req("/api/presets/delete", {"id": pid})
        d = json.loads(body)
        print("POST /api/presets/delete:", code, d.get("ok"), "left =", len(d.get("presets", [])))
        assert code == 200 and d["presets"] == []
        code, _, body = req("/api/presets/delete", {"id": pid})
        assert code == 404

        print("SMOKE OK")
    except Exception as e:
        ok = False
        import traceback
        traceback.print_exc()
        print("SMOKE FAILED:", e)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        log.close()
        try:
            print("--- server.log (tail) ---")
            print(open(os.path.join(home, "server.log"), encoding="utf-8", errors="replace").read()[-2500:])
        except Exception:
            pass
        shutil.rmtree(home, ignore_errors=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
