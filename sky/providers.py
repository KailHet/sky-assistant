# -*- coding: utf-8 -*-
"""Клиент OpenAI-совместимого API (routerai.ru): модели, проверка ключа, потоковый чат."""

from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import i18n
from .config import app_dir

USER_AGENT = "SkyAgent/1.0 (Windows; OpenAI-compatible)"
CACHE_TTL = 6 * 3600

_EXCLUDE = re.compile(
    r"(embed|tts|whisper|moderation|rerank|guard|image|video|audio|lyria|veo|kling|seedream|flux|"
    r"recraft|tripo|meshy|hunyuan-3d|trellis|rodin|wan-|seedance|seed-audio|seed3d|dall-e|sora|"
    r"gpt-image|imagen|stable-diffusion|midjourney|music|transcribe|speech|realtime|search-preview)",
    re.I,
)


class ProviderError(Exception):
    def __init__(self, message: str, status: int | None = None, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.detail = detail


def _friendly(status: int, body: str) -> str:
    if status == 401:
        return i18n.t("server.prov_bad_key_401")
    if status == 402:
        return i18n.t("server.prov_insufficient_402")
    if status == 403:
        return i18n.t("server.prov_forbidden_403")
    if status == 404:
        return i18n.t("server.prov_not_found_404")
    if status == 429:
        return i18n.t("server.prov_rate_limit_429")
    if status == 400:
        return i18n.t("server.prov_bad_request_400")
    if status and status >= 500:
        return i18n.t("server.prov_server_error", {"status": status})
    return i18n.t("server.prov_request_error", {"status": status})


def _headers(api_key: str, json_body: bool = False) -> dict:
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if json_body:
        h["Content-Type"] = "application/json"
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _extract_error(body: bytes | str) -> str:
    try:
        text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
        data = json.loads(text)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or text[:300])
        if isinstance(err, str):
            return err
        return text[:300]
    except Exception:
        return (body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body))[:300]


def _open_json(url: str, api_key: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers=_headers(api_key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        raise ProviderError(_friendly(e.code, str(body)), status=e.code, detail=_extract_error(body))
    except urllib.error.URLError as e:
        raise ProviderError(i18n.t("server.prov_no_connection", {"reason": e.reason}))
    except TimeoutError:
        raise ProviderError(i18n.t("server.prov_timeout"))
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as e:
        raise ProviderError(i18n.t("server.prov_not_json", {"error": e}))


# ---- список моделей ---------------------------------------------------------

def _is_vision_chat(m: dict) -> bool:
    mid = str(m.get("id") or "")
    if not mid or _EXCLUDE.search(mid):
        return False
    arch = m.get("architecture") or {}
    inputs = arch.get("input_modalities")
    outputs = arch.get("output_modalities")
    if isinstance(inputs, list) and "image" not in inputs:
        return False
    if isinstance(outputs, list) and outputs and outputs != ["text"]:
        return False
    modality = str(arch.get("modality") or "")
    if modality and "image" not in modality:
        return False
    if not isinstance(inputs, list) and not modality:
        # нет данных о модальностях — считаем, что картинки не поддерживаются
        return False
    return True


def _model_entry(m: dict) -> dict:
    pricing = m.get("pricing") or {}
    params = set(m.get("supported_parameters") or [])

    def _price(key: str):
        v = pricing.get(key)
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    prompt = _price("prompt")
    completion = _price("completion")
    return {
        "id": m.get("id"),
        "name": m.get("name") or m.get("id"),
        "context": m.get("context_length") or 0,
        "prompt_per_m": round(prompt * 1_000_000, 4) if prompt is not None else None,
        "completion_per_m": round(completion * 1_000_000, 4) if completion is not None else None,
        "price_prompt": prompt,
        "price_completion": completion,
        "supports_temperature": "temperature" in params or not params,
        "supports_reasoning": bool(params & {"reasoning", "include_reasoning", "reasoning_effort"}),
        "alias": str(m.get("id") or "").startswith("~"),
        "created": m.get("created") or 0,
        "description": (m.get("description") or "")[:400],
    }


_cache_lock = threading.Lock()
_cache: dict | None = None


def _cache_path() -> Path:
    return app_dir() / "models_cache.json"


def _load_cache() -> dict | None:
    global _cache
    if _cache is not None:
        return _cache
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("models"), list):
            _cache = data
            return _cache
    except Exception:
        pass
    return None


def _save_cache(data: dict) -> None:
    global _cache
    _cache = data
    try:
        p = _cache_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass


def fetch_models(base_url: str, api_key: str = "", force: bool = False, timeout: float = 20.0) -> dict:
    """Список vision-chat моделей провайдера (с кэшем).

    Возвращает {"models": [...], "total": N, "fetched_at": ts, "cached": bool, "base_url": ...}.
    """
    base = (base_url or "").rstrip("/")
    with _cache_lock:
        c = _load_cache()
        if (not force and c and c.get("base_url") == base and time.time() - float(c.get("fetched_at") or 0) < CACHE_TTL):
            return {**c, "cached": True}
        try:
            data = _open_json(f"{base}/models", api_key, timeout=timeout)
        except ProviderError:
            if c and c.get("models"):
                # сеть отвалилась — отдаём устаревший кэш
                return {**c, "cached": True, "stale": True}
            raise
        raw = data.get("data") if isinstance(data, dict) else data
        if not isinstance(raw, list):
            raise ProviderError(i18n.t("server.prov_models_format"))
        models = [_model_entry(m) for m in raw if isinstance(m, dict) and _is_vision_chat(m)]
        models.sort(key=lambda x: (not x["alias"], -(x.get("created") or 0)))
        out = {
            "models": models,
            "total": len(raw),
            "fetched_at": time.time(),
            "base_url": base,
            "cached": False,
        }
        _save_cache(out)
        return out


_SPEECH_RE = re.compile(
    r"(tts|speech|audio|voice|eleven|playai|kokoro|diya|cartesia|gpt-4o-mini-tts)",
    re.I,
)


def fetch_all_models(base_url: str, api_key: str = "", timeout: float = 20.0) -> dict:
    """Все модели провайдера без фильтра vision — для выбора модели озвучки (TTS).

    В каждой модели есть флаг ``speech`` (похожа на модель синтеза речи);
    такие модели идут первыми. Кэш не используется: список запрашивается по ключу.
    """
    base = (base_url or "").rstrip("/")
    if not base:
        raise ProviderError(i18n.t("server.tts_api_no_url"))
    data = _open_json(f"{base}/models", api_key, timeout=timeout)
    raw = data.get("data") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        raise ProviderError(i18n.t("server.prov_models_format"))
    models = []
    for m in raw:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        mid = str(m.get("id"))
        models.append({
            "id": mid,
            "name": m.get("name") or mid,
            "speech": bool(_SPEECH_RE.search(mid)),
            "alias": mid.startswith("~"),
            "created": m.get("created") or 0,
            "description": (m.get("description") or "")[:200],
        })
    models.sort(key=lambda x: (not x["speech"], not x["alias"], -(x.get("created") or 0), x["id"].lower()))
    return {
        "models": models,
        "total": len(raw),
        "fetched_at": time.time(),
        "base_url": base,
        "cached": False,
    }


def find_model(base_url: str, model_id: str, api_key: str = "") -> dict | None:
    try:
        data = fetch_models(base_url, api_key)
    except ProviderError:
        return None
    for m in data["models"]:
        if m["id"] == model_id:
            return m
    return None


def models_uncached_now(base_url: str, api_key: str = "", timeout: float = 20.0) -> dict:
    return fetch_models(base_url, api_key, force=True, timeout=timeout)


def check_key(base_url: str, api_key: str, timeout: float = 20.0) -> dict:
    """Проверить ключ. Возвращает {"ok": bool, "message": str, "status": int|None}."""
    base = (base_url or "").rstrip("/")
    if not api_key:
        return {"ok": False, "message": i18n.t("server.prov_key_missing"), "status": None}
    try:
        data = _open_json(f"{base}/key", api_key, timeout=timeout)
        label = ""
        if isinstance(data, dict):
            d = data.get("data") if isinstance(data.get("data"), dict) else data
            label = str(d.get("label") or d.get("name") or "")
        return {"ok": True, "message": i18n.t("server.prov_key_ok") + (f" ({label})" if label else ""),
                "status": 200}
    except ProviderError as e:
        if e.status == 404:
            # у провайдера нет /key — пробуем /models с ключом
            try:
                _open_json(f"{base}/models", api_key, timeout=timeout)
                return {"ok": True, "message": i18n.t("server.prov_key_accepted_models"), "status": 200}
            except ProviderError as e2:
                return {"ok": False, "message": e2.message, "status": e2.status}
        return {"ok": False, "message": e.message, "status": e.status}


# ---- потоковый чат ----------------------------------------------------------

def _iter_sse(resp):
    """Читает SSE-поток построчно и отдаёт распарсенные JSON-объекты из data:."""
    data_lines: list[str] = []
    while True:
        try:
            raw = resp.readline()
        except Exception:
            break
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if line == "":
            if data_lines:
                payload = "\n".join(data_lines)
                data_lines = []
                try:
                    yield json.loads(payload)
                except Exception:
                    pass
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            # некоторые серверы не ставят пустую строку между событиями
            joined = "\n".join(data_lines)
            if joined.strip() == "[DONE]":
                yield {"__done__": True}
                return
            if len(data_lines) >= 1:
                try:
                    obj = json.loads(joined)
                except Exception:
                    continue
                data_lines = []
                yield obj
        elif line.startswith("event:") or line.startswith("id:") or line.startswith("retry:"):
            continue
    if data_lines:
        joined = "\n".join(data_lines)
        try:
            yield json.loads(joined)
        except Exception:
            pass


def abort_response(resp) -> None:
    """Прервать чтение HTTP-ответа, не блокируясь на его блокировке.

    Сначала «дёргаем» сокет (shutdown), чтобы разбудить поток, застрявший в readline()/read(),
    затем закрываем ответ в отдельном фоновом потоке (close() может ждать блокировку буфера).
    """
    if resp is None:
        return
    sock = None
    try:
        fp = getattr(resp, "fp", None)
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
    except Exception:
        sock = None
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass

    def _close() -> None:
        try:
            resp.close()
        except Exception:
            pass

    threading.Thread(target=_close, name="sky-abort", daemon=True).start()


def chat_once(base_url: str, api_key: str, payload: dict, *, timeout: float = 180.0,
              holder: dict | None = None) -> dict:
    """Обычный (не потоковый) запрос chat/completions. Возвращает content/reasoning/usage."""
    url = f"{(base_url or '').rstrip('/')}/chat/completions"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(api_key, json_body=True), method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        if holder is not None:
            holder["response"] = resp
        try:
            raw = resp.read()
        finally:
            if holder is not None:
                holder.pop("response", None)
            try:
                resp.close()
            except Exception:
                pass
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read()
        except Exception:
            err_body = b""
        raise ProviderError(_friendly(e.code, str(err_body)), status=e.code, detail=_extract_error(err_body))
    except urllib.error.URLError as e:
        raise ProviderError(i18n.t("server.prov_no_connection", {"reason": e.reason}))
    except TimeoutError:
        raise ProviderError(i18n.t("server.prov_timeout"))
    except OSError as e:
        raise ProviderError(i18n.t("server.prov_no_connection", {"reason": e}))
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as e:
        raise ProviderError(i18n.t("server.prov_not_json", {"error": e}))
    if isinstance(data, dict) and data.get("error"):
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise ProviderError(i18n.t("server.prov_model_error", {"message": msg}), detail=str(err))
    content = ""
    reasoning = ""
    choices = data.get("choices") or []
    if choices:
        msg = (choices[0] or {}).get("message") or {}
        c = msg.get("content")
        if isinstance(c, str):
            content = c
        elif isinstance(c, list):
            content = "".join(p.get("text", "") for p in c if isinstance(p, dict))
        r = msg.get("reasoning_content") or msg.get("reasoning") or ""
        reasoning = r if isinstance(r, str) else ""
    return {"content": content, "reasoning": reasoning, "usage": data.get("usage") or {}}


def stream_chat(base_url: str, api_key: str, payload: dict, *, timeout: float = 120.0,
                stop_event: threading.Event | None = None, holder: dict | None = None):
    """Отправить chat/completions со stream=true и отдавать события:

      {"type": "content", "text": "..."}      — кусок ответа
      {"type": "reasoning", "text": "..."}    — кусок размышлений (если модель их отдаёт)
      {"type": "usage", "usage": {...}}       — статистика токенов
      {"type": "done"}                        — конец потока
    """
    url = f"{(base_url or '').rstrip('/')}/chat/completions"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(api_key, json_body=True), method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except Exception:
            raw = b""
        raise ProviderError(_friendly(e.code, str(raw)), status=e.code, detail=_extract_error(raw))
    except urllib.error.URLError as e:
        raise ProviderError(i18n.t("server.prov_no_connection", {"reason": e.reason}))
    except TimeoutError:
        raise ProviderError(i18n.t("server.prov_timeout"))

    if holder is not None:
        holder["response"] = resp
    try:
        with resp:
            for obj in _iter_sse(resp):
                if stop_event is not None and stop_event.is_set():
                    break
                if not isinstance(obj, dict):
                    continue
                if obj.get("__done__"):
                    break
                if "error" in obj and obj.get("error"):
                    err = obj["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise ProviderError(i18n.t("server.prov_model_error", {"message": msg}), detail=str(err))
                usage = obj.get("usage")
                if isinstance(usage, dict) and usage:
                    yield {"type": "usage", "usage": usage}
                choices = obj.get("choices") or []
                if not choices:
                    continue
                ch = choices[0] or {}
                delta = ch.get("delta") or {}
                if not isinstance(delta, dict):
                    delta = {}
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(reasoning, str) and reasoning:
                    yield {"type": "reasoning", "text": reasoning}
                content = delta.get("content")
                if isinstance(content, str) and content:
                    yield {"type": "content", "text": content}
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") in ("text", "output_text") and part.get("text"):
                            yield {"type": "content", "text": part["text"]}
            yield {"type": "done"}
    finally:
        if holder is not None:
            holder.pop("response", None)
        try:
            resp.close()
        except Exception:
            pass
