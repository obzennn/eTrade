import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
from typing import Optional, Union

from src.backend.config.settings import APP_NAME

LOG_FILE_PATH = Path(__file__).resolve().parents[3] / "data" / "bot.log"

SECRET_PATTERNS = [
    (re.compile(r"(?i)(api[_-]?key|secret|token|password|signature|private[_-]?key)[\"']?\s*[:=]\s*[\"']?([^\"'\s,&]+)[\"']?"), r"\1: [REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)([a-zA-Z0-9_\-\.]{15,})"), r"\1: [REDACTED]"),
    (re.compile(r"(?i)(https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/)([^\s\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"0x[a-fA-F0-9]{64}"), "[REDACTED_EVM_KEY]"),
]


class SanitizedFormatter(logging.Formatter):
    """Masks API keys, HMAC signatures, bearer tokens, and webhook URLs from log output."""
    def format(self, record: logging.LogRecord) -> str:
        original = super().format(record)
        sanitized = original
        for pattern, repl in SECRET_PATTERNS:
            sanitized = pattern.sub(repl, sanitized)
        return sanitized


def setup_logger(
    name: str = APP_NAME,
    level: int = logging.INFO,
    log_file: Optional[Union[str, Path]] = None
) -> logging.Logger:
    """
    Idempotent root + named logger setup with RotatingFileHandler (TR-032.5).
    - Attaches SanitizedFormatter to all handlers.
    - Idempotently attaches RotatingFileHandler to the root logger (or target logger if log_file specified).
    - Automatically skips data/bot.log attachment under pytest execution to prevent file locking.
    - Idempotently attaches StreamHandler(sys.stdout) to named logger with propagate=True.
    """
    formatter = SanitizedFormatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    root_logger = logging.getLogger()
    if root_logger.level == logging.NOTSET or root_logger.level > level:
        root_logger.setLevel(level)

    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = True

    is_testing = "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ or os.getenv("TESTING", "false").lower() in ("true", "1")
    should_attach_file = (log_file is not None) or (not is_testing)

    if should_attach_file:
        target_path = Path(log_file) if log_file is not None else LOG_FILE_PATH
        target_path.parent.mkdir(parents=True, exist_ok=True)
        resolved_target = str(target_path.resolve())

        target_logger = logger if log_file is not None else root_logger
        existing_handlers = getattr(target_logger, "handlers", [])
        has_file_handler = any(
            isinstance(h, RotatingFileHandler) and str(Path(getattr(h, "baseFilename", "")).resolve()) == resolved_target
            for h in existing_handlers
        )

        if not has_file_handler:
            try:
                rf_handler = RotatingFileHandler(
                    str(target_path),
                    maxBytes=5_242_880,
                    backupCount=3,
                    encoding="utf-8"
                )
                rf_handler.setLevel(level)
                rf_handler.setFormatter(formatter)
                target_logger.addHandler(rf_handler)
            except Exception as e:
                sys.stderr.write(f"Warning: Failed to attach RotatingFileHandler at {target_path}: {e}\n")

    has_stream_handler = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in logger.handlers
    )
    if not has_stream_handler:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger
