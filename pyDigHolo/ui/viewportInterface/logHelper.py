"""Viewport widget file logger under ProgramData (paths from appSettings.json)."""

from __future__ import annotations

import logging
from pathlib import Path

from ...app_settings import (
    lab_root,
    program_data_root,
    viewport_logger_dir,
    viewport_logger_filename,
    viewport_logger_reset,
)

_LOGGER_NAME = "DigHoloViewport"
_cache: logging.Logger | None = None


def log_dir() -> Path:
    """``%PROGRAMDATA%/LAB/algorithms/DigitalHolography/logger``."""
    return viewport_logger_dir()


def log_path() -> Path:
    return log_dir() / viewport_logger_filename()


def reset_logger_enabled() -> bool:
    return viewport_logger_reset()


def get_logger(level: int = logging.INFO) -> logging.Logger:
    """Return DigHoloViewport file logger.

    If ``viewportLogger.reset_logger`` is true in appSettings.json, handlers are
    rebuilt and the log file is truncated on every call (fresh session log).
    """
    global _cache
    reset = reset_logger_enabled()
    if not reset and _cache is not None:
        return _cache

    directory = log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = log_path()

    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    mode = "w" if reset else "a"
    handler = logging.FileHandler(path, mode=mode, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    logger.addHandler(handler)

    _cache = None if reset else logger
    return logger


__all__ = [
    "get_logger",
    "lab_root",
    "log_dir",
    "log_path",
    "program_data_root",
    "reset_logger_enabled",
]
