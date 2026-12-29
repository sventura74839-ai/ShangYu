"""统一任务管理器"""
import asyncio
import json
from pathlib import Path
import re
import uuid
from dataclasses import asdict, dataclass
from typing import Coroutine

from engines.common.reports import save_report
from engines.contracts.settings import get_settings


@dataclass(slots=True)
class ResearchTask:
    query: str
    task_id: str


class ResearchTaskManager:
    """研究任务的任务管理器"""

    def __init__(self):
        """初始化研究任务与异步任务容器"""
        self.research_tasks: dict[str, ResearchTask] = {}
        self.async_tasks: set[asyncio.Task] = set()

    def create_research_task(self, query: str) -> ResearchTask:
        """创建并登记新的研究任务"""
        research_task = ResearchTask(query=query, task_id=str(uuid.uuid4().hex))
        # 只保存可序列化的 ID 和主题，重启后可继续使用已经落盘的研究材料。
        task_dir = Path(get_settings().RUNTIME_DIR) / research_task.task_id
        save_report(task_dir, "task.json", json.dumps(asdict(research_task), ensure_ascii=False))
        self.research_tasks[research_task.task_id] = research_task
        return research_task

    def get_research_task(self, task_id: str) -> ResearchTask:
        """优先读取内存；服务重启后，从当前任务目录恢复 ID 和主题。"""
        if task_id not in self.research_tasks and re.fullmatch(r"[0-9a-f]{32}", task_id):
            task_file = Path(get_settings().RUNTIME_DIR) / task_id / "task.json"
            if task_file.is_file():
                metadata = json.loads(task_file.read_text(encoding="utf-8"))
                if (not isinstance(metadata, dict) or metadata.get("task_id") != task_id
                        or not isinstance(metadata.get("query"), str) or not metadata["query"].strip()):
                    raise ValueError("研究任务元数据无效")
                self.research_tasks[task_id] = ResearchTask(task_id=task_id, query=metadata["query"])
        return self.research_tasks[task_id]

    def submit_task(self, coroutine: Coroutine) -> asyncio.Task:
        """提交协程并跟踪其异步任务"""
        task = asyncio.create_task(coroutine)
        self.async_tasks.add(task)
        task.add_done_callback(self.async_tasks.discard)
        return task

    async def cancel_all_tasks(self):
        """取消并等待所有未完成的异步任务"""
        tasks = tuple(task for task in self.async_tasks if not task.done())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


research_task_manager = ResearchTaskManager()
