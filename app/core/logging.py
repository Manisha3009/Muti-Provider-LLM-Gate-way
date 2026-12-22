"""Logging setup. Every line is redacted, so API keys cannot reach the logs."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.core.config import Settings
from app.core.security import redact

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


class RedactingFormatter(logging.Formatter):
    """Redacts the finished line, which also covers arguments and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(settings: Settings) -> None:
    """Send application logs to the console and to a rotating file."""
    logger = logging.getLogger("app")
    logger.setLevel(settings.log_level)
    logger.propagate = False
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    log_dir = settings.log_file_dir
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                log_dir / "gateway.log",
                maxBytes=2_000_000,
                backupCount=3,
                encoding="utf-8",
            )
        )
    for handler in handlers:
        handler.setFormatter(RedactingFormatter(_FORMAT))
        logger.addHandler(handler)
