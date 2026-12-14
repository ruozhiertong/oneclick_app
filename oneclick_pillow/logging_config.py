"""应用统一日志记录：所有模块共享一个 log 目录，按天轮转。"""

import logging
import logging.handlers
import sys
from pathlib import Path


def _log_dir():
    """日志目录与 gui.py 的 APP_DIR 对齐：打包版放 app 所在目录，开发版放项目根。"""
    try:
        from gui import APP_DIR
        return Path(APP_DIR) / "log"
    except ImportError:
        return Path(__file__).resolve().parents[1] / "log"


LOG_DIR = _log_dir()
LOG_FILE = LOG_DIR / "oneclick.log"

_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_configured = False


def setup_logging(console=False, level=logging.INFO):
    """配置根 logger：文件按天轮转（保留 7 天），可选控制台输出。

    * console=True 时同时输出到 stderr（CLI 调试用）；
    * 打包版由 gui.run() 调用，网页版由 serve() 调用；
    * 所有模块只需 logging.getLogger(__name__) 即可，无需各自配置 handler。
    """
    global _configured
    if _configured:
        return LOG_FILE

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)

    file_handler = logging.handlers.TimedRotatingFileHandler(
        LOG_FILE, when="midnight", backupCount=7, encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATEFMT))
    root.addHandler(file_handler)

    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATEFMT))
        root.addHandler(stream)

    _configured = True
    logging.getLogger(__name__).info("日志初始化完成 -> %s", LOG_FILE)
    return LOG_FILE


def get_logger(name=None):
    """快捷获取子 logger，等价于 logging.getLogger(name)。"""
    return logging.getLogger(name)
