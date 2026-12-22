# -*- coding: utf-8 -*-
"""Голосовое управление: постоянное прослушивание микрофона + ключевое слово.

Как это работает:
  * sounddevice (PortAudio) непрерывно пишет звук с микрофона;
  * речь распознаётся ЛОКАЛЬНО одним из движков (настройки «Движок» и «Модель»):
      - vosk (vosk-model-small-ru-0.22 / vosk-model-ru-0.42) — потоковое, лёгкое;
      - faster-whisper (Whisper в CTranslate2: tiny … large-v3-turbo) — GPU/CPU;
      - whisper.cpp (whisper-cli.exe + ggml-*.bin) — без Python-зависимостей;
      - tinyasr (Telegram, Rust/Zipformer, ~32 МБ, потоковое распознавание RU/EN/UK);
    звук никуда не отправляется, интернет нужен только для первой загрузки модели;
  * в распознанной фразе ищется ключевое слово («скай», «скай дайв», «эй скай» …);
  * всё, что сказано после ключевого слова в той же фразе («Скай, открой блокнот»),
    становится задачей для агента и сразу запускается (настройка voice_auto_start);
  * если сказано только ключевое слово — Sky пикает и ждёт команду
    (voice_timeout секунд) в следующей фразе;
  * пока агент работает, голосом можно командовать: «Скай, стоп», «Скай, пауза»,
    «Скай, продолжай».

Модуль не импортирует vosk/sounddevice на верхнем уровне: если библиотеки не
установлены, приложение продолжает работать, а голосовой режим сообщает об ошибке.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave
import zipfile
from datetime import datetime
from pathlib import Path

from .config import app_dir
from .presets import load_presets, match_command

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.125          # размер блока аудио, с
MODEL_NAME = "vosk-model-small-ru-0.22"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MODEL_SIZE_MB = 46

# --- движки распознавания речи ----------------------------------------------
ENGINE_VOSK = "vosk"
ENGINE_FW = "faster-whisper"
ENGINE_WCPP = "whisper.cpp"
ENGINE_TINYASR = "tinyasr"
ENGINES = (ENGINE_TINYASR, ENGINE_VOSK, ENGINE_FW, ENGINE_WCPP)
ENGINE_DEFAULT = ENGINE_TINYASR   # движок по умолчанию — tinyasr (точнее и легче остальных)
ENGINE_LABELS = {
    ENGINE_VOSK: "Vosk — быстро и легко (русский словарь; Steam/Discord понимает плохо)",
    ENGINE_FW: "faster-whisper — Whisper на GPU/CPU (понимает Steam, Discord и т.п.)",
    ENGINE_WCPP: "whisper.cpp — Whisper без Python-зависимостей (CPU)",
    ENGINE_TINYASR: "TinyASR (Telegram) — 32 МБ, потоковое распознавание, понимает Steam/Discord (RU/EN/UK)",
}
ENGINE_DEFAULT_MODEL = {
    ENGINE_VOSK: MODEL_NAME,
    ENGINE_FW: "small",
    ENGINE_WCPP: "ggml-small.bin",
    ENGINE_TINYASR: "en-ru-uk",
}

VOSK_MODELS = {
    MODEL_NAME: {
        "label": "vosk-model-small-ru-0.22 — 46 МБ, очень быстро",
        "size_mb": 46,
        "url": MODEL_URL,
    },
    "vosk-model-ru-0.42": {
        "label": "vosk-model-ru-0.42 — 1.8 ГБ, точнее по-русски",
        "size_mb": 1848,
        "url": "https://alphacephei.com/vosk/models/vosk-model-ru-0.42.zip",
    },
}

FW_MODELS = {
    "tiny": {"label": "tiny — 75 МБ, самый быстрый", "size_mb": 75},
    "base": {"label": "base — 145 МБ", "size_mb": 145},
    "small": {"label": "small — 480 МБ, баланс для CPU", "size_mb": 480},
    "medium": {"label": "medium — 1.5 ГБ", "size_mb": 1530},
    "large-v3-turbo": {"label": "large-v3-turbo — 1.6 ГБ, лучшее качество на GPU", "size_mb": 1620},
    "large-v3": {"label": "large-v3 — 3.1 ГБ, максимум качества", "size_mb": 3090},
}

WCPP_MODELS = {
    "ggml-tiny.bin": {"label": "ggml-tiny — 74 МБ, самый быстрый", "size_mb": 74},
    "ggml-base.bin": {"label": "ggml-base — 141 МБ", "size_mb": 141},
    "ggml-small.bin": {"label": "ggml-small — 465 МБ, баланс", "size_mb": 465},
    "ggml-medium-q5_0.bin": {"label": "ggml-medium-q5_0 — 514 МБ", "size_mb": 514},
    "ggml-large-v3-turbo-q5_0.bin": {"label": "ggml-large-v3-turbo-q5_0 — 547 МБ, рекомендую", "size_mb": 547},
    "ggml-large-v3-q5_0.bin": {"label": "ggml-large-v3-q5_0 — 1.0 ГБ, максимум", "size_mb": 1031},
}

_ENGINE_MODELS = {ENGINE_VOSK: VOSK_MODELS, ENGINE_FW: FW_MODELS, ENGINE_WCPP: WCPP_MODELS}

# tinyasr (github.com/dkaraush/tinyasr, GPL-3.0) — потоковый движок на Rust.
# Модели лежат на GitHub (raw.githubusercontent.com), ревизия зафиксирована.
TINYASR_REVISION = "979d2682ddc14cf88ddedf9e661049765f239143"
TINYASR_BASE_URL = f"https://raw.githubusercontent.com/dkaraush/tinyasr/{TINYASR_REVISION}/models/"
TINYASR_VAD_FILE = "silero_vad.onnx.gz"
TINYASR_VAD_SHA256 = "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13"
TINYASR_VAD_SIZE_MB = 2
TINYASR_LANG = "ru"            # язык распознавания для tinyasr
TINYASR_MODELS = {
    "en-ru-uk": {
        "label": "en-ru-uk — 32 МБ, русский/английский/украинский, рекомендую",
        "size_mb": 32,
        "sha256": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
    },
    "en-es-it-pt": {
        "label": "en-es-it-pt — 31 МБ, английский/испанский/итальянский/португальский",
        "size_mb": 31,
        "sha256": "7f2dcfcf16abd076769291aff538afa48ae08697c1ec69b90c7b9896f28b2e20",
    },
    "fr-de": {
        "label": "fr-de — 31 МБ, французский/немецкий",
        "size_mb": 31,
        "sha256": "bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226",
    },
    "tr-az": {
        "label": "tr-az — 30 МБ, турецкий/азербайджанский",
        "size_mb": 30,
        "sha256": "84120b4649fa4d0d44888ef149d03cac9e4cdfd895d3dd17739f07cc63c85f67",
    },
    "ar": {
        "label": "ar — 30 МБ, арабский",
        "size_mb": 30,
        "sha256": "5fe1ead077de58c3ad899b9ca8f25bf64797872ca8f8a380d41a8ed927e8cbb4",
    },
    "en-fa": {
        "label": "en-fa — 29 МБ, английский/персидский",
        "size_mb": 29,
        "sha256": "026ec5da9f9eede7619f2c18e1fe2766a389dd6368f998572d2edc7cb9e36411",
    },
    "en-km": {
        "label": "en-km — 29 МБ, английский/кхмерский",
        "size_mb": 29,
        "sha256": "3c967ecf85208ef859f8610084df306b844f01a82f072aeda1413f960774d590",
    },
    "hi-mr-ur": {
        "label": "hi-mr-ur — 30 МБ, хинди/маратхи/урду",
        "size_mb": 30,
        "sha256": "5f537351717b1770462a9d5b5c073e02a8f861b7610afcf517f7b7127cff3840",
    },
    "id-ms": {
        "label": "id-ms — 30 МБ, индонезийский/малайский",
        "size_mb": 30,
        "sha256": "6182c427226c7ac59e92690fb86cde8414eba8ecb41af1d048bfb19d0e552756",
    },
    "uz": {
        "label": "uz — 33 МБ, узбекский",
        "size_mb": 33,
        "sha256": "525696fb30a35ca5adb5615faec55553f451b9c2aa5401b33fa15bec2ae833b6",
    },
    "zh": {
        "label": "zh — 36 МБ, китайский",
        "size_mb": 36,
        "sha256": "5c381dab6ed388ac485c957835e3fe0d67edaebf00c98163b0666dabab478eea",
    },
}
_ENGINE_MODELS[ENGINE_TINYASR] = TINYASR_MODELS

WCPP_BIN_URL = "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip"
WCPP_BIN_SIZE_MB = 9
WCPP_MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
WHISPER_LANG = "ru"            # язык распознавания для Whisper-движков
_FW_ALLOW_PATTERNS = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

# репозитории моделей faster-whisper на HuggingFace
FW_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "large-v3": "Systran/faster-whisper-large-v3",
}
_FW_MODEL_FILES = ["config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.txt", "vocabulary.json"]
_FW_REQUIRED_FILES = ("config.json", "model.bin")

MAX_COMMAND_LEN = 1000

# --- проверка CUDA для faster-whisper ---------------------------------------
# CTranslate2 (faster-whisper) на Windows подгружает cuBLAS 12 только при первом
# encode. Если библиотеки нет — или CUDA «зависает» — проверка выполняется в
# отдельном потоке с таймаутом и только один раз; иначе голос навсегда остаётся
# в состоянии «загружаю faster-whisper…» и не переключается на Vosk.
_FW_CUDA_LOCK = threading.Lock()
_FW_CUDA_DISABLED = ""        # причина, по которой CUDA отключена в этом процессе
_CUDA_DLL_HANDLES: list = []  # держим хендлы add_dll_directory живыми


def _ensure_cuda_dll_paths() -> None:
    """Добавляет в поиск DLL каталоги pip-пакетов nvidia (cuBLAS/cuDNN), если они есть.

    `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` кладёт библиотеки в
    site-packages\\nvidia\\...\\bin, а не в PATH — без этого CTranslate2 их не находит.
    """
    if os.name != "nt":
        return
    try:
        import site
    except Exception:  # noqa: BLE001
        return
    cands: list[Path] = []
    bases: list[str] = []
    try:
        bases += list(site.getsitepackages())
    except Exception:  # noqa: BLE001
        pass
    try:
        bases.append(site.getusersitepackages())
    except Exception:  # noqa: BLE001
        pass
    for base in bases:
        b = Path(base) / "nvidia"
        cands += [b / "cublas" / "bin", b / "cudnn" / "bin", b / "cuda_nvrtc" / "bin"]
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        cands.append(Path(cuda_path) / "bin")
    cur = os.environ.get("PATH", "")
    parts = {p.lower() for p in cur.split(os.pathsep) if p}
    for d in cands:
        if not d.is_dir():
            continue
        sd = str(d)
        try:
            if sd.lower() not in parts:
                os.environ["PATH"] = sd + os.pathsep + os.environ.get("PATH", "")
                parts.add(sd.lower())
            if hasattr(os, "add_dll_directory"):
                _CUDA_DLL_HANDLES.append(os.add_dll_directory(sd))
        except Exception:  # noqa: BLE001
            pass


def _cuda_runtime_missing() -> str:
    """→ причина недоступности CUDA (если не хватает cuBLAS 12), иначе ''."""
    if os.name != "nt":
        return ""
    _ensure_cuda_dll_paths()
    import ctypes
    missing: list[str] = []
    for dll in ("cublas64_12.dll", "cublasLt64_12.dll"):
        try:
            ctypes.WinDLL(dll)
        except OSError:
            missing.append(dll)
    return ("не найдены " + ", ".join(missing)) if missing else ""


def _probe_fw_cuda(mdir: Path, timeout: float = 12.0):
    """Пробная загрузка faster-whisper на GPU в отдельном потоке с таймаутом.

    Возвращает (model, None) при успехе или (None, причина), если CUDA
    недоступна/зависла. Поток-демон, зависший в CUDA, не мешает перейти на CPU.
    """
    out: dict = {}

    def work() -> None:
        try:
            from faster_whisper import WhisperModel
            import numpy as np

            model = WhisperModel(str(mdir), device="cuda", compute_type="float16", local_files_only=True)
            # ошибка CUDA всплывает только при первом распознавании
            probe = np.zeros(int(SAMPLE_RATE * 0.5), dtype=np.float32)
            list(model.transcribe(probe, language=WHISPER_LANG, beam_size=1, vad_filter=False)[0])
            out["model"] = model
        except Exception as e:  # noqa: BLE001
            out["error"] = str(e).splitlines()[0][:140] if str(e) else e.__class__.__name__

    th = threading.Thread(target=work, daemon=True, name="sky-fw-cuda-probe")
    th.start()
    th.join(timeout)
    if th.is_alive():
        return None, f"проверка CUDA не завершилась за {timeout:.0f} с"
    if out.get("model") is not None:
        return out["model"], None
    return None, out.get("error") or "CUDA недоступна"

# «дайв» в разных вариантах распознавания (модель может услышать «дав», «дайф» …)
_DIVE_VARIANTS = {"дайв", "дайф", "дав", "даф", "дейв", "дэйв", "вайв", "вейв", "вайф", "дай", "дей"}

# латиница в настройках ключевых слов → кириллическая запись
_LATIN_MAP = {
    "sky": "скай дайв",
    "sky": "скай",
    "skai": "скай",
    "skay": "скай",
    "hey": "эй",
    "ok": "окей",
    "okay": "окей",
}

STOP_WORDS = {"стоп", "остановись", "останови", "остановить", "хватит", "прекрати", "стой", "замолчи", "отмена", "отмени", "отменить", "stop"}
PAUSE_WORDS = {"пауза", "паузу", "подожди", "замри", "приостанови", "паузу"}
RESUME_WORDS = {"продолжи", "продолжай", "дальше", "продолжить", "возобнови", "продолжаем"}
CANCEL_WORDS = {"отмена", "отмени", "отменить", "неважно", "не надо", "передумал", "ничего", "отбой"}
YES_WORDS = {"да", "давай", "ага", "угу", "ок", "окей", "хорошо", "подтверждаю", "подтвердить",
             "верно", "точно", "согласен", "согласна", "делай", "выполняй", "разрешаю",
             "удаляй", "yes", "ok", "okay"}
NO_WORDS = {"нет", "неа", "не", "не надо", "не нужно", "не подтверждаю", "запрещаю",
            "не делай", "не удаляй", "не трогай", "передумал", "no", "cancel"}
_ORDINAL_WORDS = {
    "первый": 1, "первого": 1, "один": 1, "одна": 1, "раз": 1,
    "второй": 2, "второго": 2, "два": 2, "две": 2,
    "третий": 3, "третьего": 3, "три": 3,
    "четвертый": 4, "четвертого": 4, "четыре": 4,
    "пятый": 5, "пятого": 5, "пять": 5,
    "шестой": 6, "шестого": 6, "шесть": 6,
}


def _match_option(text: str, options: list[str]) -> int:
    """Находит индекс варианта ответа по номеру («2», «второй», «вариант 2») или тексту."""
    t = norm_text(text)
    if not t or not options:
        return -1
    stripped = re.sub(r"^(?:выбери|выбираю|выбрать|вариант|номер|ответ|пункт)\s+", "", t).strip()
    for cand in {t, stripped}:
        if not cand:
            continue
        if cand.isdigit():
            idx = int(cand) - 1
            if 0 <= idx < len(options):
                return idx
        if cand in _ORDINAL_WORDS:
            idx = _ORDINAL_WORDS[cand] - 1
            if 0 <= idx < len(options):
                return idx
    for i, o in enumerate(options):
        no = norm_text(o)
        if no and (no == t or no == stripped):
            return i
    hits = [i for i, o in enumerate(options)
            if norm_text(o) and (norm_text(o) in t or (len(t) >= 3 and t in norm_text(o)))]
    if len(hits) == 1:
        return hits[0]
    return -1


# ---------------------------------------------------------------------------
# Текст: нормализация, ключевые слова, разбор фразы
# ---------------------------------------------------------------------------
_NON_RU = re.compile(r"[^а-яa-z0-9 ]+")
_SPACES = re.compile(r"\s+")


def norm_text(text: str) -> str:
    """Нижний регистр, ё→е, только русские/латинские буквы, цифры и пробелы.

    Латиница сохраняется: Whisper пишет «Steam», «Discord», «Telegram» латиницей —
    такие слова должны дойти до агента как есть.
    """
    s = str(text or "").lower().replace("ё", "е")
    s = _NON_RU.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def _translit_latin(text: str, drop_unknown: bool = True) -> str:
    """Заменяет латинские слова из настроек на кириллицу (sky → скай).

    drop_unknown=True — незнакомые латинские слова выбрасываются (для ключевых слов),
    drop_unknown=False — остаются как есть (для распознанной фразы с «Steam»).
    """
    def repl(m: re.Match) -> str:
        w = m.group(0).lower()
        if w in _LATIN_MAP:
            return _LATIN_MAP[w]
        return "" if drop_unknown else w

    return re.sub(r"[A-Za-z]+", repl, str(text or ""))


def _edit_distance(a: str, b: str, limit: int = 1) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _tok_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    # длинные слова — допускаем одну опечатку распознавания
    if min(len(a), len(b)) >= 5 and abs(len(a) - len(b)) <= 1 and _edit_distance(a, b, 1) <= 1:
        return True
    return False


def parse_wake_words(raw: str) -> list[tuple[str, ...]]:
    """«скай, скай дайв, эй скай» → [('скай',), ('скай','дайв'), ('эй','скай')] (длинные — первыми)."""
    out: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for part in re.split(r"[,;\n]+", str(raw or "")):
        s = norm_text(_translit_latin(part))
        if not s:
            continue
        words = tuple(s.split())
        if words and words not in seen:
            seen.add(words)
            out.append(words)
    out.sort(key=len, reverse=True)
    return out


def _looks_like_dive(tok: str) -> bool:
    if tok in _DIVE_VARIANTS:
        return True
    return len(tok) >= 3 and _edit_distance(tok, "дайв", 1) <= 1


def find_wake(tokens: list[str], phrases: list[tuple[str, ...]]):
    """Ищет ключевую фразу в токенах. → (начало, конец) или None."""
    for pos in range(len(tokens)):
        for phrase in phrases:
            end = pos + len(phrase)
            if end > len(tokens):
                continue
            if all(_tok_eq(tokens[pos + i], phrase[i]) for i in range(len(phrase))):
                return pos, end
    return None


def split_wake(text: str, phrases: list[tuple[str, ...]]) -> tuple[bool, str]:
    """→ (найдено ли ключевое слово, текст команды после него)."""
    toks = norm_text(_translit_latin(text, drop_unknown=False)).split()
    if not toks:
        return False, ""
    m = find_wake(toks, phrases)
    if not m:
        return False, ""
    pos, end = m
    phrase = [p for p in phrases if pos + len(p) == end and all(_tok_eq(toks[pos + i], p[i]) for i in range(len(p)))]
    # «скай» + «дайв»/«дав»/«дайф» … — съедаем второе слово, чтобы оно не попало в команду
    if phrase and len(phrase[0]) == 1 and end < len(toks) and _looks_like_dive(toks[end]):
        end += 1
    rest = " ".join(toks[end:])
    return True, rest


def parse_command(text: str) -> str:
    """Чистит текст команды: убирает вежливые вставки в начале, ограничивает длину."""
    t = norm_text(text)
    for filler in ("пожалуйста", "слушай", "ну"):
        if t.startswith(filler + " "):
            t = t[len(filler) + 1:].strip()
    if not t:
        return ""
    if len(t) > MAX_COMMAND_LEN:
        t = t[:MAX_COMMAND_LEN].rsplit(" ", 1)[0]
    return t[:1].upper() + t[1:]


# ---------------------------------------------------------------------------
# Модель и устройства
# ---------------------------------------------------------------------------
def models_root() -> Path:
    return app_dir() / "models"


# ---- каталог движков и моделей --------------------------------------------
def canon_wcpp_model(name: str) -> str:
    """«small» / «ggml-small» / «large-v3-turbo-q5_0» → имя файла ggml-*.bin."""
    m = str(name or "").strip()
    if not m:
        return ""
    if not m.startswith("ggml-"):
        m = "ggml-" + m
    if not m.endswith(".bin"):
        m += ".bin"
    return m


def engine_of(cfg) -> str:
    e = str(cfg.get("voice_engine") or ENGINE_DEFAULT).strip().lower()
    return e if e in ENGINES else ENGINE_DEFAULT


def resolve_model(engine: str, model) -> str:
    """Проверяет модель по каталогу движка; при неизвестной — модель по умолчанию."""
    catalog = _ENGINE_MODELS.get(engine) or {}
    m = str(model or "").strip()
    if engine == ENGINE_WCPP:
        m = canon_wcpp_model(m)
    if m in catalog:
        return m
    return ENGINE_DEFAULT_MODEL.get(engine, MODEL_NAME)


def model_info(engine: str, model: str) -> dict:
    return (_ENGINE_MODELS.get(engine) or {}).get(model) or {"label": model, "size_mb": 0}


# ---- пути моделей ----------------------------------------------------------
def vosk_dir(name: str | None = None) -> Path:
    return models_root() / (name or MODEL_NAME)


def vosk_ready(name: str | None = None) -> bool:
    d = vosk_dir(name)
    return d.is_dir() and ((d / "am").is_dir() or (d / "conf").is_dir())


def model_dir() -> Path:
    return vosk_dir(MODEL_NAME)


def model_ready() -> bool:
    return vosk_ready(MODEL_NAME)


def fw_root() -> Path:
    return models_root() / "faster-whisper"


def fw_dir(name: str) -> Path:
    return fw_root() / str(name)


def fw_ready(name: str) -> bool:
    return (fw_dir(name) / "model.bin").is_file()


def wcpp_root() -> Path:
    return models_root() / "whisper.cpp"


def wcpp_bin_dir() -> Path:
    return wcpp_root() / "bin"


def wcpp_exe() -> Path | None:
    for cand in (wcpp_bin_dir() / "Release" / "whisper-cli.exe", wcpp_bin_dir() / "whisper-cli.exe"):
        if cand.is_file():
            return cand
    return None


def wcpp_models_dir() -> Path:
    return wcpp_root() / "models"


def wcpp_model_path(name: str) -> Path:
    return wcpp_models_dir() / str(name)


def wcpp_ready(name: str) -> bool:
    return wcpp_model_path(name).is_file()


def tinyasr_root() -> Path:
    return models_root() / "tinyasr"


def tinyasr_model_path(name: str) -> Path:
    return tinyasr_root() / (str(name) + ".tzf.gz")


def tinyasr_vad_path() -> Path:
    return tinyasr_root() / TINYASR_VAD_FILE


def tinyasr_ready(name: str) -> bool:
    return tinyasr_model_path(name).is_file() and tinyasr_vad_path().is_file()


def engine_model_ready(engine: str, model: str) -> bool:
    if engine == ENGINE_VOSK:
        return vosk_ready(model)
    if engine == ENGINE_FW:
        return fw_ready(model)
    if engine == ENGINE_WCPP:
        return wcpp_exe() is not None and wcpp_ready(model)
    if engine == ENGINE_TINYASR:
        return tinyasr_ready(model)
    return False


def engine_deps(engine: str) -> tuple[bool, str]:
    """→ (библиотеки для движка установлены?, подсказка как установить)."""
    try:
        import sounddevice  # noqa: F401
    except Exception:
        return False, "Не установлена библиотека sounddevice — выполните: python -m pip install sounddevice"
    if engine == ENGINE_VOSK:
        try:
            import vosk  # noqa: F401
        except Exception:
            return False, "Не установлена библиотека vosk — выполните: python -m pip install vosk"
        return True, ""
    try:
        import numpy  # noqa: F401
    except Exception:
        return False, "Не установлена библиотека numpy — выполните: python -m pip install numpy"
    if engine == ENGINE_FW:
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            return False, "Не установлен faster-whisper — выполните: python -m pip install faster-whisper"
    if engine == ENGINE_TINYASR:
        try:
            import tinyasr  # noqa: F401
        except Exception:
            return False, (
                "Не установлен tinyasr — выполните: python -m pip install tinyasr "
                "(на Windows нужно собрать из исходников, см. README)"
            )
    return True, ""


def engines_info() -> list[dict]:
    """Каталог движков и моделей для веб-интерфейса (что установлено, что скачано)."""
    out: list[dict] = []
    for e in ENGINES:
        ok, hint = engine_deps(e)
        models = []
        for mid, info in _ENGINE_MODELS[e].items():
            models.append({
                "id": mid,
                "label": info["label"],
                "size_mb": info["size_mb"],
                "ready": engine_model_ready(e, mid),
                "default": mid == ENGINE_DEFAULT_MODEL[e],
            })
        out.append({"id": e, "label": ENGINE_LABELS[e], "deps": ok, "deps_hint": hint, "models": models})
    return out


def deps_available() -> bool:
    ok, _ = engine_deps(ENGINE_VOSK)
    return ok


def list_input_devices() -> list[dict]:
    """Список устройств ввода звука (микрофонов) через sounddevice."""
    try:
        import sounddevice as sd
    except Exception:
        return []
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception:
        return []
    out: list[dict] = []
    for i, d in enumerate(devices):
        try:
            if int(d.get("max_input_channels") or 0) <= 0:
                continue
            api = ""
            hi = d.get("hostapi")
            if isinstance(hi, int) and 0 <= hi < len(hostapis):
                api = str(hostapis[hi].get("name") or "")
            out.append({
                "index": int(i),
                "name": str(d.get("name") or f"Устройство {i}"),
                "hostapi": api,
                "channels": int(d.get("max_input_channels") or 0),
            })
        except Exception:
            continue
    return out


def _download_file(url: str, dest: Path, stop_ev: threading.Event, on_progress=None) -> bool:
    """Скачивает файл по URL во временный .part и переименовывает. → True при успехе, False при отмене."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Sky/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if stop_ev.is_set():
                    return False
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)
        if stop_ev.is_set():
            return False
        tmp.replace(dest)
        return True
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _sha256_file(path: Path) -> str:
    """SHA-256 файла (потоково, чтобы не читать модель в память целиком)."""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_zip(dest_root: Path, url: str, name: str, stop_ev: threading.Event, on_progress) -> bool:
    """Скачивает zip-архив и распаковывает в dest_root. → True при успехе, False при отмене."""
    dest_root.mkdir(parents=True, exist_ok=True)
    final = dest_root / (name + ".zip")
    if not _download_file(url, final, stop_ev, on_progress):
        return False
    try:
        with zipfile.ZipFile(final) as z:
            root = dest_root.resolve()
            for n in z.namelist():
                target = (dest_root / n).resolve()
                if root not in target.parents and target != root:
                    raise ValueError("подозрительный путь в архиве: " + n)
            z.extractall(dest_root)
        return True
    finally:
        try:
            final.unlink()
        except OSError:
            pass


def _download_model(dest_root: Path, url: str, stop_ev: threading.Event, on_progress) -> bool:
    """Скачивает и распаковывает модель Vosk (обёртка для совместимости)."""
    return _download_zip(dest_root, url, MODEL_NAME, stop_ev, on_progress)


def _to_float32_mono(pcm: bytes):
    """int16 PCM → float32 [-1..1] (numpy)."""
    import numpy as np
    if not pcm:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def _resample(x, src_rate: int, dst_rate: int = SAMPLE_RATE):
    """Линейный ресемплинг float32-сигнала (звук нужно привести к 16 кГц для Whisper)."""
    import numpy as np
    arr = np.asarray(x, dtype=np.float32)
    if src_rate == dst_rate or arr.size == 0:
        return arr
    n = int(round(arr.size * dst_rate / float(src_rate)))
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    src_t = np.arange(arr.size, dtype=np.float64)
    dst_t = np.linspace(0.0, arr.size - 1, num=n, dtype=np.float64)
    return np.interp(dst_t, src_t, arr).astype(np.float32)


class UtteranceSegmenter:
    """Нарезает поток аудио (float32, моно, rate) на фразы по паузам.

    Whisper не потоковый, поэтому речь выделяется энергетическим VAD (RMS):
    короткий preroll перед началом речи, конец фразы — пауза silence_seconds,
    слишком короткие фрагменты отбрасываются, длинные режутся по max_seconds.
    """

    def __init__(self, rate: int = SAMPLE_RATE, silence_seconds: float = 0.9,
                 min_speech_seconds: float = 0.25, max_seconds: float = 12.0,
                 preroll_seconds: float = 0.3, speech_threshold: float = 0.012,
                 noise_factor: float = 3.0) -> None:
        self.rate = int(rate)
        self.silence_seconds = float(silence_seconds)
        self.silence_samples = int(silence_seconds * self.rate)
        self.min_samples = int(min_speech_seconds * self.rate)
        self.max_samples = int(max_seconds * self.rate)
        self.preroll_samples = int(preroll_seconds * self.rate)
        self.speech_threshold = float(speech_threshold)
        self.noise_factor = float(noise_factor)
        self.noise_floor = 0.004
        self._preroll: list = []
        self._preroll_len = 0
        self._speech: list = []
        self._speech_len = 0
        self._silence = 0
        self._speaking = False

    def reset(self) -> None:
        self._preroll = []
        self._preroll_len = 0
        self._clear_speech()

    def set_silence_seconds(self, seconds: float) -> None:
        """Меняет паузу, завершающую фразу (не сбрасывая накопленную речь)."""
        seconds = max(0.2, float(seconds))
        if abs(seconds - self.silence_seconds) < 1e-6:
            return
        self.silence_seconds = seconds
        self.silence_samples = int(seconds * self.rate)

    def _clear_speech(self) -> None:
        self._speech = []
        self._speech_len = 0
        self._silence = 0
        self._speaking = False

    def _is_speech(self, block) -> bool:
        import numpy as np
        if block.size == 0:
            return False
        rms = float(np.sqrt(np.mean(np.square(block))))
        # медленно подстраиваем уровень шума по тихим блокам
        if rms < self.noise_floor * 1.8:
            self.noise_floor = max(0.0005, self.noise_floor * 0.95 + rms * 0.05)
        thresh = max(self.speech_threshold, self.noise_floor * self.noise_factor)
        return rms >= thresh

    def _flush(self):
        """Завершает текущую фразу. → float32 массив или None (слишком короткая)."""
        import numpy as np
        if not self._speech:
            self._clear_speech()
            return None
        speech_len = self._speech_len - self._silence
        if speech_len < self.min_samples:
            self._clear_speech()
            return None
        utt = np.concatenate(self._speech).astype(np.float32)
        if utt.size > self.max_samples:
            utt = utt[: self.max_samples]
        self._clear_speech()
        return utt

    def feed(self, samples) -> list:
        """Добавляет блок аудио; возвращает список готовых фраз (float32)."""
        import numpy as np
        x = np.asarray(samples, dtype=np.float32)
        out: list = []
        if x.size == 0:
            return out
        if self._is_speech(x):
            if not self._speaking:
                self._speaking = True
                self._speech = list(self._preroll)
                self._speech_len = self._preroll_len
                self._preroll = []
                self._preroll_len = 0
            # короткая пауза внутри фразы: речь продолжилась — счётчик тишины сбрасываем,
            # иначе накопленные паузы между словами разрезают фразу на куски
            self._silence = 0
            self._speech.append(x)
            self._speech_len += x.size
            if self._speech_len >= self.max_samples:
                utt = self._flush()
                if utt is not None:
                    out.append(utt)
        elif self._speaking:
            self._speech.append(x)
            self._speech_len += x.size
            self._silence += x.size
            if self._silence >= self.silence_samples:
                utt = self._flush()
                if utt is not None:
                    out.append(utt)
        else:
            self._preroll.append(x)
            self._preroll_len += x.size
            while self._preroll and self._preroll_len - self._preroll[0].size >= self.preroll_samples:
                self._preroll_len -= self._preroll[0].size
                self._preroll.pop(0)
        return out


def _beep(seq: list[tuple[int, int]]) -> None:
    """Короткие звуковые сигналы (winsound), не блокируют вызывающий поток."""
    def run() -> None:
        try:
            import winsound
            for freq, dur in seq:
                winsound.Beep(int(freq), int(dur))
        except Exception:
            pass

    threading.Thread(target=run, daemon=True, name="sky-beep").start()


# ---------------------------------------------------------------------------
# Слушатель
# ---------------------------------------------------------------------------
class VoiceListener:
    """Постоянно слушает микрофон и реагирует на ключевое слово."""

    def __init__(self, cfg, bus, agent) -> None:
        self.cfg = cfg
        self.bus = bus
        self.agent = agent
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._tls = threading.local()       # у каждого потока прослушивания своё событие остановки
        self._cur_stop_ev = threading.Event()
        self._gen = 0
        self._q: queue.Queue | None = None
        self._stream = None
        self._state = "off"          # off | loading | downloading | listening | awake | error
        self._error = ""
        self._partial = ""
        self._last_text = ""
        self._last_command = ""
        self._wake_hits = 0
        self._commands = 0
        self._awake_until = 0.0
        self._download: dict | None = None
        self._device_name = ""
        self._last_partial_emit = 0.0
        self._last_dl_emit = 0.0
        self._log_seq = 0

    # ---- состояние ------------------------------------------------------
    @property
    def _stop_ev(self) -> threading.Event:
        """Событие остановки текущего потока прослушивания (вне потока — актуальное)."""
        ev = getattr(self._tls, "stop_ev", None)
        return ev if ev is not None else self._cur_stop_ev

    def _is_current(self) -> bool:
        """False, если этот поток прослушивания уже заменён новым (старый «зависший»)."""
        gen = getattr(self._tls, "gen", None)
        return gen is None or gen == self._gen

    def status(self) -> dict:
        engine = engine_of(self.cfg)
        model = resolve_model(engine, self.cfg.get("voice_model"))
        info = model_info(engine, model)
        deps_ok, deps_hint = engine_deps(engine)
        with self._lock:
            th = self._thread
            running = bool(th is not None and th.is_alive())
            enabled = running and self._state in ("loading", "downloading", "listening", "awake")
            return {
                "state": self._state,
                "running": running,
                "enabled": enabled,
                "error": self._error,
                "partial": self._partial,
                "last_text": self._last_text,
                "last_command": self._last_command,
                "wake_hits": self._wake_hits,
                "commands": self._commands,
                "wake_words": [w.strip() for w in str(self.cfg.get("voice_wake_words") or "").split(",") if w.strip()],
                "timeout": int(self.cfg.get("voice_timeout") or 8),
                "auto_start": bool(self.cfg.get("voice_auto_start", True)),
                "device": str(self.cfg.get("voice_device") or ""),
                "device_name": self._device_name,
                "engine": engine,
                "model": model,
                "model_ready": engine_model_ready(engine, model),
                "download": dict(self._download) if self._download else None,
                "deps": deps_ok,
                "deps_hint": deps_hint,
                "model_size_mb": info.get("size_mb") or 0,
                "engines": engines_info(),
            }

    def _emit(self) -> None:
        try:
            self.bus.emit({"type": "voice", "voice": self.status()})
        except Exception:
            pass

    def _set_state(self, state: str, error: str = "") -> None:
        with self._lock:
            if not self._is_current():
                return
            self._state = state
            self._error = error
            if state != "awake":
                self._awake_until = 0.0
            if state != "listening" and state != "awake":
                self._partial = ""
        self._emit()

    def _log(self, msg: str, level: str = "info") -> None:
        with self._lock:
            self._log_seq += 1
            seq = self._log_seq
        entry = {
            "seq": 0,
            "ts": time.time(),
            "clock": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "level": level,
            "cat": "user",
            "msg": msg,
            "voice": True,
            "n": seq,
        }
        try:
            self.bus.emit({"type": "log", "entry": entry})
        except Exception:
            pass
        if level != "debug":
            try:
                print(f"[{entry['clock'][:8]}] [voice] {msg}", flush=True)
            except Exception:
                pass

    def _fail(self, msg: str) -> None:
        with self._lock:
            if not self._is_current():
                return
            self._state = "error"
            self._error = msg
            self._download = None
            self._partial = ""
        self._log("Голос: " + msg, "error")
        self._emit()

    # ---- управление -----------------------------------------------------
    def start(self) -> dict:
        with self._lock:
            th = self._thread
            if th is not None and th.is_alive():
                return self.status()
            stop_ev = threading.Event()
            self._cur_stop_ev = stop_ev
            self._gen += 1
            gen = self._gen
            self._state = "loading"
            self._error = ""
            self._partial = ""
            self._download = None
            self._awake_until = 0.0
            self._device_name = ""
            th = threading.Thread(target=self._run, args=(stop_ev, gen), name="sky-voice", daemon=True)
            self._thread = th
        self._log("Голос: включаю прослушивание микрофона…")
        self._emit()
        th.start()
        return self.status()

    def stop(self) -> None:
        with self._lock:
            th = self._thread
            stream = self._stream
            stop_ev = self._cur_stop_ev
        if th is None:
            with self._lock:
                was = self._state != "off"
                self._state = "off"
                self._error = ""
                self._download = None
                self._partial = ""
            if was:
                self._emit()
            return
        stop_ev.set()
        with self._lock:
            self._gen += 1
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
        th.join(timeout=4.0)
        with self._lock:
            self._thread = None
            self._stream = None
            self._state = "off"
            self._error = ""
            self._download = None
            self._partial = ""
            self._awake_until = 0.0
        self._log("Голос: прослушивание выключено")
        self._emit()

    def restart(self) -> dict:
        self.stop()
        return self.start()

    # ---- аудио ----------------------------------------------------------
    def _audio_cb(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        self._audio_cb_for(self._q)(indata, frames, time_info, status)

    def _audio_cb_for(self, q: queue.Queue | None):  # noqa: ANN001
        """Callback PortAudio, привязанный к очереди конкретного потока прослушивания."""
        def cb(indata, frames, time_info, status) -> None:  # noqa: ANN001
            if q is None:
                return
            try:
                data = bytes(indata)
            except Exception:
                return
            try:
                q.put_nowait(data)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(data)
                except queue.Full:
                    pass
        return cb

    def _resolve_device(self, sd, spec: str):
        spec = str(spec or "").strip()
        if not spec:
            return None
        if spec.isdigit():
            return int(spec)
        low = spec.lower()
        try:
            devices = sd.query_devices()
        except Exception:
            return None
        for i, d in enumerate(devices):
            try:
                if int(d.get("max_input_channels") or 0) > 0 and low in str(d.get("name") or "").lower():
                    return i
            except Exception:
                continue
        return None

    def _open_stream(self, sd, dev, q: queue.Queue | None = None):
        """Пробует 16 кГц, затем собственную частоту устройства. → (stream, rate)"""
        rates: list[int] = [SAMPLE_RATE]
        try:
            info = sd.query_devices(dev, "input") if dev is not None else sd.query_devices(kind="input")
            dr = int(round(float(info.get("default_samplerate") or 0)))
            if dr > 0 and dr not in rates:
                rates.append(dr)
        except Exception:
            pass
        last_err: Exception | None = None
        for rate in rates:
            try:
                stream = sd.RawInputStream(
                    samplerate=rate,
                    blocksize=max(512, int(rate * BLOCK_SECONDS)),
                    device=dev,
                    dtype="int16",
                    channels=1,
                    callback=self._audio_cb if q is None else self._audio_cb_for(q),
                )
                stream.start()
                return stream, rate
            except Exception as e:  # noqa: BLE001
                last_err = e
        raise RuntimeError(str(last_err) if last_err else "неизвестная ошибка")

    # ---- модель и движки ------------------------------------------------
    def _engine_and_model(self) -> tuple[str, str]:
        engine = engine_of(self.cfg)
        model = resolve_model(engine, self.cfg.get("voice_model"))
        return engine, model

    def _dl_cb(self):
        """Колбэк прогресса загрузки: обновляет self._download и шлёт события в UI."""
        def on_progress(done: int, total: int) -> None:
            with self._lock:
                self._download = {"done": done, "total": total}
            now = time.time()
            if now - self._last_dl_emit >= 0.25:
                self._last_dl_emit = now
                self._emit()
        return on_progress

    def _ensure_vosk_model(self, vosk, model_name: str) -> Path | None:
        """Возвращает каталог модели Vosk, при необходимости скачивает её. None — остановлено."""
        if vosk_ready(model_name):
            return vosk_dir(model_name)
        info = model_info(ENGINE_VOSK, model_name)
        url = os.environ.get("SKY_VOSK_URL") or info.get("url") or MODEL_URL
        size_mb = info.get("size_mb") or MODEL_SIZE_MB
        self._set_state("downloading")
        self._log(f"Голос: скачиваю модель распознавания речи {model_name} (~{size_mb} МБ) — только один раз…")
        try:
            ok = _download_zip(models_root(), url, model_name, self._stop_ev, self._dl_cb())
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._download = None
            self._fail(
                f"Не удалось скачать модель распознавания речи ({e}). Проверьте интернет и включите микрофон ещё раз; "
                f"модель можно скачать вручную: {url} → распаковать в {vosk_dir(model_name)}"
            )
            return None
        with self._lock:
            self._download = None
        if not ok:
            return None
        if not vosk_ready(model_name):
            self._fail(f"Архив модели скачан, но каталог {vosk_dir(model_name)} не найден")
            return None
        self._log("Голос: модель распознавания речи готова")
        return vosk_dir(model_name)

    def _ensure_model(self, vosk) -> Path | None:
        return self._ensure_vosk_model(vosk, MODEL_NAME)

    def _ensure_fw_model(self, model_name: str) -> Path | None:
        """Качает файлы модели faster-whisper с HuggingFace в models/faster-whisper/<name>/."""
        dest = fw_dir(model_name)
        if fw_ready(model_name):
            return dest
        repo = FW_REPOS.get(model_name)
        if not repo:
            self._fail(f"Неизвестная модель faster-whisper: {model_name}")
            return None
        size_mb = model_info(ENGINE_FW, model_name).get("size_mb", 0)
        est_total = int(size_mb) * 1024 * 1024
        base = f"https://huggingface.co/{repo}/resolve/main/"
        dest.mkdir(parents=True, exist_ok=True)
        self._set_state("downloading")
        self._log(f"Голос: скачиваю модель faster-whisper {model_name} (~{size_mb} МБ) — только один раз…")
        done_total = 0
        try:
            for fname in _FW_MODEL_FILES:
                target = dest / fname
                if target.is_file() and target.stat().st_size > 0:
                    done_total += target.stat().st_size
                    continue
                base_done = done_total

                def on_progress(done: int, total: int, base_done: int = base_done) -> None:
                    with self._lock:
                        self._download = {"done": base_done + done, "total": max(est_total, base_done + total)}
                    now = time.time()
                    if now - self._last_dl_emit >= 0.25:
                        self._last_dl_emit = now
                        self._emit()

                try:
                    ok = _download_file(base + fname, target, self._stop_ev, on_progress)
                except Exception as e:  # noqa: BLE001
                    if fname not in _FW_REQUIRED_FILES and getattr(e, "code", None) == 404:
                        continue
                    raise
                if not ok:
                    return None
                try:
                    done_total += target.stat().st_size
                except OSError:
                    pass
            if self._stop_ev.is_set():
                return None
            for fname in _FW_REQUIRED_FILES:
                if not (dest / fname).is_file():
                    self._fail(f"Модель faster-whisper скачана не полностью: нет {fname} в {dest}")
                    return None
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._download = None
            self._fail(
                f"Не удалось скачать модель faster-whisper {model_name} ({e}). Проверьте интернет и включите микрофон ещё раз; "
                f"файлы можно скачать вручную: {base} → в {dest}"
            )
            return None
        finally:
            with self._lock:
                self._download = None
        self._log("Голос: модель распознавания речи готова")
        return dest

    def _ensure_wcpp_bin(self) -> Path | None:
        """Качает whisper-bin-x64.zip (whisper-cli.exe + DLL) в models/whisper.cpp/bin/."""
        exe = wcpp_exe()
        if exe is not None:
            return exe
        self._set_state("downloading")
        self._log(f"Голос: скачиваю whisper.cpp (whisper-cli.exe, ~{WCPP_BIN_SIZE_MB} МБ) — только один раз…")
        try:
            ok = _download_zip(wcpp_bin_dir(), WCPP_BIN_URL, "whisper-bin-x64", self._stop_ev, self._dl_cb())
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._download = None
            self._fail(
                f"Не удалось скачать whisper.cpp ({e}). Проверьте интернет и включите микрофон ещё раз; "
                f"архив можно скачать вручную: {WCPP_BIN_URL} → распаковать в {wcpp_bin_dir()}"
            )
            return None
        with self._lock:
            self._download = None
        if not ok:
            return None
        exe = wcpp_exe()
        if exe is None:
            self._fail(f"whisper.cpp скачан, но whisper-cli.exe не найден в {wcpp_bin_dir()}")
            return None
        self._log("Голос: whisper.cpp готов")
        return exe

    def _ensure_wcpp_model(self, model_name: str) -> Path | None:
        """Качает ggml-модель с HuggingFace в models/whisper.cpp/models/."""
        path = wcpp_model_path(model_name)
        if path.is_file():
            return path
        info = model_info(ENGINE_WCPP, model_name)
        url = os.environ.get("SKY_WCPP_MODEL_URL") or (WCPP_MODEL_BASE_URL + model_name)
        size_mb = info.get("size_mb", 0)
        self._set_state("downloading")
        self._log(f"Голос: скачиваю модель whisper.cpp {model_name} (~{size_mb} МБ) — только один раз…")
        try:
            ok = _download_file(url, path, self._stop_ev, self._dl_cb())
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._download = None
            self._fail(
                f"Не удалось скачать модель whisper.cpp {model_name} ({e}). Проверьте интернет и включите микрофон ещё раз; "
                f"файл можно скачать вручную: {url} → в {path}"
            )
            return None
        with self._lock:
            self._download = None
        if not ok:
            return None
        if not path.is_file():
            self._fail(f"Модель whisper.cpp не найдена: {path}")
            return None
        self._log("Голос: модель распознавания речи готова")
        return path

    def _ensure_tinyasr_model(self, model_name: str) -> Path | None:
        """Качает модель tinyasr и Silero VAD в models/tinyasr/ с проверкой SHA-256."""
        path = tinyasr_model_path(model_name)
        vad = tinyasr_vad_path()
        info = model_info(ENGINE_TINYASR, model_name)
        if tinyasr_ready(model_name):
            return path
        files: list[tuple[Path, str, str, int]] = []
        if not path.is_file():
            files.append((
                path,
                TINYASR_BASE_URL + model_name + ".tzf.gz",
                str(info.get("sha256") or ""),
                int(info.get("size_mb") or 0),
            ))
        if not vad.is_file():
            files.append((vad, TINYASR_BASE_URL + TINYASR_VAD_FILE, TINYASR_VAD_SHA256, TINYASR_VAD_SIZE_MB))
        total_mb = sum(f[3] for f in files)
        self._set_state("downloading")
        self._log(f"Голос: скачиваю модель tinyasr {model_name} (~{total_mb} МБ) — только один раз…")
        try:
            for target, url, sha, _size_mb in files:
                if self._stop_ev.is_set():
                    return None
                ok = _download_file(url, target, self._stop_ev, self._dl_cb())
                if not ok:
                    return None
                if sha and _sha256_file(target).lower() != sha.lower():
                    try:
                        target.unlink()
                    except OSError:
                        pass
                    self._fail(
                        f"Файл {target.name} скачан с ошибкой (не совпала контрольная сумма). "
                        "Проверьте интернет и включите микрофон ещё раз."
                    )
                    return None
        except Exception as e:  # noqa: BLE001
            self._fail(
                f"Не удалось скачать модель tinyasr {model_name} ({e}). Проверьте интернет и включите микрофон ещё раз; "
                f"файлы можно скачать вручную: {TINYASR_BASE_URL} → в {tinyasr_root()}"
            )
            return None
        finally:
            with self._lock:
                self._download = None
        if self._stop_ev.is_set():
            return None
        if not tinyasr_ready(model_name):
            self._fail(f"Модель tinyasr скачана не полностью: {tinyasr_root()}")
            return None
        self._log("Голос: модель распознавания речи готова")
        return path

    # ---- загрузка моделей в память ---------------------------------------
    def _load_fw_model(self, mdir: Path):
        from faster_whisper import WhisperModel

        global _FW_CUDA_DISABLED
        reason = _FW_CUDA_DISABLED or _cuda_runtime_missing()
        if not reason:
            try:
                import ctranslate2
                if int(ctranslate2.get_cuda_device_count()) <= 0:
                    reason = "CUDA-устройство не найдено"
            except Exception as e:  # noqa: BLE001
                reason = str(e) or e.__class__.__name__
        if not reason:
            with _FW_CUDA_LOCK:
                # пока ждали блокировку, другой поток мог уже выяснить, что CUDA не работает
                reason = _FW_CUDA_DISABLED or _cuda_runtime_missing()
                if not reason:
                    self._log("Голос: загружаю faster-whisper на GPU (CUDA, float16)…")
                    model, err = _probe_fw_cuda(mdir)
                    if model is not None:
                        return model
                    reason = err or "CUDA недоступна"
                    _FW_CUDA_DISABLED = reason
        if reason:
            self._log(f"Голос: GPU недоступна ({reason}) — загружаю на CPU", "warn")
        self._log(f"Голос: загружаю faster-whisper {mdir.name} на CPU (int8)…")
        return WhisperModel(str(mdir), device="cpu", compute_type="int8", local_files_only=True)

    def _load_tinyasr_model(self, model_path: Path):
        import tinyasr

        threads = max(1, min(8, int(os.cpu_count() or 4)))
        self._log(f"Голос: загружаю tinyasr {model_path.name} (потоков: {threads})…")
        return tinyasr.Model(str(model_path), vad=str(tinyasr_vad_path()), offline=True, threads=threads)

    # ---- распознавание ---------------------------------------------------
    def _fw_transcribe(self, model, audio) -> str:
        segments, _info = model.transcribe(
            audio,
            language=WHISPER_LANG,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
            no_speech_threshold=0.6,
        )
        return " ".join(str(getattr(seg, "text", "") or "").strip() for seg in segments).strip()

    def _wcpp_transcribe(self, exe: Path, model_path: Path, audio) -> str:
        import numpy as np
        arr = np.clip(np.asarray(audio, dtype=np.float32) * 32767.0, -32768, 32767).astype("<i2")
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tmp = Path(tf.name)
            with wave.open(str(tmp), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes(arr.tobytes())
            threads = max(2, min(8, int(os.cpu_count() or 4)))
            cmd = [
                str(exe), "-m", str(model_path), "-f", str(tmp), "-l", WHISPER_LANG,
                "-nt", "-np", "-t", str(threads), "-bs", "1", "-bo", "1",
            ]
            kwargs: dict = {"capture_output": True, "timeout": 120}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(cmd, cwd=str(exe.parent), **kwargs)
            out = proc.stdout.decode("utf-8", errors="replace") if isinstance(proc.stdout, (bytes, bytearray)) else str(proc.stdout or "")
            if proc.returncode != 0:
                err = proc.stderr.decode("utf-8", errors="replace") if isinstance(proc.stderr, (bytes, bytearray)) else str(proc.stderr or "")
                self._log(f"Голос: whisper-cli завершился с кодом {proc.returncode}: {err.strip()[:300]}", "warn")
                return ""
            lines = []
            for ln in out.splitlines():
                s = ln.strip()
                if not s or s.startswith(("whisper_", "system_info", "main:", "ggml_", "load_backend", "whisper_init", "whisper_model")):
                    continue
                lines.append(s)
            text = " ".join(lines)
            text = re.sub(r"\[[^\]]*\]", " ", text)
            text = re.sub(r"\([^)]*\)", " ", text)
            return re.sub(r"\s+", " ", text).strip()
        finally:
            try:
                if tmp is not None and tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    # ---- вспомогательное для циклов ---------------------------------------
    def _read_chunk(self, timeout: float = 0.2):
        q = getattr(self._tls, "q", None) or self._q
        if q is None:
            time.sleep(min(timeout, 0.05))
            return None
        try:
            return q.get(timeout=timeout)
        except queue.Empty:
            return None

    def _handle_utterance(self, audio, transcribe) -> None:
        if not self._is_current() or self._stop_ev.is_set():
            return
        dur = len(audio) / float(SAMPLE_RATE)
        self._on_partial("…")
        t0 = time.time()
        try:
            text = transcribe(audio)
        except Exception as e:  # noqa: BLE001
            self._log(f"Голос: ошибка распознавания: {e}", "warn")
            text = ""
        if not self._is_current() or self._stop_ev.is_set():
            return
        self._log(f"Голос: фраза ({dur:.1f} с, распознано за {time.time() - t0:.1f} с): «{text}»", "debug")
        with self._lock:
            self._partial = ""
        t = norm_text(text)
        if t:
            self._on_final(t)
        else:
            self._emit()

    def _loop_whisper(self, rate: int, transcribe) -> None:
        """Общий цикл для Whisper-движков: VAD-нарезка фраз + распознавание."""
        seg = UtteranceSegmenter(rate)
        while not self._stop_ev.is_set():
            # когда ждём команду после ключевого слова, даём больше времени на паузы
            # внутри фразы («введи… пинкод… 2103»), чтобы она не разрезалась на куски
            seg.set_silence_seconds(1.6 if self._state == "awake" else 0.9)
            chunk = self._read_chunk(0.2)
            if chunk is None:
                self._check_awake_timeout()
                continue
            try:
                x = _resample(_to_float32_mono(chunk), rate, SAMPLE_RATE)
                utterances = seg.feed(x)
            except Exception:  # noqa: BLE001
                continue
            for utt in utterances:
                if self._stop_ev.is_set():
                    break
                self._handle_utterance(utt, transcribe)
            self._check_awake_timeout()

    def _loop_tinyasr(self, rate: int, model) -> None:
        """Потоковое распознавание tinyasr: push PCM → Partial/Commit → фразы.

        tinyasr сам режет речь по VAD и ставит конец фразы (EOU-голова + тишина).
        Фразу отправляем в _on_final, когда Commit заканчивается знаком конца
        предложения (точка/вопрос/восклицание), а накопленные слова сбрасываем;
        всё, что осталось, отдаём при finish() (лимит 5 минут сессии или сбой).
        """
        import numpy as np
        import tinyasr

        try:
            langs = model.languages
        except Exception:  # noqa: BLE001
            langs = ()
        lang = TINYASR_LANG if TINYASR_LANG in langs else (langs[0] if langs else None)

        stream = None
        committed: list = []
        started = 0.0
        session_limit = 290.0       # у tinyasr жёсткий лимит 5 минут на сессию

        def open_stream() -> None:
            nonlocal stream, committed, started
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
            committed = []
            started = time.time()
            stream = model.stream(language=lang)

        def text_of(words) -> str:
            return "".join((" " if i and not w.join else "") + w.text for i, w in enumerate(words))

        def emit_final() -> None:
            nonlocal committed
            words, committed = committed, []
            txt = norm_text(text_of(words))
            if txt:
                self._log(f"Голос: фраза (tinyasr): «{txt}»", "debug")
                self._on_final(txt)
            else:
                with self._lock:
                    self._partial = ""
                self._emit()

        def handle(events, final: bool = False) -> None:
            nonlocal committed
            draft = None
            for ev in events:
                if isinstance(ev, tinyasr.Partial):
                    draft = text_of(committed + list(ev.open) + list(ev.tail))
                elif isinstance(ev, tinyasr.Commit):
                    if ev.words:
                        committed.extend(ev.words)
                        tail = text_of(ev.words).rstrip()
                        if tail and tail[-1] in ".!?…":
                            emit_final()
                            draft = None
            if final:
                emit_final()
            elif draft is not None:
                self._on_partial(draft.strip())

        try:
            open_stream()
            while not self._stop_ev.is_set():
                chunk = self._read_chunk(0.2)
                if chunk is None:
                    self._check_awake_timeout()
                    continue
                if self._stop_ev.is_set():
                    break
                try:
                    if rate == SAMPLE_RATE:
                        pcm = bytes(chunk)
                    else:
                        x = _resample(_to_float32_mono(chunk), rate, SAMPLE_RATE)
                        pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2").tobytes()
                except Exception:  # noqa: BLE001
                    continue
                if not pcm:
                    continue
                try:
                    events = stream.push(pcm)
                except tinyasr.StreamLimitError:
                    try:
                        handle(stream.finish(), final=True)
                    except Exception:  # noqa: BLE001
                        pass
                    open_stream()
                    continue
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: ошибка tinyasr: {e}", "warn")
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    stream = None
                    committed = []
                    try:
                        open_stream()
                    except Exception as e2:  # noqa: BLE001
                        self._fail(f"Не удалось перезапустить распознавание tinyasr: {e2}")
                        return
                    continue
                try:
                    handle(events)
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: ошибка обработки tinyasr: {e}", "warn")
                if time.time() - started > session_limit:
                    try:
                        handle(stream.finish(), final=True)
                    except Exception:  # noqa: BLE001
                        pass
                    open_stream()
                self._check_awake_timeout()
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

    # ---- главный цикл ---------------------------------------------------
    def _loop_vosk(self, vosk, model, rate: int) -> None:
        try:
            rec = vosk.KaldiRecognizer(model, rate)
        except Exception as e:  # noqa: BLE001
            self._fail(f"Не удалось создать распознаватель Vosk: {e}")
            return
        while not self._stop_ev.is_set():
            chunk = self._read_chunk(0.2)
            if chunk is None:
                self._check_awake_timeout()
                continue
            if self._stop_ev.is_set():
                break
            try:
                if rec.AcceptWaveform(chunk):
                    res = json.loads(rec.Result() or "{}")
                    text = str(res.get("text") or "").strip()
                    with self._lock:
                        self._partial = ""
                    if text:
                        self._on_final(text)
                    else:
                        self._emit()
                else:
                    part = str(json.loads(rec.PartialResult() or "{}").get("partial") or "").strip()
                    self._on_partial(part)
            except Exception:  # noqa: BLE001
                continue
            self._check_awake_timeout()

    def _run(self, stop_ev: threading.Event | None = None, gen: int | None = None) -> None:
        if stop_ev is not None:
            self._tls.stop_ev = stop_ev
        if gen is not None:
            self._tls.gen = gen
        stream = None
        try:
            try:
                import sounddevice as sd
            except Exception:
                self._fail("Не установлена библиотека sounddevice — выполните: python -m pip install sounddevice")
                return
            engine, model_name = self._engine_and_model()
            ok, hint = engine_deps(engine)
            if not ok:
                self._fail(hint or "Не установлены библиотеки для выбранного движка распознавания речи")
                return

            vosk = None
            vosk_model = None
            fw_model = None
            tz_model = None
            wcpp_exe_path: Path | None = None
            wcpp_model_file: Path | None = None

            if engine == ENGINE_VOSK:
                import vosk as _vosk
                vosk = _vosk
                try:
                    vosk.SetLogLevel(-1)
                except Exception:
                    pass
                mpath = self._ensure_vosk_model(vosk, model_name)
                if mpath is None:
                    return
                if self._stop_ev.is_set():
                    return
                self._set_state("loading")
                try:
                    vosk_model = vosk.Model(str(mpath))
                except Exception as e:  # noqa: BLE001
                    self._fail(f"Не удалось загрузить модель Vosk: {e}")
                    return
            elif engine == ENGINE_FW:
                mdir = self._ensure_fw_model(model_name)
                if mdir is None:
                    return
                if self._stop_ev.is_set():
                    return
                self._set_state("loading")
                try:
                    fw_model = self._load_fw_model(mdir)
                except Exception as e:  # noqa: BLE001
                    self._fail(f"Не удалось загрузить модель faster-whisper {model_name}: {e}")
                    return
            elif engine == ENGINE_TINYASR:
                tpath = self._ensure_tinyasr_model(model_name)
                if tpath is None:
                    return
                if self._stop_ev.is_set():
                    return
                self._set_state("loading")
                try:
                    tz_model = self._load_tinyasr_model(tpath)
                except Exception as e:  # noqa: BLE001
                    self._fail(f"Не удалось загрузить модель tinyasr {model_name}: {e}")
                    return
            else:
                wcpp_exe_path = self._ensure_wcpp_bin()
                if wcpp_exe_path is None:
                    return
                if self._stop_ev.is_set():
                    return
                wcpp_model_file = self._ensure_wcpp_model(model_name)
                if wcpp_model_file is None:
                    return
            if self._stop_ev.is_set():
                return

            dev = self._resolve_device(sd, str(self.cfg.get("voice_device") or ""))
            try:
                q: queue.Queue = queue.Queue(maxsize=200)
                self._q = q
                self._tls.q = q
                stream, rate = self._open_stream(sd, dev, q)
            except Exception as e:  # noqa: BLE001
                self._fail(
                    f"Не удалось открыть микрофон ({e}). Проверьте, что микрофон подключён и не занят другим приложением, "
                    "или выберите другое устройство в настройках."
                )
                return
            if not self._is_current():
                return
            with self._lock:
                if self._is_current():
                    self._stream = stream
            try:
                info = sd.query_devices(dev, "input") if dev is not None else sd.query_devices(kind="input")
                self._device_name = str(info.get("name") or "")
            except Exception:
                self._device_name = ""

            self._log(
                f"Голос: слушаю микрофон «{self._device_name or 'по умолчанию'}» "
                f"({rate} Гц, {engine} {model_name}). Скажите ключевое слово."
            )
            self._set_state("listening")

            if engine == ENGINE_VOSK:
                self._loop_vosk(vosk, vosk_model, rate)
            elif engine == ENGINE_FW:
                self._loop_whisper(rate, lambda audio: self._fw_transcribe(fw_model, audio))
            elif engine == ENGINE_TINYASR:
                self._loop_tinyasr(rate, tz_model)
            else:
                assert wcpp_exe_path is not None and wcpp_model_file is not None
                self._loop_whisper(rate, lambda audio: self._wcpp_transcribe(wcpp_exe_path, wcpp_model_file, audio))
        except Exception as e:  # noqa: BLE001
            self._fail(f"Внутренняя ошибка голосового модуля: {e}")
        finally:
            if stream is not None:
                try:
                    stream.abort()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            with self._lock:
                if self._stream is stream:
                    self._stream = None
                if self._thread is threading.current_thread():
                    self._thread = None

    def _on_partial(self, part: str) -> None:
        now = time.time()
        changed = part != self._partial
        if not changed and now - self._last_partial_emit < 0.5:
            return
        if changed:
            with self._lock:
                self._partial = part
        if changed and now - self._last_partial_emit >= 0.1:
            self._last_partial_emit = now
            self._emit()

    def _wake_phrases(self) -> list[tuple[str, ...]]:
        phrases = parse_wake_words(str(self.cfg.get("voice_wake_words") or ""))
        if not phrases:
            phrases = [("скай",)]
        return phrases

    def _arm_awake(self, now: float) -> None:
        if not self._is_current():
            return
        timeout = max(3, int(self.cfg.get("voice_timeout") or 8))
        with self._lock:
            self._awake_until = now + timeout
            self._state = "awake"
            self._error = ""
        _beep([(880, 90), (1320, 90)])
        self._log(f"Голос: ключевое слово услышано — слушаю команду ({timeout} с)")
        self._emit()

    def _check_awake_timeout(self) -> None:
        with self._lock:
            expired = self._state == "awake" and self._awake_until and time.time() > self._awake_until
        if expired:
            self._set_state("listening")
            self._log("Голос: команда не поступила — снова жду ключевое слово")

    def _handle_pending(self, t: str, active: bool, found: bool, rest: str) -> bool:
        """Голосовой ответ/подтверждение, когда агент задал вопрос (ask/confirm).

        Работает без ключевого слова: агент ждёт ответа, поэтому «да»/«нет»
        для confirm и номер/текст варианта для ask срабатывают сразу.
        Возвращает True, если фраза обработана как ответ.
        """
        if not active:
            return False
        getter = getattr(self.agent, "pending", None)
        if not callable(getter):
            return False
        try:
            pending = getter()
        except Exception:  # noqa: BLE001
            return False
        if not pending:
            return False
        kind = pending.get("kind")
        answer = rest if (found and rest) else t
        low = answer.lower()
        first = low.split()[0] if low.split() else ""
        if kind == "confirm":
            if low in YES_WORDS or first in YES_WORDS:
                self._log(f"Голос: «{answer}» → подтверждаю")
                _beep([(880, 80), (1320, 120)])
                try:
                    self.agent.confirm(True)
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось подтвердить: {e}", "error")
                return True
            if low in NO_WORDS or first in NO_WORDS:
                self._log(f"Голос: «{answer}» → отклоняю")
                _beep([(520, 140)])
                try:
                    self.agent.confirm(False)
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось отклонить: {e}", "error")
                return True
            if first in STOP_WORDS or low in STOP_WORDS:
                self._log(f"Голос: «{answer}» → останавливаю агента")
                _beep([(520, 160)])
                try:
                    self.agent.stop()
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось остановить агента: {e}", "error")
                return True
            self._log(f"Голос: не понял ответ на подтверждение: «{answer}» — скажите «да» или «нет»", "warn")
            return True
        if kind == "ask":
            opts = [str(o) for o in (pending.get("options") or []) if str(o).strip()]
            if opts:
                idx = _match_option(answer, opts)
                if idx >= 0:
                    chosen = opts[idx]
                    self._log(f"Голос: «{answer}» → вариант {idx + 1}: «{chosen}»")
                    _beep([(880, 80), (1320, 100)])
                    try:
                        self.agent.answer(chosen)
                    except Exception as e:  # noqa: BLE001
                        self._log(f"Голос: не удалось передать ответ: {e}", "error")
                    return True
                if first in STOP_WORDS or low in STOP_WORDS:
                    self._log(f"Голос: «{answer}» → останавливаю агента")
                    _beep([(520, 160)])
                    try:
                        self.agent.stop()
                    except Exception as e:  # noqa: BLE001
                        self._log(f"Голос: не удалось остановить агента: {e}", "error")
                    return True
                self._log(f"Голос: вариант не распознан: «{answer}» — назовите номер или текст варианта", "warn")
                return True
            # ask без вариантов: любая фраза — свободный ответ
            if found and not rest:
                return False
            text = parse_command(answer) or answer
            self._log(f"Голос: ответ: «{text}»")
            _beep([(880, 80), (1320, 100)])
            try:
                self.agent.answer(text)
            except Exception as e:  # noqa: BLE001
                self._log(f"Голос: не удалось передать ответ: {e}", "error")
            return True
        return False

    def _on_final(self, text: str) -> None:
        t = norm_text(text)
        if not t:
            self._emit()
            return
        now = time.time()
        phrases = self._wake_phrases()
        active = bool(self.agent.is_active())
        with self._lock:
            self._last_text = t
            self._partial = ""
            awaiting = self._state == "awake" and now <= self._awake_until
        found, rest = split_wake(t, phrases)

        if self._handle_pending(t, active, found, rest):
            self._set_state("listening")
            return

        if awaiting:
            if found:
                if not rest:
                    with self._lock:
                        self._wake_hits += 1
                    self._arm_awake(now)       # снова только ключевое слово — ждём дальше
                    return
                cmd = rest
            else:
                if t in CANCEL_WORDS:
                    self._set_state("listening")
                    self._log("Голос: отмена")
                    return
                cmd = t
            with self._lock:
                self._awake_until = 0.0
            self._execute(cmd, active)
            return

        if not found:
            self._emit()
            return

        with self._lock:
            self._wake_hits += 1
        if not rest:
            self._arm_awake(now)
            return
        self._execute(rest, active)

    def _execute(self, raw_cmd: str, active: bool) -> None:
        cmd = parse_command(raw_cmd)
        if not cmd:
            self._set_state("listening")
            return
        first = cmd.split()[0].lower()
        if active:
            if first in STOP_WORDS:
                self._log(f"Голос: «{cmd}» → останавливаю агента")
                _beep([(520, 160)])
                try:
                    self.agent.stop()
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось остановить агента: {e}", "error")
                self._set_state("listening")
                return
            if first in PAUSE_WORDS:
                self._log(f"Голос: «{cmd}» → пауза")
                _beep([(660, 120)])
                try:
                    self.agent.pause()
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось поставить на паузу: {e}", "error")
                self._set_state("listening")
                return
            if first in RESUME_WORDS:
                self._log(f"Голос: «{cmd}» → продолжаю")
                _beep([(880, 120)])
                try:
                    self.agent.resume()
                except Exception as e:  # noqa: BLE001
                    self._log(f"Голос: не удалось продолжить: {e}", "error")
                self._set_state("listening")
                return
            self._log(f"Голос: агент занят — команда проигнорирована: «{cmd}»")
            self._set_state("listening")
            return

        # агент свободен
        if first in STOP_WORDS:
            self._log("Голос: отменено")
            self._set_state("listening")
            return
        with self._lock:
            self._last_command = cmd
            self._commands += 1
        if not bool(self.cfg.get("voice_auto_start", True)):
            self._log(f"Голос: услышана команда: «{cmd}» (автозапуск выключен — вставлено в поле задачи)")
            self._set_state("listening")
            return
        # пресет (макрос) по фразе: «Скай, включи планерку» — без нейросети и без API-ключа
        try:
            preset = match_command(cmd, load_presets())
        except Exception as e:  # noqa: BLE001
            preset = None
            self._log(f"Голос: не удалось проверить пресеты: {e}", "warn")
        if preset is not None:
            _beep([(880, 80), (1320, 80), (1760, 110)])
            try:
                self.agent.start_preset(preset, dry_run=False)
            except Exception as e:  # noqa: BLE001
                self._log(f"Голос: не удалось запустить пресет «{preset.get('name')}»: {e}", "error")
                self._set_state("listening")
                return
            self._log(f"Голос: «{cmd}» → пресет «{preset.get('name')}»")
            self._set_state("listening")
            return
        if not self.cfg.get("api_key"):
            self._log("Голос: команда услышана, но API-ключ не задан — вставьте ключ в настройках", "warn")
            self._set_state("listening")
            return
        try:
            self.agent.start(cmd, dry_run=False)
        except Exception as e:  # noqa: BLE001
            self._log(f"Голос: не удалось запустить задачу: {e}", "error")
            self._set_state("listening")
            return
        _beep([(1320, 80), (1760, 110)])
        self._log(f"Голос: запускаю задачу: «{cmd}»")
        self._set_state("listening")
