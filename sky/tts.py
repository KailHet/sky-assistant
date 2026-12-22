# -*- coding: utf-8 -*-
"""Озвучка ответов Sky.

Два движка (настройка ``tts_engine``):

* ``sapi`` — голоса Windows (System.Speech через PowerShell), работает офлайн;
* ``api``  — нейросеть: OpenAI-совместимый ``POST {base_url}/audio/speech``
  (адрес, ключ и модель можно задать отдельно; пустые — берутся от основной
  модели). Ответ (wav/mp3) проигрывается через winmm.

Перед озвучкой текст очищается от секретов (``redact_secrets``): пароли, PIN-
коды, коды подтверждения, токены и длинные последовательности цифр заменяются
на «скрыто» и никогда не уходят ни в SAPI, ни во внешний API озвучки.

Очередь озвучки: фразы произносятся по очереди в фоновом потоке, чтобы не
тормозить агента. stop() прерывает текущую фразу и очищает очередь.
"""

from __future__ import annotations

import array
import base64
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

from . import i18n

MAX_TTS_CHARS = 1200
DEFAULT_API_VOICE = "alloy"

_PS_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "if ($env:SKY_TTS_VOICE) { try { $s.SelectVoice($env:SKY_TTS_VOICE) } catch {} }; "
    "$v = 100; if ($env:SKY_TTS_VOLUME) { try { $v = [int]$env:SKY_TTS_VOLUME } catch {} }; "
    "$s.Volume = [Math]::Max(0, [Math]::Min(100, $v)); "
    "$txt = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:SKY_TTS_TEXT)); "
    "if ($txt.Trim().Length -gt 0) { try { $s.Speak($txt) } catch {} }"
)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


# ---- очистка текста и секреты ------------------------------------------------

def clean_text(text: str) -> str:
    """Убираем лишние пробелы и обрезаем слишком длинные фразы."""
    t = " ".join(str(text or "").split())
    if len(t) > MAX_TTS_CHARS:
        t = t[:MAX_TTS_CHARS].rstrip() + "…"
    return t


# слова после «пароль …», которые не являются самим секретом
_STOP_WORDS = {
    "от", "для", "на", "в", "во", "и", "а", "не", "это", "к", "с", "со", "у", "по",
    "мне", "его", "ее", "её", "мой", "твой", "ваш", "нужен", "нужно", "введите",
    "is", "the", "a", "an", "of", "to", "for", "my", "your", "was", "were", "has",
    "required", "needed", "wrong", "incorrect", "invalid", "missing", "empty", "expired",
    "changed", "correct", "valid", "hidden", "masked", "set", "not",
    "задан", "установлен", "неверный", "неправильный", "пустой", "изменён", "изменен",
    "просрочен", "верный", "скрыт",
}

# «пароль: qwerty», «пин-код 4821», «код подтверждения: 123456», «password is …»
_SECRET_KW_RE = re.compile(
    r"(?i)(?P<kw>\b(?:парол(?:ь|я|ю|ем|е)|password|passcode|passwd|"
    r"пин(?:[\s-]?код)?|pin(?:[\s-]?code)?|cvv|cvc|"
    r"одноразовый\s+код|код\s+подтверждения|код\s+доступа|проверочный\s+код|"
    r"токен|token|секрет(?:ный)?|secret|api[\s-]?key|ключ\s+доступа)\b)"
    r"(?P<sep>\s*(?:[:=—-]|это|is|равно)?\s*)"
    r"(?P<val>\"[^\"]{1,80}\"|'[^']{1,80}'|«[^»]{1,80}»|[^\s,.;:!?()]{1,80})"
)

# отдельные токены, похожие на API-ключи
_KEYLIKE_RE = re.compile(r"\b(?:sk|rk|pk|api)[-_][A-Za-z0-9_\-]{8,}\b")

# длинные числа (PIN, коды, номера карт), но не даты и не время
_DIGITS_RE = re.compile(r"(?<![\d\-/:])\d{4,}(?![\d\-/:])")
# номер карты группами: 4111 1111 1111 1111 / 4111-1111-1111-1111
_CARD_RE = re.compile(r"(?<!\d)(?:\d{4}[\s-]){3}\d{4}(?!\d)")


def _mask_word(text: str) -> str:
    return "скрыто" if re.search(r"[А-Яа-яЁё]", text or "") else "hidden"


def redact_secrets(text: str) -> str:
    """Заменить пароли/PIN/коды/токены на «скрыто», чтобы TTS их не произносил."""
    s = str(text or "")
    if not s:
        return ""
    mask = _mask_word(s)

    def _kw(m: re.Match) -> str:
        val = m.group("val")
        bare = val.strip("\"'«»").strip()
        if not bare or bare.lower() in _STOP_WORDS or bare.lower() == mask:
            return m.group(0)
        return m.group("kw") + m.group("sep") + mask

    s = _SECRET_KW_RE.sub(_kw, s)
    s = _CARD_RE.sub(mask, s)
    s = _KEYLIKE_RE.sub(mask, s)
    s = _DIGITS_RE.sub(mask, s)
    return s


def prepare_text(text: str) -> str:
    """Текст для озвучки: без секретов, лишних пробелов и слишком длинных хвостов."""
    return clean_text(redact_secrets(text))


# ---- Windows SAPI (PowerShell) ------------------------------------------------

def clamp_volume(volume) -> int:
    """Громкость TTS 0..100 (нечисловое значение — 100)."""
    try:
        v = int(round(float(volume)))
    except (TypeError, ValueError):
        return 100
    return max(0, min(100, v))


def _spawn_speech(text: str, voice: str = "", volume: int = 100) -> subprocess.Popen | None:
    """Запустить PowerShell, который произнесёт фразу. None — не Windows/ошибка."""
    if sys.platform != "win32":
        return None
    t = clean_text(text)
    if not t:
        return None
    try:
        encoded = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")
        env = dict(os.environ)
        env["SKY_TTS_TEXT"] = base64.b64encode(t.encode("utf-8")).decode("ascii")
        env["SKY_TTS_VOICE"] = str(voice or "")
        env["SKY_TTS_VOLUME"] = str(clamp_volume(volume))
        return subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env, creationflags=_CREATE_NO_WINDOW,
        )
    except Exception:
        return None


def _run_speech(text: str, voice: str = "", timeout: float = 120.0, volume: int = 100) -> bool:
    """Озвучить фразу и дождаться окончания. Возвращает True при успехе."""
    proc = _spawn_speech(text, voice, volume)
    if proc is None:
        return False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
        return False
    return proc.returncode == 0


# ---- нейросетевая озвучка (OpenAI-совместимый /audio/speech) -------------------

def _api_error_text(body: bytes) -> str:
    try:
        text = body.decode("utf-8", errors="replace")
    except Exception:
        return ""
    try:
        data = json.loads(text)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or text[:200])
        if isinstance(err, str):
            return err
    except Exception:
        pass
    return " ".join(text.split())[:200]


def _download_audio(url: str, api_key: str = "", timeout: float = 90.0) -> bytes:
    headers = {"User-Agent": "SkyAgent/1.0 (Windows; OpenAI-compatible)", "Accept": "audio/*"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        raise RuntimeError(i18n.t("server.tts_api_http", {"status": e.code, "message": _api_error_text(body)}))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(i18n.t("server.tts_api_no_connection", {"reason": e}))
    if not raw:
        raise RuntimeError(i18n.t("server.tts_api_empty"))
    return raw


def synthesize_api(base_url: str, api_key: str, model: str, text: str, voice: str = "",
                   timeout: float = 90.0) -> bytes:
    """Синтез речи через OpenAI-совместимый ``POST {base_url}/audio/speech``.

    Возвращает байты аудио (обычно WAV). Бросает RuntimeError с понятным текстом.
    """
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise RuntimeError(i18n.t("server.tts_api_no_url"))
    model_id = str(model or "").strip()
    if not model_id:
        raise RuntimeError(i18n.t("server.tts_api_no_model"))
    t = prepare_text(text)
    if not t:
        return b""
    payload = {
        "model": model_id,
        "input": t,
        "voice": str(voice or "").strip() or DEFAULT_API_VOICE,
        "response_format": "wav",
    }
    headers = {
        "User-Agent": "SkyAgent/1.0 (Windows; OpenAI-compatible)",
        "Content-Type": "application/json",
        "Accept": "audio/*, application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        f"{base}/audio/speech",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw = resp.read()
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        raise RuntimeError(i18n.t("server.tts_api_http", {"status": e.code, "message": _api_error_text(body)}))
    except urllib.error.URLError as e:
        raise RuntimeError(i18n.t("server.tts_api_no_connection", {"reason": e.reason}))
    except TimeoutError:
        raise RuntimeError(i18n.t("server.tts_api_no_connection", {"reason": "timeout"}))
    except OSError as e:
        raise RuntimeError(i18n.t("server.tts_api_no_connection", {"reason": e}))
    if not raw:
        raise RuntimeError(i18n.t("server.tts_api_empty"))
    # некоторые шлюзы отвечают JSON: ошибка, ссылка на файл или base64
    if "json" in ctype or raw[:1] in (b"{", b"["):
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            raise RuntimeError(i18n.t("server.tts_api_bad"))
        if isinstance(data, dict):
            err = data.get("error")
            if err:
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(i18n.t("server.tts_api_http", {"status": 200, "message": msg}))
            b64 = data.get("audio") or data.get("audio_base64") or data.get("b64_json")
            if isinstance(b64, str) and b64:
                try:
                    return base64.b64decode(b64)
                except Exception:
                    raise RuntimeError(i18n.t("server.tts_api_bad"))
            url = data.get("url") or data.get("audio_url")
            if isinstance(url, str) and url.startswith("http"):
                return _download_audio(url, api_key, timeout=timeout)
        raise RuntimeError(i18n.t("server.tts_api_bad"))
    return raw


# ---- воспроизведение аудио (winmm) --------------------------------------------

_SND_FILENAME = 0x00020000
_SND_NODEFAULT = 0x00000002
_MCI_ALIAS = "skytts"


def _winmm():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.WinDLL("winmm")
    except Exception:
        return None


def _mci(cmd: str) -> bool:
    winmm = _winmm()
    if winmm is None:
        return False
    try:
        buf = ctypes.create_unicode_buffer(256)
        return winmm.mciSendStringW(cmd, buf, 255, None) == 0
    except Exception:
        return False


def _play_wav(path: str) -> bool:
    winmm = _winmm()
    if winmm is None:
        return False
    try:
        winmm.PlaySoundW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
        winmm.PlaySoundW.restype = ctypes.c_bool
        return bool(winmm.PlaySoundW(path, None, _SND_FILENAME | _SND_NODEFAULT))
    except Exception:
        return False


def _play_via_mci(path: str, volume: int = 100, mci_type: str = "mpegvideo") -> None:
    _mci(f"close {_MCI_ALIAS}")
    if _mci(f'open "{path}" type {mci_type} alias {_MCI_ALIAS}'):
        try:
            vol = clamp_volume(volume)
            if vol < 100:
                # MCI: громкость 0..1000
                _mci(f"setaudio {_MCI_ALIAS} volume to {vol * 10}")
            _mci(f"play {_MCI_ALIAS} wait")
        finally:
            _mci(f"close {_MCI_ALIAS}")


def normalize_wav(data: bytes) -> bytes:
    """Исправить размеры RIFF/data в заголовке WAV по фактической длине файла.

    Многие TTS-серверы (в т.ч. потоковые шлюзы) отдают WAV с размером data
    ``0x7FFFFFFF``/``0xFFFFFFFF``/0 — PlaySoundW на таком файле вообще не
    запускается, а MCI/MCI-фолбэк обрывает фразу, не доигрывая до конца.
    Функция переписывает размеры под реальный объём данных; корректный
    заголовок возвращается без изменений.
    """
    if not data or len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    pos = 12
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        body = pos + 8
        if cid == b"data":
            avail = len(data) - body
            # потоковый/битый размер: 0, 0x7FFFFFFF, 0xFFFFFFFF или больше файла
            if size == 0 or size >= 0x7FFFFFFF or size > avail:
                data_len = avail
            else:
                data_len = size
            end = body + data_len
            if data_len == avail and size == avail and int.from_bytes(data[4:8], "little") == end - 8:
                return data
            out = bytearray(data[:end])
            out[4:8] = (end - 8).to_bytes(4, "little")
            out[pos + 4:pos + 8] = data_len.to_bytes(4, "little")
            return bytes(out)
        pos = body + size + (size & 1)
    return data


def apply_volume(data: bytes, volume: int) -> bytes:
    """Масштабировать громкость WAV (16-битный PCM). 0..100.

    Для не-WAV и не-16-бит PCM возвращает данные как есть (там громкость
    регулируется при воспроизведении, например MCI для mp3).
    """
    vol = clamp_volume(volume)
    if not data or vol >= 100 or len(data) < 44:
        return data
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    pos = 12
    fmt = None
    data_off = None
    data_len = None
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        body = pos + 8
        if cid == b"fmt " and size >= 16 and body + 16 <= len(data):
            fmt = (int.from_bytes(data[body:body + 2], "little"),
                   int.from_bytes(data[body + 14:body + 16], "little"))
        elif cid == b"data":
            data_off = body
            data_len = min(size, len(data) - body)
            break
        pos = body + size + (size & 1)
    if fmt is None or data_off is None or data_len is None:
        return data
    audio_format, bits = fmt
    if audio_format != 1 or bits != 16:
        return data
    usable = data_len - (data_len % 2)
    if usable <= 0:
        return data
    samples = array.array("h")
    samples.frombytes(bytes(data[data_off:data_off + usable]))
    if sys.byteorder != "little":
        samples.byteswap()
    factor = vol / 100.0
    scaled = array.array("h", (max(-32768, min(32767, int(round(s * factor)))) for s in samples))
    if sys.byteorder != "little":
        scaled.byteswap()
    out = bytearray(data)
    out[data_off:data_off + usable] = scaled.tobytes()
    return bytes(out)


def play_audio(data: bytes, volume: int = 100) -> None:
    """Проиграть аудио-байты с громкостью 0..100.

    WAV: громкость масштабируется в сэмплах; mp3: через MCI
    (``setaudio … volume to``).
    """
    if not data or sys.platform != "win32":
        return
    vol = clamp_volume(volume)
    ext = ".wav" if data[:4] == b"RIFF" else ".mp3"
    if ext == ".wav":
        data = apply_volume(normalize_wav(data), vol)
    fd, path = tempfile.mkstemp(prefix="sky-tts-", suffix=ext)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if ext == ".wav":
            if not _play_wav(path):
                _play_via_mci(path, vol, "waveaudio")
        else:
            _play_via_mci(path, vol, "mpegvideo")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def stop_playback() -> None:
    """Прервать текущее воспроизведение (PlaySound / MCI)."""
    winmm = _winmm()
    if winmm is not None:
        try:
            winmm.PlaySoundW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
            winmm.PlaySoundW.restype = ctypes.c_bool
            winmm.PlaySoundW(None, None, 0)
        except Exception:
            pass
    _mci(f"stop {_MCI_ALIAS}")
    _mci(f"close {_MCI_ALIAS}")


class Speaker:
    """Фоновая очередь озвучки. Безопасно вызывать из любых потоков."""

    def __init__(self, cfg, runner=None, api_runner=None, player=None, on_error=None) -> None:
        self.cfg = cfg
        self._runner = runner          # для тестов: callable(text, voice) — Windows SAPI
        self._api_runner = api_runner  # для тестов: callable(text, voice) -> bytes
        self._player = player          # для тестов: callable(audio_bytes)
        self._on_error = on_error      # callable(message) — ошибка синтеза
        self._q: "queue.Queue[tuple[int, str]]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._gen = 0

    def enabled(self) -> bool:
        try:
            return bool(self.cfg.get("tts_enabled")) and sys.platform == "win32"
        except Exception:
            return False

    def engine(self) -> str:
        try:
            e = str(self.cfg.get("tts_engine") or "sapi").strip().lower()
        except Exception:
            e = "sapi"
        return "api" if e == "api" else "sapi"

    def volume(self) -> int:
        """Громкость озвучки 0..100 (настройка tts_volume, по умолчанию 100)."""
        try:
            return clamp_volume(self.cfg.get("tts_volume", 100))
        except Exception:
            return 100

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="sky-tts", daemon=True)
            self._thread.start()

    def speak(self, text: str) -> bool:
        """Поставить фразу в очередь (если озвучка включена)."""
        if not self.enabled():
            return False
        t = prepare_text(text)
        if not t:
            return False
        self._ensure_worker()
        with self._lock:
            gen = self._gen
        self._q.put((gen, t))
        return True

    def _report(self, message: str) -> None:
        if self._on_error is None:
            return
        try:
            self._on_error(str(message))
        except Exception:
            pass

    def _speak_api(self, text: str, gen: int) -> None:
        voice = str(self.cfg.get("tts_api_voice") or "")
        try:
            if self._api_runner is not None:
                audio = self._api_runner(text, voice)
            else:
                base = (str(self.cfg.get("tts_base_url") or "").strip()
                        or str(self.cfg.get("base_url") or ""))
                key = (str(self.cfg.get("tts_api_key") or "").strip()
                       or str(self.cfg.get("api_key") or ""))
                model = str(self.cfg.get("tts_model") or "").strip()
                audio = synthesize_api(base, key, model, text, voice)
        except Exception as e:  # noqa: BLE001
            with self._lock:
                stale = gen != self._gen
            if not stale:
                self._report(str(e))
            return
        if not audio:
            return
        with self._lock:
            if gen != self._gen:
                return
        try:
            (self._player or play_audio)(audio, self.volume())
        except Exception as e:  # noqa: BLE001
            self._report(str(e))

    def _loop(self) -> None:
        while True:
            try:
                gen, text = self._q.get(timeout=0.4)
            except queue.Empty:
                with self._lock:
                    if self._q.empty():
                        self._thread = None
                        return
                continue
            with self._lock:
                if gen != self._gen:
                    continue
            try:
                if self.engine() == "api":
                    self._speak_api(text, gen)
                    continue
                voice = str(self.cfg.get("tts_voice") or "")
                vol = self.volume()
                if self._runner is not None:
                    self._runner(text, voice, vol)
                    continue
                proc = _spawn_speech(text, voice, vol)
                if proc is None:
                    continue
                with self._lock:
                    self._proc = proc
                    stale = gen != self._gen
                if stale:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                finally:
                    with self._lock:
                        if self._proc is proc:
                            self._proc = None
            except Exception:
                pass

    def stop(self) -> None:
        """Прервать озвучку и очистить очередь."""
        with self._lock:
            self._gen += 1
            proc = self._proc
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            stop_playback()
        except Exception:
            pass

    def shutdown(self) -> None:
        self.stop()
