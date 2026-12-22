# -*- coding: utf-8 -*-
"""Проверка и установка обновлений Sky (без сторонних библиотек).

Откуда берётся информация об обновлении (настройка ``update_url``):
  * JSON-манифест: ``{"version": "1.2.0", "url": "https://.../sky-1.2.0.zip",
    "changelog": "— что нового ..."}`` (также понимаются поля ``latest``,
    ``download_url``/``zip``, ``notes``);
  * GitHub Releases API: ``https://api.github.com/repos/<user>/<repo>/releases/latest``
    (``tag_name``, ``body``, ``assets[].browser_download_url`` / ``zipball_url``).

Установка: архив .zip скачивается во временную папку, распаковывается и его
файлы копируются поверх папки Sky (настройки в %USERPROFILE%\\.sky не
затрагиваются). После установки сервер перезапускается.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import VERSION, i18n

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPDATE_URL = "https://api.github.com/repos/KailHet/sky-assistant/releases/latest"
MAX_DOWNLOAD = 200 * 1024 * 1024   # 200 МБ
TIMEOUT = 12.0
_VER_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?")


def app_root() -> Path:
    return ROOT


def parse_version(text) -> tuple[int, ...]:
    """'v1.2.3' / '1.2' -> (1, 2, 3); нечисловое — (0,)."""
    s = str(text or "").strip().lstrip("vV")
    m = _VER_RE.search(s)
    if not m:
        return (0,)
    parts = [int(x) if x else 0 for x in m.groups()]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def _is_newer(latest, current) -> bool:
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def _fetch(url: str, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": f"Sky/{VERSION}",
        "Accept": "application/json, application/octet-stream, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise ValueError("Файл слишком большой")
        return data


def _pick_zip_asset(release: dict, page_url: str = "") -> str:
    assets = release.get("assets") if isinstance(release.get("assets"), list) else []
    zips = []
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "").lower()
        url = str(a.get("browser_download_url") or "")
        if url and name.endswith(".zip"):
            zips.append((0 if "sky" in name else 1, url))
    if zips:
        zips.sort(key=lambda x: x[0])
        return zips[0][1]
    return str(release.get("zipball_url") or page_url or "")


def _parse_manifest(data: dict, source_url: str = "") -> dict:
    """Привести JSON манифеста или GitHub-релиза к единому виду."""
    if not isinstance(data, dict):
        raise ValueError("Манифест обновления должен быть JSON-объектом")
    is_github = "tag_name" in data or "assets" in data
    if is_github:
        latest = str(data.get("tag_name") or data.get("name") or "").lstrip("vV")
        changelog = str(data.get("body") or "")
        url = _pick_zip_asset(data, str(data.get("html_url") or ""))
        page = str(data.get("html_url") or source_url)
        notes = str(data.get("name") or "")
    else:
        latest = str(data.get("version") or data.get("latest") or data.get("tag") or "").lstrip("vV")
        changelog = str(data.get("changelog") or data.get("changes") or data.get("notes") or data.get("body") or "")
        url = str(data.get("url") or data.get("download_url") or data.get("zip") or data.get("asset") or "")
        page = str(data.get("page") or data.get("html_url") or source_url)
        notes = str(data.get("name") or data.get("title") or "")
    return {"latest": latest.strip(), "changelog": changelog.strip(), "url": url.strip(),
            "page": page.strip(), "notes": notes.strip()}


def check_for_update(cfg, url: str | None = None, timeout: float = TIMEOUT) -> dict:
    """Проверить наличие обновления. Никогда не бросает исключений."""
    cur = VERSION
    src = str(url or cfg.get("update_url") or DEFAULT_UPDATE_URL or "").strip()
    base = {"ok": False, "current": cur, "latest": "", "has_update": False, "changelog": "",
            "url": "", "page": "", "source": src, "error": ""}
    if not src:
        base["error"] = i18n.tr(cfg, "server.update_no_url")
        return base
    if not (src.startswith("http://") or src.startswith("https://") or src.startswith("file://")):
        base["error"] = i18n.tr(cfg, "server.update_bad_url")
        return base
    try:
        raw = _fetch(src, timeout=timeout)
        data = json.loads(raw.decode("utf-8-sig", errors="replace"))
        info = _parse_manifest(data, src)
    except urllib.error.HTTPError as e:
        base["error"] = i18n.tr(cfg, "server.update_http", code=e.code)
        return base
    except Exception as e:  # noqa: BLE001
        base["error"] = i18n.tr(cfg, "server.update_failed", error=str(e)[:200])
        return base
    base.update(info)
    base["ok"] = True
    base["has_update"] = bool(info["latest"]) and _is_newer(info["latest"], cur)
    return base


def _find_root(extracted: Path) -> Path:
    """Найти корень проекта внутри распакованного архива (папка с sky.py / sky/)."""
    candidates = [extracted] + [p for p in extracted.iterdir() if p.is_dir()]
    for c in candidates:
        if (c / "sky.py").is_file() or (c / "sky" / "server.py").is_file():
            return c
    return extracted


def _copy_tree(src: Path, dst: Path, skip: set[str]) -> int:
    count = 0
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(part in skip or part.startswith(".") for part in rel.parts):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # не перезаписываем пользовательские данные, если они вдруг лежат в архиве
        if target.exists() and target.suffix.lower() in (".json", ".log", ".ico") and rel.parts[0] not in ("sky", "localization", "tests"):
            continue
        shutil.copy2(item, target)
        count += 1
    return count


def apply_update(cfg, url: str | None = None, root: Path | None = None,
                 timeout: float = 60.0, max_size: int = MAX_DOWNLOAD) -> dict:
    """Скачать архив обновления и установить его поверх папки Sky."""
    src = str(url or "").strip()
    if not src:
        info = check_for_update(cfg)
        if not info.get("ok"):
            return {"ok": False, "error": info.get("error") or "update check failed"}
        if not info.get("has_update"):
            return {"ok": False, "error": i18n.tr(cfg, "server.update_none"), "latest": info.get("latest")}
        src = str(info.get("url") or "").strip()
    if not src:
        return {"ok": False, "error": i18n.tr(cfg, "server.update_no_file")}
    target_root = Path(root) if root else app_root()
    tmp = Path(tempfile.mkdtemp(prefix="sky-update-"))
    try:
        try:
            data = _fetch(src, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": i18n.tr(cfg, "server.update_download_failed", error=str(e)[:200])}
        if len(data) > max_size:
            return {"ok": False, "error": i18n.tr(cfg, "server.update_too_big")}
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": i18n.tr(cfg, "server.update_bad_zip")}
        with zf:
            # защита от path traversal
            for name in zf.namelist():
                p = Path(name)
                if p.is_absolute() or ".." in p.parts:
                    return {"ok": False, "error": i18n.tr(cfg, "server.update_bad_zip")}
            zf.extractall(tmp / "x")
        src_root = _find_root(tmp / "x")
        if not ((src_root / "sky.py").is_file() or (src_root / "sky" / "server.py").is_file()):
            return {"ok": False, "error": i18n.tr(cfg, "server.update_bad_zip")}
        skip = {"__pycache__", ".git", ".venv", "venv", "data", ".idea", ".vscode"}
        files = _copy_tree(src_root, target_root, skip)
        return {"ok": True, "updated": True, "files": files, "restart": True,
                "source": src, "root": str(target_root)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": i18n.tr(cfg, "server.update_install_failed", error=str(e)[:200])}
    finally:
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
