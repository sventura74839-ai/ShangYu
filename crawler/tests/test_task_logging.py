"""Disk logging regressions, including a real spawned worker with no network calls."""

import asyncio
from contextvars import ContextVar
import json
import logging
import multiprocessing
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest
from loguru import logger

from app import config
from app.task_logging import TaskDiskLogger, cleanup_expired_logs, crawl_log_context, current_log_context
from app.web.schemas import TaskInfo, TaskStatus, TaskType
from app.web.services import crawl_worker, task_manager

_REAL_WORKER = task_manager._run_worker_in_subprocess


@pytest.fixture
def log_root(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_LOG_DIR", str(tmp_path))
    return tmp_path


class RecordingConnection:
    def __init__(self):
        self.events = []

    def send(self, event):
        self.events.append(json.loads(event))

    def close(self):
        pass


def test_task_file_isolation_levels_and_closed_handlers(log_root):
    first, second = TaskDiskLogger("11111111"), TaskDiskLogger("22222222")
    try:
        first.write("INFO", "中文开始", platform="xhs", keyword="DeepSeek")
        second.write("ERROR", "只属于第二个任务", platform="bili", traceback="Traceback: retained")
    finally:
        first.close()
        second.close()
    first_text = (first.directory / "run.log").read_text(encoding="utf-8")
    second_text = (second.directory / "error.log").read_text(encoding="utf-8")
    assert "中文开始" in first_text and "DeepSeek" in first_text
    assert "task_id=11111111" in first_text and "platform=xhs" in first_text
    assert "只属于第二个任务" not in first_text
    assert (first.directory / "error.log").read_text(encoding="utf-8") == ""
    assert "Traceback: retained" in second_text
    first.write("ERROR", "handler 已关闭")
    logger.error("不属于采集任务的日志")
    assert (first.directory / "run.log").read_text(encoding="utf-8") == first_text


def test_same_task_name_in_two_log_roots_does_not_mix_records(log_root, tmp_path, monkeypatch):
    first = TaskDiskLogger("11111111")
    monkeypatch.setattr(config, "CRAWLER_LOG_DIR", str(tmp_path / "other"))
    second = TaskDiskLogger("11111111")
    try:
        first.write("INFO", "first-root")
        second.write("INFO", "second-root")
    finally:
        first.close()
        second.close()
    assert "second-root" not in (first.directory / "run.log").read_text(encoding="utf-8")
    assert "first-root" not in (second.directory / "run.log").read_text(encoding="utf-8")


def test_loguru_and_standard_logging_forward_full_exception(monkeypatch):
    keyword_var = ContextVar("keyword", default="")
    monkeypatch.setitem(sys.modules, "var", SimpleNamespace(source_keyword_var=keyword_var))
    def run(_):
        with crawl_log_context(platform="bili"):
            keyword_var.set("DeepSeek")
            try:
                raise AssertionError()
            except AssertionError:
                logger.exception("B站请求失败")
            try:
                raise ValueError("标准 logging 异常")
            except ValueError:
                logging.getLogger("MediaCrawler").exception("评论请求失败")
        print(json.dumps({"type": "result", "success": True}))
    monkeypatch.setattr(crawl_worker, "run_worker", run)
    connection = RecordingConnection()
    task_manager._run_worker_in_subprocess({"task_id": "11111111"}, connection)
    errors = [event for event in connection.events if event.get("level") == "error"]
    assert len(errors) == 2
    assert "AssertionError" in errors[0]["traceback"]
    assert "raise AssertionError()" in errors[0]["traceback"]
    assert "ValueError" in errors[1]["traceback"]
    assert all(event["platform"] == "bili" and event["keyword"] == "DeepSeek" for event in errors)
    assert all(event["task_id"] == "11111111" for event in errors)


def test_platform_context_does_not_reuse_previous_keyword(monkeypatch):
    keyword_var = ContextVar("keyword", default="")
    monkeypatch.setitem(sys.modules, "var", SimpleNamespace(source_keyword_var=keyword_var))
    with crawl_log_context(task_id="11111111"):
        with crawl_log_context(platform="xhs"):
            keyword_var.set("first-keyword")
            assert current_log_context()["keyword"] == "first-keyword"
        with crawl_log_context(platform="wb"):
            assert current_log_context()["keyword"] == "-"
        assert current_log_context()["platform"] == "-"
        assert current_log_context()["keyword"] == "-"


def test_log_files_rotate(log_root, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_LOG_ROTATION", "500 B")
    disk_log = TaskDiskLogger("11111111")
    try:
        for index in range(20):
            disk_log.write("INFO", f"entry-{index}:" + "日志" * 50)
    finally:
        disk_log.close()
    files = list(disk_log.directory.glob("run*.log"))
    assert len(files) > 1
    text = "".join(path.read_text(encoding="utf-8") for path in files)
    assert all(f"entry-{index}:" in text for index in range(20))


def test_retention_keeps_active_recent_and_unrelated_files(log_root):
    expired = log_root / "11111111"
    active = log_root / "22222222"
    recent = log_root / "33333333"
    old = time.time() - 10 * 86400
    for directory in (expired, active, recent):
        directory.mkdir()
        path = directory / "run.log"
        path.write_text("keep or expire", encoding="utf-8")
        if directory != recent:
            os.utime(path, (old, old))
    unrelated = expired / "data.csv"
    unrelated.write_text("do not delete", encoding="utf-8")
    os.utime(unrelated, (old, old))
    unknown = log_root / "backups"
    unknown.mkdir()
    (unknown / "run.log").write_text("do not touch", encoding="utf-8")
    os.utime(unknown / "run.log", (old, old))
    cleanup_expired_logs(log_root, 7, {active.resolve()})
    assert not (expired / "run.log").exists()
    assert unrelated.exists() and (active / "run.log").exists() and (recent / "run.log").exists()
    assert (unknown / "run.log").exists()


def test_log_task_id_rejects_path_traversal(log_root):
    with pytest.raises(ValueError, match="任务编号"):
        TaskDiskLogger("../outside")


@pytest.mark.parametrize("status", [TaskStatus.completed, TaskStatus.stopped, TaskStatus.failed])
def test_task_end_and_error_records_survive_handler_cleanup(log_root, monkeypatch, status):
    monkeypatch.setattr(task_manager.TaskManager, "_instance", None)
    manager = task_manager.TaskManager()
    manager._tasks["11111111"] = TaskInfo(
        task_id="11111111", type=TaskType.deep_sentiment,
        status=TaskStatus.stopping if status == TaskStatus.stopped else TaskStatus.running,
        created_at="2026-11-04T01:00:00+08:00",
    )
    disk_log = TaskDiskLogger("11111111")
    manager._task_logs["11111111"] = disk_log
    reader, writer = multiprocessing.Pipe(duplex=False)
    writer.send(json.dumps({
        "type": "log", "level": "error", "message": "B站有部分失败",
        "platform": "bili", "traceback": "Traceback: original platform failure",
    }))
    if status != TaskStatus.stopped:
        writer.send(json.dumps({"type": "result", "success": status == TaskStatus.completed, "error": "test-error"}))
    writer.close()
    process = SimpleNamespace(is_alive=lambda: False, exitcode=0, join=lambda **_: None)
    asyncio.run(manager._read_pipe("11111111", process, reader))
    assert manager.get_task("11111111").status == status
    assert manager._task_logs == {} and disk_log.closed
    text = (disk_log.directory / "run.log").read_text(encoding="utf-8")
    assert f"status={status.value}" in text
    assert "Traceback: original platform failure" in (disk_log.directory / "error.log").read_text(encoding="utf-8")


def test_disk_log_survives_web_buffer_limits(log_root, monkeypatch):
    monkeypatch.setattr(task_manager.TaskManager, "_instance", None)
    manager = task_manager.TaskManager()
    manager._log_buffers["11111111"] = []
    disk_log = TaskDiskLogger("11111111")
    manager._task_logs["11111111"] = disk_log
    try:
        manager._log("11111111", "error", "完整消息" + "x" * 3000, {
            "platform": "bili", "keyword": "DeepSeek", "traceback": "FULL TRACEBACK",
        })
        for index in range(510):
            manager._log("11111111", "info", f"line-{index}")
    finally:
        manager._close_task_log("11111111")
    assert len(manager._log_buffers["11111111"]) == 500
    text = (disk_log.directory / "run.log").read_text(encoding="utf-8")
    assert "完整消息" + "x" * 3000 in text
    assert "FULL TRACEBACK" in text and "line-0" in text and "line-509" in text


def _spawned_platform_failure(connection, task_id="11111111"):
    """Runs in a real subprocess; imports the real entry, but mocks platform network work."""
    from unittest.mock import AsyncMock
    from app.deep_sentiment.platform_crawler import PlatformCrawler
    from app.web.services import crawl_worker

    def simulate_worker(_):
        crawler = PlatformCrawler()
        crawler._init_common_config(["DeepSeek"], 20, "phone")
        os.chdir(Path(__file__).resolve().parents[1] / "MediaCrawler")
        from main import CrawlerFactory
        real_crawler = CrawlerFactory.create_crawler("bili")
        async def fail():
            from var import source_keyword_var
            source_keyword_var.set("DeepSeek")
            raise AssertionError()
        real_crawler.start = AsyncMock(side_effect=fail)
        CrawlerFactory.create_crawler = lambda **kwargs: real_crawler
        result = asyncio.run(crawler._run_crawler_async("bili", ["DeepSeek"], "phone", 20))
        print(json.dumps({"type": "result", "success": False, "error": result["error"]}))
    crawl_worker.run_worker = simulate_worker
    _REAL_WORKER({"task_id": task_id}, connection)


def _simulated_worker_entry(config, connection):
    _spawned_platform_failure(connection, config["task_id"])


def test_start_task_creates_logs_and_closes_them_after_real_worker(log_root, monkeypatch):
    monkeypatch.setattr(task_manager.TaskManager, "_instance", None)
    monkeypatch.setattr(task_manager, "_run_worker_in_subprocess", _simulated_worker_entry)
    manager = task_manager.TaskManager()
    async def exercise():
        task_id = manager.start_task(TaskType.deep_sentiment, {"platforms": ["bili"]})
        while task_id in manager._task_logs:
            await asyncio.sleep(0.01)
        return task_id
    task_id = asyncio.run(asyncio.wait_for(exercise(), timeout=30))
    task = manager.get_task(task_id)
    assert task.status == TaskStatus.failed and task.error == "AssertionError"
    text = (log_root / task_id / "run.log").read_text(encoding="utf-8")
    assert "任务创建 type=deep_sentiment" in text
    assert "磁盘日志目录" in text and "status=failed" in text
    assert f"task_id={task_id}" in text
    assert "AssertionError" in (log_root / task_id / "error.log").read_text(encoding="utf-8")


def test_spawned_platform_failure_persists_traceback_and_task_end(log_root, monkeypatch):
    monkeypatch.setattr(task_manager.TaskManager, "_instance", None)
    manager = task_manager.TaskManager()
    manager._tasks["11111111"] = TaskInfo(
        task_id="11111111", type=TaskType.deep_sentiment, status=TaskStatus.running,
        created_at="2026-11-04T01:00:00+08:00",
    )
    manager._active_task_id = "11111111"
    disk_log = TaskDiskLogger("11111111")
    manager._task_logs["11111111"] = disk_log
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe()
    process = context.Process(target=_spawned_platform_failure, args=(writer,))
    process.start()
    writer.close()
    try:
        asyncio.run(asyncio.wait_for(manager._read_pipe("11111111", process, reader), timeout=30))
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
        manager._close_task_log("11111111")
    assert manager.get_task("11111111").error == "AssertionError"
    assert manager.get_task("11111111").status == TaskStatus.failed
    text = (disk_log.directory / "error.log").read_text(encoding="utf-8")
    assert "platform=bili" in text and "keyword=DeepSeek" in text
    assert "Traceback (most recent call last)" in text
    assert "raise AssertionError()" in text
    assert "status=failed" in text
    assert manager._task_logs == {}
