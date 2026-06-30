import logging
import sys
import io
from pathlib import Path


_LOG_DIR = Path(__file__).parent.parent / ".log"
_LOG_DIR.mkdir(exist_ok=True)


def _reset_logger(log, name="run"):
    for handler in log.handlers:
        handler.close()
        log.removeHandler(handler)
        del handler
    log.handlers.clear()
    log.propagate = False
    stdout = sys.stdout
    if hasattr(stdout, "buffer"):
        stdout = io.TextIOWrapper(stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    console_handle = logging.StreamHandler(stdout)
    console_handle.setFormatter(
        logging.Formatter(
            "[%(levelname)s][%(asctime)s][%(filename)s:%(lineno)d] - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    log_path = _LOG_DIR / f"{name}.log"
    file_handle = logging.FileHandler(str(log_path), encoding="utf-8")
    file_handle.setFormatter(
        logging.Formatter(
            "[%(levelname)s][%(asctime)s][%(filename)s:%(lineno)d] - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    log.addHandler(file_handle)
    log.addHandler(console_handle)


def _get_logger(name="run"):
    log = logging.getLogger(f"log.{name}")
    _reset_logger(log, name)
    log.setLevel(logging.INFO)
    return log


# default
logger = _get_logger("run")
