"""函数 sink 转发研究进度的独立示例。

在项目根目录运行：
    .venv/Scripts/python.exe -X utf8 -m examples.log_progress_sink_demo

复用现有事件总线和 SSE 服务；使用临时日志目录，不调用模型或数据库。
"""

import asyncio
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

from loguru import logger

from app.services.sse.research_progress_stream import ResearchProgressStream
from engines.common.events import RoleProgressEvent, publish_role_progress
from engines.contracts.agent_rules import ROLE_KEY
from engines.contracts.settings import get_settings


@contextmanager
def router_log_by_role(
    role: ROLE_KEY,
    task_id: str,
    *,
    log_dir: Path | None = None,
) -> Iterator[None]:
    """为一次角色任务添加文件 sink 和进度函数 sink，退出时移除二者。"""
    loop = asyncio.get_running_loop()
    log_dir = Path(log_dir) if log_dir is not None else Path(get_settings().LOG_DIR)
    handler_ids: list[int] = []

    def belongs_to_this_run(record: dict[str, Any]) -> bool:
        """共享 logger 中，只接收当前任务、当前角色的日志。"""
        extra = record["extra"]
        return extra.get("task_id") == task_id and extra.get("role") == role

    def forward_progress(message: Any) -> None:
        """进度转发函数：Loguru 收到日志后自动调用它。"""
        record = message.record
        extra = record["extra"]
        status = extra.get("status")
        pct = extra.get("progress_pct")

        # 普通日志没有进度字段，只写日志；无效进度也不转发。
        if not isinstance(status, str) or not status:
            return
        if type(pct) is not int or not 0 <= pct <= 100:
            return

        # 只取消息正文和业务字段，不转发格式化后的整行日志。
        event = RoleProgressEvent(
            task_id=task_id,
            role=role,
            status=status,
            message=record["message"],
            progress_pct=pct,
        )

        # 把发布动作交回事件循环，在本次日志处理结束后执行。
        # sink 内不直接发布事件，避免订阅者再次写日志导致重入。
        loop.call_soon_threadsafe(publish_role_progress, event)

    with logger.contextualize(task_id=task_id, role=role):
        try:
            log_dir.mkdir(parents=True, exist_ok=True)

            # 第一路：文件 sink，保存当前任务、当前角色的日志。
            handler_ids.append(logger.add(
                str(log_dir / f"{role}.log"),
                level="INFO",
                format="{time:YYYY-MM-DD HH:mm:ss} | {level} | "
                       "[{extra[task_id]}][{extra[role]}] {name} - {message}",
                rotation="1 MB",
                encoding="utf-8",
                filter=belongs_to_this_run,
            ))

            # 第二路：函数 sink，尝试把日志中的进度信息转为业务事件。
            handler_ids.append(logger.add(
                forward_progress,
                level="INFO",
                format="{message}",
                filter=belongs_to_this_run,
            ))

            yield
        finally:
            for handler_id in reversed(handler_ids):
                logger.remove(handler_id)


async def demo_agent(task_id: str, role: ROLE_KEY, log_dir: Path) -> None:
    """模拟 Agent 节点：一条普通日志，两条包含进度的日志。"""
    name = "私域" if role == "insight" else "公域"
    with router_log_by_role(role, task_id, log_dir=log_dir):
        logger.info(f"{name}内部调试记录：这一条不推送进度")
        logger.info(f"{name}检索开始", status="searching", progress_pct=10)
        await asyncio.sleep(0)  # 让两个模拟 Agent 交替执行。
        logger.info(f"{name}检索完成", status="searching", progress_pct=20)


class DemoRequest:
    """模拟 SSE 生成器需要的连接状态，不启动 HTTP 服务器。"""

    async def is_disconnected(self) -> bool:
        return False


async def main() -> None:
    # 使用项目真实的 SSE 服务，建立一次进程内的模拟客户端连接。
    stream = ResearchProgressStream()
    stream.register_progress_update()
    connection = stream.stream_research_progress(DemoRequest())

    try:
        await anext(connection)  # 消费 connected 消息，并创建连接队列。

        with TemporaryDirectory(prefix="log-progress-demo-") as folder:
            log_dir = Path(folder)
            await asyncio.gather(
                demo_agent("A123", "insight", log_dir),
                demo_agent("A123", "media", log_dir),
            )

            received = []
            for _ in range(4):
                item = await asyncio.wait_for(anext(connection), timeout=2)
                payload = json.loads(item["data"])
                received.append(payload)
                print("SSE 生成器输出：", json.dumps(payload, ensure_ascii=False))

            actual = sorted(
                (p["data"]["role"], p["data"]["progress_pct"])
                for p in received
            )
            assert actual == [("insight", 10), ("insight", 20), ("media", 10), ("media", 20)]
            assert all(p["event"] == "role_progress" for p in received)
            assert all(p["data"]["task_id"] == "A123" for p in received)
            for role, name, other_name in (
                ("insight", "私域", "公域"),
                ("media", "公域", "私域"),
            ):
                content = (log_dir / f"{role}.log").read_text(encoding="utf-8")
                assert f"{name}内部调试记录" in content
                assert other_name not in content

            print("验证通过：两个角色各上报两次进度，普通日志不转为进度，角色文件分别保存。")
    finally:
        await connection.aclose()
        stream.stop_progress_update()


if __name__ == "__main__":
    asyncio.run(main())
