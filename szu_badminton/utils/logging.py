from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime
from pathlib import Path
from typing import Callable


class MillisecondFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):  # noqa: N802
        dt = datetime.fromtimestamp(record.created)
        return dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def build_logger(log_dir: Path, callback: Callable[[str], None] | None = None) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("szu_badminton")
    logger.setLevel(logging.INFO)
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    formatter = MillisecondFormatter("%(asctime)s | %(levelname)s | %(message)s")

    # 每日文件最多约3MiB，长时间捡漏不会让单个日志文件无限增长。
    file_handler = RotatingFileHandler(
        log_dir / f"booking-{datetime.now():%Y%m%d}.log", encoding="utf-8", delay=True,
        maxBytes=1024*1024, backupCount=2,
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if callback:
        class CallbackHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                try:
                    callback(formatter.format(record))
                except Exception:
                    # 浏览器标签页关闭后 UI 元素会失效；日志回调绝不能中断预约主流程。
                    pass

        logger.addHandler(CallbackHandler())
    return logger
