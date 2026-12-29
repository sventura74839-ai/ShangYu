"""统一任务日志：上下文标签、Loguru 文件分流、完整堆栈及文件生命周期。

文件仅由 Web 主进程写入；子进程通过 Pipe 发送未经截断的日志事件。
任务正常结束、失败或被停止时，TaskManager 负责关闭文件 handler。
"""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import re
import sys
import time
import traceback as traceback_module
import uuid

from loguru import logger

from app import config


_context = ContextVar("crawler_log_context", default={})
_TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_GENERATED_TASK_ID = re.compile(r"[0-9a-f]{8}\Z")


def _keyword_variable():
    # 不为日志额外导入 MediaCrawler；它在开始采集时才加载 var 模块。
    return getattr(sys.modules.get("var"), "source_keyword_var", None)


@contextmanager
def crawl_log_context(**values):
    """临时绑定任务/平台身份；退出时恢复，避免下一个平台继承旧关键词。"""
    context = {**_context.get(), **values}
    token = _context.set(context)
    keyword_var = _keyword_variable() if "platform" in values else None
    keyword_token = keyword_var.set("") if keyword_var is not None else None
    try:
        with logger.contextualize(**context):
            yield
    finally:
        if keyword_token is not None:
            keyword_var.reset(keyword_token)
        _context.reset(token)


def current_log_context():
    """兼容 MediaCrawler 的关键词 ContextVar，包括并发评论任务继承的关键词。"""
    context = {"task_id": "-", "platform": "-", "keyword": "-", **_context.get()}
    keyword_var = _keyword_variable()
    if context["platform"] != "-" and keyword_var is not None:
        context["keyword"] = keyword_var.get("") or "-"
    return context


def exception_summary(exc):
    """没有异常消息时仍保留类型，例如 AssertionError，而不是空字符串。"""
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def cleanup_expired_logs(root: Path, retention_days: int, active_paths=()):
    """只清理本组件生成的任务目录内过期日志，不跟随目录/文件链接。"""
    root = root.resolve()
    if not root.is_dir():
        return
    cutoff = time.time() - retention_days * 86400
    active_paths = set(active_paths)
    for directory in root.iterdir():
        if not _GENERATED_TASK_ID.fullmatch(directory.name) or not directory.is_dir():
            continue
        # 删除前校验绝对路径，确保目标始终留在指定日志根目录内。
        resolved = directory.resolve()
        if directory.is_symlink() or resolved.parent != root or resolved in active_paths:
            continue
        for path in directory.iterdir():
            own_log = any(path.name == f"{name}.log" or (
                path.name.startswith(f"{name}.") and path.name.endswith(".log")
            ) for name in ("run", "error"))
            if not own_log or path.is_symlink() or not path.is_file() or path.resolve().parent != resolved:
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                # 仍被其他进程使用的日志留待下一次清理。
                continue
        try:
            directory.rmdir()  # 只删除空目录；不会递归删除未知内容。
        except OSError:
            pass


class TaskDiskLogger:
    """每个任务两份文件；handler 仅接收本实例主动提交的记录。"""

    _active_paths = set()

    def __init__(self, task_id: str):
        if not _TASK_ID.fullmatch(task_id):
            raise ValueError("非法日志任务编号")
        root = Path(config.CRAWLER_LOG_DIR)
        if not root.is_absolute():
            root = config.PROJECT_ROOT / root
        root = root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        cleanup_expired_logs(root, config.CRAWLER_LOG_RETENTION_DAYS, self._active_paths)
        self.directory = (root / task_id).resolve()
        if self.directory.parent != root:
            raise ValueError("日志目录必须位于配置的日志根目录内")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.task_id = task_id
        self._token = uuid.uuid4().hex
        self._handlers = []
        self.closed = False
        self._active_paths.add(self.directory)
        try:
            for filename, level in (("run.log", "DEBUG"), ("error.log", "ERROR")):
                self._handlers.append(logger.add(
                    self.directory / filename, level=level, encoding="utf-8", buffering=1,
                    format=("{time:YYYY-MM-DD HH:mm:ss.SSS ZZ} | {level:<8} | "
                            "task_id={extra[task_id]} | platform={extra[platform]} | "
                            "keyword={extra[keyword]} | {extra[source]} | {message}"),
                    filter=lambda record: record["extra"].get("_crawler_log_token") == self._token,
                    rotation=config.CRAWLER_LOG_ROTATION, enqueue=False,
                    backtrace=True, diagnose=False, catch=True,
                ))
        except Exception:
            self.close()
            raise

    def write(self, level, message, *, platform="-", keyword="-", source="TaskManager", traceback=None):
        if self.closed:
            return
        level = {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(str(level).upper(), str(level).upper())
        if level not in {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"}:
            level = "INFO"
        text = str(message)
        if traceback:
            text += "\n" + traceback.rstrip()
        logger.bind(
            _crawler_log_token=self._token, task_id=self.task_id,
            platform=platform or "-", keyword=keyword or "-", source=source or "-",
        ).log(level, text)

    def exception(self, message):
        self.write("ERROR", message, traceback=traceback_module.format_exc())

    def close(self):
        if self.closed:
            return
        self.closed = True
        for handler_id in self._handlers:
            logger.remove(handler_id)
        self._handlers.clear()
        self._active_paths.discard(self.directory)
