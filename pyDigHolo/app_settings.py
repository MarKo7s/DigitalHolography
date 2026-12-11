"""Load DigHolo appSettings.json from the repo-root ``config/`` folder."""

from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

# DigitalHolography/config/appSettings.json (sibling of pyDigHolo/)
_SETTINGS_FILE = Path(__file__).resolve().parent.parent / "config" / "appSettings.json"
_PYDIGHOLO_ROOT = Path(__file__).resolve().parent
_DLL_FOLDER_RE = re.compile(r"^digHolo_v(\d+)\.(\d+)\.(\d+)$")
_log = logging.getLogger("digHolo.app_settings")


@lru_cache(maxsize=1)
def load_app_settings() -> dict[str, Any]:
    """Return appSettings.json as a dict (cached)."""
    with _SETTINGS_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def reload_app_settings() -> dict[str, Any]:
    """Drop cache and re-read appSettings.json (useful after edits)."""
    load_app_settings.cache_clear()
    return load_app_settings()


def program_data_root() -> Path:
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))


def lab_root() -> Path:
    return program_data_root() / "LAB"


def module_root() -> Path:
    """``%PROGRAMDATA%/LAB/algorithms/DigitalHolography``."""
    base = load_app_settings().get("base_path", "algorithms/DigitalHolography")
    return lab_root() / Path(base)


def _subdir_path(section: str, default_subdir: str) -> Path:
    cfg = load_app_settings().get(section, {})
    subdir = cfg.get("subdir", default_subdir)
    return module_root() / Path(subdir)


def viewport_logger_dir() -> Path:
    return _subdir_path("viewportLogger", "logger")


def viewport_logger_filename() -> str:
    return load_app_settings().get("viewportLogger", {}).get(
        "filename", "DigHoloViewport.log"
    )


def viewport_logger_reset() -> bool:
    return bool(
        load_app_settings().get("viewportLogger", {}).get("reset_logger", False)
    )


def console_dir() -> Path:
    return _subdir_path("console", "console")


def console_filename() -> str:
    return load_app_settings().get("console", {}).get("filename", "digHoloConsole.txt")


def console_path() -> Path:
    return console_dir() / console_filename()


def fftw_dir() -> Path:
    return _subdir_path("fftw", "fftw")


def fftw_wisdom_path() -> Path:
    """Wisdom file inside the configured ``fftw`` folder; basename is arbitrary."""
    name = load_app_settings().get("fftw", {}).get("filename", "FFTW_WISDOM.txt")
    return fftw_dir() / name


def properties_dir() -> Path:
    return _subdir_path("properties", "properties")


def _dll_file(folder_name: str) -> Path:
    return _PYDIGHOLO_ROOT / folder_name / "bin" / "Win64" / "digHolo.dll"


def _parse_dll_version(folder_name: str) -> tuple[int, int, int] | None:
    match = _DLL_FOLDER_RE.match(folder_name)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def list_digHolo_dll_versions() -> list[str]:
    """Folder names under pyDigHolo that contain ``bin/Win64/digHolo.dll``."""
    if not _PYDIGHOLO_ROOT.is_dir():
        return []
    found: list[tuple[tuple[int, int, int], str]] = []
    for child in _PYDIGHOLO_ROOT.iterdir():
        if not child.is_dir():
            continue
        ver = _parse_dll_version(child.name)
        if ver is None:
            continue
        if _dll_file(child.name).is_file():
            found.append((ver, child.name))
    found.sort(key=lambda item: item[0])
    return [name for _, name in found]


def resolve_digHolo_dll_path() -> Path:
    """Resolve ``digHolo.dll`` from appSettings ``digHolo_dll`` folder name.

    Expected layout: ``pyDigHolo/<digHolo_dll>/bin/Win64/digHolo.dll``
    e.g. ``digHolo_dll: "digHolo_v2.0.0"``.

    If that path is missing (typo / not installed), fall back to the latest
    ``digHolo_v*`` folder that contains a DLL.
    """
    requested = str(load_app_settings().get("digHolo_dll", "digHolo_v1.0.0")).strip()
    candidate = _dll_file(requested)
    if candidate.is_file():
        return candidate

    versions = list_digHolo_dll_versions()
    if versions:
        latest = versions[-1]
        fallback = _dll_file(latest)
        _log.warning(
            "digHolo DLL not found for digHolo_dll=%r (%s); falling back to %s",
            requested,
            candidate,
            fallback,
        )
        return fallback

    raise FileNotFoundError(
        f"digHolo DLL not found for digHolo_dll={requested!r} at {candidate}, "
        f"and no digHolo_v*/bin/Win64/digHolo.dll under {_PYDIGHOLO_ROOT}"
    )
