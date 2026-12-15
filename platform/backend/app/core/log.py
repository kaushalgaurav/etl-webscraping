"""The one place logging is set up. Every module gets its logger here:

    from app.core.log import get_logger
    log = get_logger(__name__)

Output goes to the terminal (stderr) with a time, level and module, next to uvicorn's own
lines. Level: `PLATFORM_LOG_LEVEL` (DEBUG, INFO, WARNING, ERROR; default INFO). Idempotent, so
a `--reload` or a second call never doubles the lines. Messages still reach the root logger,
so pytest's `caplog` sees them.
"""
from __future__ import annotations

import logging

from app.core.config import settings

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
DATE_FORMAT = "%H:%M:%S"


def _level() -> int:
    level = logging.getLevelName(str(settings.log_level).upper())
    return level if isinstance(level, int) else logging.INFO


def setup_logging() -> None:
    """Attach the terminal handler to the `app` logger (all our modules are below it)."""
    app_logger = logging.getLogger("app")
    app_logger.setLevel(_level())
    if not any(getattr(h, "_nimbli", False) for h in app_logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(FORMAT, DATE_FORMAT))
        handler._nimbli = True
        app_logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
