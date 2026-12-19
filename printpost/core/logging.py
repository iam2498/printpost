"""Structured rotating logging with automatic secret redaction."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from printpost import APP_NAME

DATA_DIR = Path(os.environ.get("APPDATA") or (Path.home() / ".printpost")) / APP_NAME
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = DATA_DIR / "printpost.log"


class SecretRedactingFilter(logging.Filter):
    """Scrubs configured secrets (passwords, PINs) from all log records."""

    def __init__(self):
        super().__init__()
        self._secrets: list[str] = []

    def set_secrets(self, secrets: list[str]) -> None:
        self._secrets = [s for s in secrets if s and len(s) >= 3]

    def _scrub(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, "***")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._scrub(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(self._scrub(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: (self._scrub(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
        return True


_REDACTOR = SecretRedactingFilter()


def update_log_secrets(*secrets: str) -> None:
    _REDACTOR.set_secrets(list(secrets))


def setup_logging(log_path: Path = LOG_FILE) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("printpost")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    formatter = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    file_handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_REDACTOR)
    logger.addHandler(file_handler)

    if sys.stdout:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(_REDACTOR)
        logger.addHandler(stream_handler)

    logger.propagate = False
    return logger
