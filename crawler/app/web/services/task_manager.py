# -*- coding: utf-8 -*-
"""
TaskManager — 在独立子进程中运行爬虫任务，通过管道读取进度事件，广播给 WebSocket 订阅者。

单例模式，内存存储，强制串行执行（仅允许一个活跃任务）。
"""

import asyncio
import json
import multiprocessing
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from loguru import logger

from app.web.schemas import TaskType, TaskStatus, TaskInfo, TaskSummary, TaskProgress
from app.task_logging import TaskDiskLogger, crawl_log_context, current_log_context, exception_summary


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskManager:
    """爬虫任务管理器（单例）"""

    _instance: Optional["TaskManager"] = None

    def __new__(cls) -> "TaskManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._tasks: Dict[str, TaskInfo] = {}
        self._active_task_id: Optional[str] = None
        self._subscribers: Dict[str, List[asyncio.Queue]] = {}
        self._log_buffers: Dict[str, List[Dict[str, Any]]] = {}
        self._processes: Dict[str, multiprocessing.Process] = {}
        self._task_logs: Dict[str, TaskDiskLogger] = {}

    # ====================== 公开方法 ======================

    def start_task(
        self,
        task_type: TaskType,
        config: Dict[str, Any],
        on_started: Optional[Callable] = None,
    ) -> str:
        """启动一个新任务，返回 task_id。如果有活跃任务则抛出 RuntimeError。"""
        if self._active_task_id is not None:
            active = self._tasks.get(self._active_task_id)
            if active and active.status in (TaskStatus.pending, TaskStatus.running, TaskStatus.stopping):
                raise RuntimeError(
                    f"当前已有任务正在运行 (task_id: {self._active_task_id})，请先停止或等待完成"
                )

        task_id = str(uuid.uuid4())[:8]
        now = _now_iso()

        task = TaskInfo(
            task_id=task_id,
            type=task_type,
            status=TaskStatus.pending,
            created_at=now,
            config=config,
        )
        self._tasks[task_id] = task
        self._active_task_id = task_id
        self._log_buffers[task_id] = []

        if on_started:   # TODO 扩展钩子回调
            on_started()

        try:
            self._task_logs[task_id] = TaskDiskLogger(task_id)
            self._task_logs[task_id].write("INFO", f"任务创建 type={task_type.value}")
            self._log(task_id, "info", f"磁盘日志目录：{self._task_logs[task_id].directory}")
            self._spawn_worker(task_id)
        except Exception as exc:
            disk_log = self._task_logs.get(task_id)
            if disk_log:
                disk_log.exception("无法启动采集任务")
            self._finish_task(task_id, TaskStatus.failed, error=exception_summary(exc))
            self._close_task_log(task_id)
            raise RuntimeError(f"无法启动采集任务: {exception_summary(exc)}") from exc
        return task_id

    def stop_task(self, task_id: str) -> bool:
        """请求停止任务。返回 True 表示成功发送停止信号。"""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task.status not in (TaskStatus.pending, TaskStatus.running):
            return False

        task.status = TaskStatus.stopping
        self._log(task_id, "info", "收到停止请求")
        self._broadcast(task_id, {
            "type": "status_change",
            "from": "running",
            "to": "stopping",
            "timestamp": _now_iso(),
        })

        proc = self._processes.get(task_id)
        if proc and proc.is_alive():
            proc.terminate()
        else:
            self._finish_task(task_id, TaskStatus.stopped)
            if proc is None:
                self._close_task_log(task_id)

        return True

    def get_task(self, task_id: str) -> Optional[TaskInfo]:
        return self._tasks.get(task_id)

    def list_tasks(self, limit: int = 20) -> Dict[str, Any]:
        """返回活跃任务 + 最近任务列表。"""
        active = self._tasks.get(self._active_task_id) if self._active_task_id else None

        sorted_tasks = sorted(
            self._tasks.values(),
            key=lambda t: t.created_at,
            reverse=True,
        )
        recents = [
            TaskSummary(
                task_id=t.task_id,
                type=t.type,
                status=t.status,
                created_at=t.created_at,
                ended_at=t.ended_at,
                error=t.error,
            )
            for t in sorted_tasks[:limit]
        ]

        return {"active": active, "recent": recents}

    def subscribe(self, task_id: str, queue: asyncio.Queue) -> None:
        """订阅某个任务的进度事件。"""
        if task_id not in self._subscribers:
            self._subscribers[task_id] = []
        self._subscribers[task_id].append(queue)

        # 回放已有日志
        for log_entry in self._log_buffers.get(task_id, []):
            try:
                queue.put_nowait(log_entry)
            except asyncio.QueueFull:
                # 直接把这条进度丢弃，绝对不允许你卡住我发给其他人的进度
                pass

    def unsubscribe(self, task_id: str, queue: asyncio.Queue) -> None:
        """取消订阅。"""
        queues = self._subscribers.get(task_id, [])
        if queue in queues:
            queues.remove(queue)


    def _spawn_worker(self, task_id: str) -> None:
        """在子进程中启动爬虫 worker。"""
        task = self._tasks[task_id]

        # 获取 父子进程连接
        parent_conn, child_conn = multiprocessing.Pipe()

        worker_config = {
            "task_id": task_id,
            "type": task.type.value,
            "target_date": task.config.get("target_date"),
            "platforms": task.config.get("platforms"),
            "sources": task.config.get("sources"),
            "max_keywords": task.config.get("max_keywords"),
            "max_notes": task.config.get("max_notes"),
            "login_type": task.config.get("login_type"),
        }

        # 父进程操作子进程的句柄对象
        proc = multiprocessing.Process(
            target=_run_worker_in_subprocess,
            args=(worker_config, child_conn),
            daemon=True,
        )
        try:
            proc.start()
        except Exception as exc:
            parent_conn.close()
            child_conn.close()
            self._finish_task(task_id, TaskStatus.failed, error=f"无法启动采集进程: {exc}")
            raise RuntimeError(f"无法启动采集进程: {exc}") from exc
        child_conn.close()
        self._processes[task_id] = proc

        task.status = TaskStatus.running
        task.started_at = _now_iso()

        # 向当前事件循环的线程里扔了一个“后台协程任务”
        asyncio.create_task(self._read_pipe(task_id, proc, parent_conn))

    async def _read_pipe(
        self,
        task_id: str,
        proc: multiprocessing.Process,
        conn,
    ) -> None:
        """异步读取子进程的 stdout 管道，解析 JSON 事件并广播。"""
        task = self._tasks.get(task_id)
        start_time = time.time()

        loop = asyncio.get_event_loop()

        def _read_line() -> Optional[str]:
            """阻塞读取一行，在子进程结束后返回 None。"""
            try:
                if conn.poll(0.5):
                    return conn.recv()
                return None
            except (EOFError, BrokenPipeError):
                return None

        try:
            # 进程退出后仍要读完管道，最后一条 result 可能尚未消费。
            while True:
                line = await loop.run_in_executor(None, _read_line)
                if not line:
                    if not proc.is_alive():
                        break
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning(f"[TaskManager] 无法解析 worker 输出: {line[:200]}")
                    continue

                elapsed = time.time() - start_time
                event["elapsed_seconds"] = round(elapsed, 1)

                event_type = event.get("type", "")

                if event_type == "result":
                    if task.status == TaskStatus.stopping:
                        self._finish_task(task_id, TaskStatus.stopped, elapsed=elapsed)
                    else:
                        self._finish_task(
                            task_id,
                            TaskStatus.completed if event.get("success") else TaskStatus.failed,
                            error=event.get("error") or "采集失败，请查看平台日志",
                            result=event.get("data"), elapsed=elapsed,
                        )
                    continue

                elif event_type == "progress":
                    task.progress = TaskProgress(
                        stage=task.progress.stage,
                        current_platform=event.get("platform"),
                        platforms_completed=event.get("platforms_completed", []),
                        keywords_total=event.get("keywords_total", 0),
                        keywords_processed=event.get("keywords_processed", 0),
                        notes_collected=event.get("notes_collected", 0),
                        elapsed_seconds=round(elapsed, 1),
                    )

                elif event_type == "stage":
                    task.progress.stage = event.get("stage", "")
                    self._log(task_id, "info", event.get("message", ""), event)

                elif event_type == "log":
                    self._log(task_id, event.get("level", "info"), event.get("message", ""), event)

                # 文件保存完整内容；网页只展示摘要。
                web_event = {key: value for key, value in event.items() if key != "traceback"}
                if "message" in web_event:
                    web_event["message"] = web_event["message"][:2000]
                self._broadcast(task_id, web_event)
        except Exception as exc:
            if proc.is_alive():
                proc.terminate()
            if task_id in self._task_logs:
                self._task_logs[task_id].exception("读取采集进度失败")
            self._finish_task(task_id, TaskStatus.failed, error=f"读取采集进度失败: {exc}")
        finally:
            proc.join(timeout=0)
            if task.status == TaskStatus.stopping:
                self._finish_task(task_id, TaskStatus.stopped, elapsed=time.time() - start_time)
            elif task.status in (TaskStatus.pending, TaskStatus.running):
                self._finish_task(
                    task_id, TaskStatus.failed,
                    error=f"采集进程已退出但未返回结果 (exitcode={proc.exitcode})，请检查平台登录或后台日志",
                    elapsed=time.time() - start_time,
                )
            conn.close()
            self._processes.pop(task_id, None)
            self._close_task_log(task_id)

    def _finish_task(self, task_id, status, *, error=None, result=None, elapsed=None):
        """所有结束路径统一收尾，避免 running/stopping 残留。"""
        task = self._tasks[task_id]
        if task.status in (TaskStatus.completed, TaskStatus.failed, TaskStatus.stopped):
            return
        task.status = status
        task.ended_at = _now_iso()
        task.error = error if status == TaskStatus.failed else None
        task.result = result
        if elapsed is None and task.started_at:
            elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(task.started_at)).total_seconds()
        if elapsed is not None:
            task.progress.elapsed_seconds = round(elapsed, 1)
        if self._active_task_id == task_id:
            self._active_task_id = None
        disk_log = self._task_logs.get(task_id)
        if disk_log:
            disk_log.write(
                "ERROR" if status == TaskStatus.failed else "INFO",
                f"任务结束 status={status.value} elapsed_seconds={task.progress.elapsed_seconds}"
                + (f" error={task.error}" if task.error else ""),
            )
        self._broadcast(task_id, {
            "type": "result", "status": status.value,
            "success": status == TaskStatus.completed, "error": task.error,
            "data": result, "elapsed_seconds": task.progress.elapsed_seconds,
            "timestamp": task.ended_at,
        })

    def _close_task_log(self, task_id):
        disk_log = self._task_logs.pop(task_id, None)
        if disk_log:
            disk_log.close()

    def _log(self, task_id: str, level: str, message: str, event=None) -> None:
        """先完整落盘，再写网页缓冲（最近 500 条摘要）。"""
        event = event or {}
        disk_log = self._task_logs.get(task_id)
        if disk_log:
            disk_log.write(
                level, message, platform=event.get("platform"), keyword=event.get("keyword"),
                source=event.get("source"), traceback=event.get("traceback"),
            )
        entry = {
            "type": "log",
            "level": level,                 # 日志级别
            "message": message[:2000],      # 网页摘要，文件保存完整内容
            "timestamp": _now_iso(),        # 日志时间
        }
        buf = self._log_buffers.setdefault(task_id, [])
        buf.append(entry)
        if len(buf) > 500:
            self._log_buffers[task_id] = buf[-500:]

    def _broadcast(self, task_id: str, event: Dict[str, Any]) -> None:
        """向所有订阅者广播事件。"""
        queues = self._subscribers.get(task_id, [])
        dead = []
        for q in queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass
            except Exception:
                dead.append(q)
        for q in dead:
            queues.remove(q)


def _run_worker_in_subprocess(config: Dict[str, Any], child_conn) -> None:
    """在子进程中运行 worker，通过 Pipe 发送进度事件。"""
    import json as _json
    import io
    import sys as _sys
    import logging
    import traceback
    from threading import RLock

    # 将项目根目录加入 sys.path，确保 import app 能找到
    worker_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    project_root = os.path.dirname(worker_dir)
    if project_root not in _sys.path:
        _sys.path.insert(0, project_root)

    send_lock = RLock()

    def send(event):
        with send_lock:
            child_conn.send(_json.dumps(event, ensure_ascii=False))

    def send_log(message, level="info", *, source="stdout", exception_trace=None):
        context = current_log_context()
        context["task_id"] = config.get("task_id") or context["task_id"]
        send({
            "type": "log", "level": level, "message": str(message),
            "timestamp": _now_iso(), **context, "source": source,
            **({"traceback": exception_trace} if exception_trace else {}),
        })

    def forward_loguru(message):
        record = message.record
        exception = record["exception"]
        exception_trace = None
        if exception:
            exception_trace = "".join(traceback.format_exception(
                exception.type, exception.value, exception.traceback,
            ))
        send_log(
            record["message"], record["level"].name.lower(),
            source=record["extra"].get("log_source") or f"{record['name']}:{record['line']}",
            exception_trace=exception_trace,
        )

    class PipeWriter(io.TextIOBase):
        """Text stream for worker output; .buffer is reserved for binary streams."""

        def __init__(self):
            super().__init__()
            self._pending_text = ""

        @property
        def encoding(self):
            return "utf-8"

        @property
        def errors(self):
            return "replace"

        def writable(self):
            return not self.closed

        def isatty(self):
            return False

        def write(self, value):
            if self.closed:
                raise ValueError("I/O operation on closed worker output")
            with send_lock:
                self._pending_text += value
                while "\n" in self._pending_text:
                    line, self._pending_text = self._pending_text.split("\n", 1)
                    if not line.strip():
                        continue
                    try:
                        event = _json.loads(line)
                    except ValueError:
                        send_log(line)
                    else:
                        if isinstance(event, dict) and "type" in event:
                            send(event)
                        else:
                            send_log(line)
            return len(value)

        def flush(self):
            if self.closed:
                return
            with send_lock:
                if self._pending_text.strip():
                    send_log(self._pending_text)
                self._pending_text = ""

    class ProgressLogHandler(logging.Handler):
        def emit(self, record):
            try:
                logger.bind(log_source=f"{record.name}:{record.lineno}").opt(
                    exception=record.exc_info if record.exc_info and record.exc_info[0] else None,
                ).log(
                    record.levelname if record.levelname in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
                    else record.levelno, record.getMessage(),
                )
            except (OSError, EOFError):
                pass

    old_stdout = _sys.stdout
    writer = PipeWriter()
    handler = ProgressLogHandler(level=logging.INFO)
    media_logger = logging.getLogger("MediaCrawler")
    old_propagate = media_logger.propagate
    sink_id = None
    try:
        _sys.stdout = writer
        # 实际子进程只转发日志；控制台和文件均由主进程输出，避免重复打印。
        if multiprocessing.parent_process() is not None:
            try:
                logger.remove(0)
            except ValueError:
                pass
        media_logger.addHandler(handler)
        media_logger.propagate = False
        sink_id = logger.add(forward_loguru, level="DEBUG", catch=True, diagnose=False)
        with crawl_log_context(task_id=config.get("task_id", "-")):
            from app.web.services.crawl_worker import run_worker
            run_worker(config)
    except (Exception, SystemExit) as exc:
        try:
            error = exception_summary(exc) if not isinstance(exc, SystemExit) else f"采集程序提前退出 (exitcode={exc.code})，请检查平台登录"
            send_log(
                f"工作进程异常: {error}", "error", source="crawl_worker",
                exception_trace=traceback.format_exc(),
            )
            send({
                "type": "result",
                "success": False,
                "error": error,
                "timestamp": _now_iso(),
            })
        except (OSError, EOFError):
            pass
    finally:
        _sys.stdout = old_stdout
        media_logger.removeHandler(handler)
        media_logger.propagate = old_propagate
        if sink_id is not None:
            logger.remove(sink_id)
        try:
            writer.close()
        except (OSError, EOFError):
            pass
        child_conn.close()
