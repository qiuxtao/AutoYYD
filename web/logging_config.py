import logging
import sys
from pathlib import Path

from loguru import logger


BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
SYSTEM_LOG_PATH = LOG_DIR / "system.log"

_CONFIGURED = False


def log_filter(record):
    msg = record["message"]
    name = record["name"] or ""
    if "apscheduler" in name:
        return False
    if "httpx" in name or "httpcore" in name:
        return False
    if "multipart" in name or "urllib3" in name or "PIL" in name:
        return False
    if "/logs/stream" in msg:
        return False
    if "/local_logs" in msg:
        return False
    if "/api/system_status" in msg:
        return False
    if "GET /static" in msg:
        return False
    if "POST /api/logs/clear" in msg:
        return False
    return True


class InterceptHandler(logging.Handler):
    def emit(self, record):
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def configure_logging():
    global _CONFIGURED
    if _CONFIGURED:
        return

    LOG_DIR.mkdir(exist_ok=True)

    logger.remove()
    logger.add(
        sys.stdout,
        colorize=True,
        format="<green>[{time:HH:mm:ss}]</green> <level>[{thread.name}/{level}]: {message}</level>",
        filter=log_filter,
    )
    logger.add(
        SYSTEM_LOG_PATH,
        rotation="00:00",
        retention="30 days",
        format="[{time:YYYY-MM-DD HH:mm:ss}] [{thread.name}/{level}]: {message}",
        filter=log_filter,
    )

    logging.basicConfig(handlers=[InterceptHandler()], level=logging.INFO, force=True)
    for name in ("multipart", "multipart.multipart", "python_multipart", "python_multipart.multipart", "urllib3", "PIL"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi"):
        target_logger = logging.getLogger(name)
        target_logger.handlers = [InterceptHandler()]
        target_logger.propagate = False

    _CONFIGURED = True
