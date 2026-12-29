"""Regression checks for worker exits, buffered results, cancellation and login errors."""

import asyncio
import importlib.util
import io
import json
import logging
import multiprocessing
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from pathlib import Path

import pytest

from app.web.schemas import TaskInfo, TaskStatus, TaskType
from app.web.services import task_manager as module


@pytest.fixture
def manager(monkeypatch, tmp_path):
    from app import config
    monkeypatch.setattr(config, "CRAWLER_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(module.TaskManager, "_instance", None)
    tm = module.TaskManager()
    tm._tasks["test-task"] = TaskInfo(
        task_id="test-task", type=TaskType.deep_sentiment, status=TaskStatus.running,
        created_at="2026-11-03T12:00:00+00:00",
    )
    tm._active_task_id = "test-task"
    return tm


def finished_process(code=0):
    return SimpleNamespace(is_alive=lambda: False, exitcode=code, join=Mock())


def buffered_pipe(*events):
    reader, writer = multiprocessing.Pipe(duplex=False)
    for event in events:
        writer.send(json.dumps(event))
    writer.close()
    return reader


@pytest.mark.parametrize("code", [0, 1])
def test_exit_without_result_is_failure_even_for_zero_exitcode(manager, code):
    asyncio.run(manager._read_pipe("test-task", finished_process(code), buffered_pipe()))
    task = manager.get_task("test-task")
    assert task.status == TaskStatus.failed
    assert f"exitcode={code}" in task.error
    assert task.ended_at
    assert manager.list_tasks()["active"] is None


def test_final_result_is_drained_after_worker_has_exited(manager):
    queue = asyncio.Queue()
    manager.subscribe("test-task", queue)
    asyncio.run(manager._read_pipe("test-task", finished_process(), buffered_pipe(
        {"type": "log", "message": "login completed", "level": "info"},
        {"type": "result", "success": True, "data": {"collected": 3}},
    )))
    task = manager.get_task("test-task")
    assert task.status == TaskStatus.completed
    assert task.result == {"collected": 3}
    assert [queue.get_nowait()["type"] for _ in range(queue.qsize())] == ["log", "result"]


def test_stopping_process_finishes_as_stopped(manager):
    manager._tasks["test-task"].status = TaskStatus.stopping
    asyncio.run(manager._read_pipe("test-task", finished_process(1), buffered_pipe()))
    assert manager.get_task("test-task").status == TaskStatus.stopped
    assert manager.get_task("test-task").error is None
    assert manager.list_tasks()["active"] is None


def test_stop_with_missing_process_clears_stale_active_task(manager):
    assert manager.stop_task("test-task")
    assert manager.get_task("test-task").status == TaskStatus.stopped
    assert manager.list_tasks()["active"] is None


def test_process_start_failure_does_not_leave_pending_task(manager, monkeypatch):
    manager._active_task_id = None
    process = Mock()
    process.start.side_effect = OSError("spawn failed")
    monkeypatch.setattr(module.multiprocessing, "Process", Mock(return_value=process))
    with pytest.raises(RuntimeError, match="spawn failed"):
        manager.start_task(TaskType.deep_sentiment, {})
    newest = manager.list_tasks()["recent"][0]
    assert newest.status == TaskStatus.failed
    assert manager.list_tasks()["active"] is None


class RecordingConnection:
    def __init__(self):
        self.events = []
        self.closed = False

    def send(self, value):
        assert not self.closed
        self.events.append(json.loads(value))

    def close(self):
        self.closed = True


@pytest.mark.parametrize("exception", [RuntimeError("login timed out"), SystemExit(0)])
def test_worker_reports_exception_before_closing_pipe(monkeypatch, exception):
    from app.web.services import crawl_worker
    def fail(_):
        raise exception
    monkeypatch.setattr(crawl_worker, "run_worker", fail)
    conn = RecordingConnection()
    module._run_worker_in_subprocess({}, conn)
    assert conn.closed
    assert conn.events[-1]["type"] == "result"
    assert conn.events[-1]["success"] is False
    assert conn.events[-1]["error"]


def test_worker_streams_login_logs_and_split_stdout(monkeypatch):
    from app.web.services import crawl_worker
    def run(_):
        logging.getLogger("MediaCrawler").warning("Please log in manually")
        sys.stdout.write('{"type": "result",')
        sys.stdout.write(' "success": true}\n')
    monkeypatch.setattr(crawl_worker, "run_worker", run)
    conn = RecordingConnection()
    module._run_worker_in_subprocess({}, conn)
    assert any(e.get("message") == "Please log in manually" for e in conn.events)
    assert conn.events[-1] == {"type": "result", "success": True}


def test_worker_stdout_supports_text_stream_metadata_and_unicode(monkeypatch):
    from app.web.services import crawl_worker
    def run(_):
        assert isinstance(sys.stdout, io.TextIOBase)
        assert sys.stdout.encoding.lower() == "utf-8"
        assert sys.stdout.errors == "replace"
        assert sys.stdout.writable()
        assert not sys.stdout.isatty()
        # A .buffer attribute would promise a binary stream, never a pending str.
        if hasattr(sys.stdout, "buffer"):
            assert callable(sys.stdout.buffer.write)
        print("中文日志")
        sys.stdout.write("未换行日志")
        sys.stdout.flush()
        print(json.dumps({"type": "result", "success": True}))
    monkeypatch.setattr(crawl_worker, "run_worker", run)
    conn = RecordingConnection()
    module._run_worker_in_subprocess({}, conn)
    assert conn.events[-1] == {"type": "result", "success": True}, conn.events
    assert [event.get("message") for event in conn.events[:-1]] == ["中文日志", "未换行日志"]


def test_real_mediacrawler_import_and_all_platform_factories_under_worker_stdout(monkeypatch):
    """Cover the real UTF-8 setup that previously crashed before any crawler started."""
    from app.web.services import crawl_worker
    source = Path(__file__).resolve().parents[1] / "MediaCrawler" / "main.py"
    monkeypatch.chdir(source.parent)
    def run(_):
        writer = sys.stdout
        original_stderr = sys.stderr
        try:
            spec = importlib.util.spec_from_file_location("mediacrawler_stdout_regression", source)
            entry = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(entry)
            assert sys.stdout is writer
            for platform, crawler_type in entry.CrawlerFactory.CRAWLERS.items():
                assert isinstance(entry.CrawlerFactory.create_crawler(platform), crawler_type)
            print(json.dumps({"type": "result", "success": True, "data": {"platforms": 7}}))
        finally:
            sys.stderr = original_stderr
    monkeypatch.setattr(crawl_worker, "run_worker", run)
    conn = RecordingConnection()
    module._run_worker_in_subprocess({}, conn)
    assert conn.events[-1] == {"type": "result", "success": True, "data": {"platforms": 7}}, conn.events


def test_old_worker_cleanup_preserves_new_active_task(manager):
    manager._active_task_id = "new-task"
    asyncio.run(manager._read_pipe("test-task", finished_process(), buffered_pipe()))
    assert manager._active_task_id == "new-task"


def test_platform_system_exit_does_not_abort_other_platforms(monkeypatch):
    from app.deep_sentiment.platform_crawler import PlatformCrawler
    crawler = PlatformCrawler()
    monkeypatch.setattr(crawler, "_init_common_config", Mock())
    factory = Mock()
    factory.create_crawler.return_value = SimpleNamespace(start=AsyncMock(side_effect=SystemExit(0)))
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(CrawlerFactory=factory))
    result = asyncio.run(crawler.run_multi_platform_crawl_by_keywords(["topic"], ["xhs", "wb"]))
    assert result["failed_tasks"] == 2
    assert factory.create_crawler.call_count == 2


def test_pipeline_returns_platform_error_instead_of_unknown_error():
    from app.pipeline import CrawlerPipeline
    pipeline = CrawlerPipeline()
    pipeline.keyword_manager.get_latest_keywords = AsyncMock(return_value=["topic"])
    pipeline.platform_crawler.run_multi_platform_crawl_by_keywords = AsyncMock(return_value={
        "successful_tasks": 0, "total_tasks": 1,
        "keyword_results": {"topic": {"wb": {"success": False, "error": "微博登录超时"}}},
    })
    result = asyncio.run(pipeline.run_deep_sentiment(platforms=["wb"]))
    assert result["success"] is False
    assert result["error"] == "wb: 微博登录超时"
