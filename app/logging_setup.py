"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
from logging.handlers import RotatingFileHandler

from app.config import get_settings

TOKEN_RE = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|Bearer\s+[A-Za-z0-9._\-]+)")


def redact(text: str) -> str:
    return TOKEN_RE.sub("[REDACTED]", text)


class RedactingJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


class RedactingTextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging() -> None:
    settings = get_settings()
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    for h in list(root.handlers):
        if getattr(h, "_devsource", False):
            root.removeHandler(h)
    fh = RotatingFileHandler(settings.log_dir / "devsource.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(RedactingJsonFormatter())
    fh._devsource = True  # type: ignore[attr-defined]
    ch = logging.StreamHandler()
    ch.setFormatter(RedactingTextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    ch._devsource = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    root.addHandler(ch)
    # httpx logs full URLs at INFO; keep it quiet (URLs never contain the token, but stay tidy)
    logging.getLogger("httpx").setLevel(logging.WARNING)
