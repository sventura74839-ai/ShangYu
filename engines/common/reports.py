import errno
import os
from pathlib import Path
import shutil
import tempfile
import time
from datetime import datetime, timezone
from typing import Callable, TypeVar
from uuid import uuid4

from loguru import logger

from engines.contracts.settings import get_settings
from engines.contracts.agent_rules import ROLE_KEY

_ResultT = TypeVar("_ResultT")
_MAX_IO_ATTEMPTS = 3  # 首次尝试 + 最多两次重试。
_RETRY_DELAY_SECONDS = 0.1


def get_output_dir(task_id: str, role: ROLE_KEY) -> str:
    return str(Path(get_settings().RUNTIME_DIR) / f"{task_id}/{role}")



def save_report(
    output_dir: str | Path,
    filename: str,
    content: str,
) -> Path:
    """先完整写入临时文件，备份已有文件后替换；返回值和原有调用方式不变。

    覆盖前的副本放在同目录 backups/ 中，使用时间戳和随机后缀避免重名。
    只重试短暂的 IO 中断、繁忙和 Windows 文件占用；其他错误直接抛出。
    """
    path = Path(output_dir) / filename
    temporary_path = _retry_io(lambda: _write_temporary_report(path, content), path)
    try:
        if path.exists():
            backup_path = _retry_io(lambda: _backup_report(path), path)
            logger.info(f"原报告已备份：{backup_path}")
        # 临时文件与正式文件位于同一目录，写入失败不会截断旧报告。
        _retry_io(lambda: os.replace(temporary_path, path), path)
    finally:
        _remove_temporary_file(temporary_path)
    return path


def _retry_io(operation: Callable[[], _ResultT], path: Path) -> _ResultT:
    """对确实可能自行恢复的 IO 错误做有限重试，并保留原异常类型。"""
    for attempt in range(_MAX_IO_ATTEMPTS):
        try:
            return operation()
        except OSError as exc:
            transient = (
                exc.errno in {errno.EAGAIN, errno.EBUSY, errno.EINTR}
                or getattr(exc, "winerror", None) in {32, 33}
            )
            if not transient or attempt == _MAX_IO_ATTEMPTS - 1:
                exc.add_note(f"报告文件操作失败：{path}")
                raise
            delay = _RETRY_DELAY_SECONDS * (2 ** attempt)
            logger.warning(
                f"报告文件暂时不可用：{path}，{delay:.1f} 秒后重试"
                f"（第 {attempt + 2}/{_MAX_IO_ATTEMPTS} 次尝试）：{exc}"
            )
            time.sleep(delay)
    raise AssertionError("IO 重试次数必须大于零")


def _write_temporary_report(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        # Windows 下先关闭临时文件，再进行替换，避免自身占用文件。
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return temporary_path
    except BaseException:
        if temporary_path is not None:
            _remove_temporary_file(temporary_path)
        raise


def _backup_report(path: Path) -> Path:
    backup_dir = path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = backup_dir / f"{path.name}.{stamp}.{uuid4().hex[:8]}.bak"
    with tempfile.NamedTemporaryFile(
        dir=backup_dir, prefix=f".{path.name}.", suffix=".tmp", delete=False,
    ) as stream:
        temporary_path = Path(stream.name)
    try:
        shutil.copy2(path, temporary_path)
        os.replace(temporary_path, backup_path)
    finally:
        _remove_temporary_file(temporary_path)
    return backup_path


def _remove_temporary_file(path: Path) -> None:
    """清理失败仅记录警告，不能掩盖最初的写入异常。"""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning(f"临时文件清理失败：{path}：{exc}")
