"""
engines/host_agent/section_ready_listener.py
HostAgent 事件入口监听器 SectionReadyListener

模块定位
Host模块唯一外部事件入口；订阅全局事件总线的 SECTION_READY 事件；
接收上游Insight/Media Agent章节产出完成通知；通过异步队列解耦事件总线回调阻塞；
维护每个task_id独立HostState内存快照，驱动LangGraph Host图执行；
Graph执行完成之后，取出本次调用产出的discussion_events，打印消息摘要日志，批量发布HOST_DISCUSSION_MESSAGE讨论事件到事件总线。

===== 实现约定 =====
1. 每条事件独立处理；异常记录完整日志并发布失败状态，不中断后续事件。
   失败时仍发布已生成的Agent摘要，不把失败通知当作完成裁决。

2. __init__支持注入研判器，测试可以使用模拟实现而不调用真实模型。

3. 快照回写不是直接保存完整updated_state，而是手动重建字典，仅保留task_id / section_pair_store / judgements；
   discussion_events、section_judgement 瞬时字段不会写入_host_states；设计意图：瞬时产物不需要跨事件持久；需要理解这个快照裁剪逻辑。

4. 图在状态副本上运行，成功后才提交快照；失败不会污染章节配对和已完成标记。
   全部章节研判完成后，由Host图的save_judgements节点写入judgements.json。

5. start创建队列并启动一个消费者；stop解除订阅并取消消费者。

===== 重跑业务边界 =====
同一个task重复收到同一个section_key的SECTION_READY：
1. SectionPairStore.store_output会覆盖旧的Agent章节body；
2. 如果该章节已经完成Host研判（store内部judged标记），不会自动重跑LLM；
3. 如需支持单章节重跑Host研判：需要额外提供运维接口，手动清除该章节judged标记；本类不做自动重置。

===== 数据流 =====
SECTION_READY事件总线回调 → _enqueue_event 入asyncio队列 → _process_events后台协程消费
→ 读取/初始化task HostState快照 → 组装invocation_state → graph.ainvoke()执行Host图
→ 拿到updated_state完整快照
→ 1）手动裁剪快照，只保存task_id、section_pair_store、judgements，回写_host_states[task_id]
→ 2）取出discussion_events，打印消息摘要并发布HOST_DISCUSSION_MESSAGE
→ 异常时丢弃工作副本，发布失败状态，继续消费下一条事件

===== 上下游交互 =====
输入：common/events.py 事件总线 SECTION_READY（payload为dict，非Pydantic实例）
内部依赖：
    host_agent/graph.py build_graph：构建编译后的LangGraph实例
    host_agent/section_judge.py HostSectionJudge：默认LLM研判器，也可以从构造函数注入
    host_agent/state.py HostState：快照TypedDict
    host_agent/section_pair_store.py SectionPairStore：每个task快照内独立存储实例
输出：common/events.py publish_host_discussion_message，发布HOST_DISCUSSION_MESSAGE事件

===== 生命周期 =====
start()：初始化队列、订阅SECTION_READY、提交后台消费协程
stop()：取消事件订阅、取消消费协程、清空全部task内存快照
"""
import asyncio
from copy import deepcopy
from typing import Any

from loguru import logger

from engines.common.events import (
    EventType,
    HostDiscussionMessageEvent,
    publish_host_discussion_message,
    subscribe,
    unsubscribe
)
from engines.common.research_tasks import research_task_manager
from engines.contracts.agent_rules import role_display_name
from engines.host_agent.graph import build_graph
from engines.host_agent.discussion_events import build_agent_discussion_event
from engines.host_agent.models import AgentSectionOutput
from engines.host_agent.section_judge import HostSectionJudge
from engines.host_agent.section_pair_store import SectionPairStore
from engines.host_agent.state import HostState


class SectionReadyListener:
    """串行消费章节就绪事件并驱动 Host LangGraph"""

    def __init__(self, judge: HostSectionJudge | None = None) -> None:
        """创建监听器；允许注入模拟研判器进行本地测试。"""
        self._graph = build_graph(judge if judge is not None else HostSectionJudge())
        # task维度内存快照仓库
        # key: task_id；value：裁剪之后的HostState快照，仅保留task_id、section_pair_store、judgements
        self._host_states: dict[str, HostState] = {}
        self._event_queue: asyncio.Queue[dict[str, Any]] | None = None
        self._consumer_task: asyncio.Task | None = None

    def start(self) -> None:
        """
        订阅章节就绪事件并启动消费任务
        执行步骤：
        1. 实例化异步事件队列；
        2. 向事件总线订阅SECTION_READY，绑定回调_enqueue_event；
        3. 将后台消费协程提交全局任务管理器执行；
        4. 打印启动日志。
        """
        if self._consumer_task is not None and not self._consumer_task.done():
            return
        self._event_queue = asyncio.Queue()
        subscribe(EventType.SECTION_READY, self._enqueue_event)
        self._consumer_task = research_task_manager.submit_task(self._process_events())
        logger.info("SectionReadyListener: 已启动 Host 章节研判")

    def stop(self) -> None:
        """
        取消事件订阅并释放运行状态

        执行步骤：
        1. 取消SECTION_READY事件总线订阅；后续新事件不会再进入回调；
        2. 请求取消后台消费协程；
        3. 清空全部task内存快照字典，释放内存；
        """
        unsubscribe(self._enqueue_event)
        if self._consumer_task is not None:
            self._consumer_task.cancel()
        self._event_queue = None
        self._host_states.clear()
        logger.info("SectionReadyListener: 已停止")

    def _enqueue_event(
            self,
            _event_type: EventType,
            event_payload: dict[str, Any],
    ) -> None:
        """
        将章节就绪事件加入串行消费队列

        事件总线同步回调入口；**只做入队，禁止await、禁止LLM、禁止IO、禁止执行业务逻辑**。
        put_nowait 同步入队，不会阻塞事件总线回调。
        只有start()初始化队列后才入队；停止后到达的通知不再处理。

        :param _event_type: 事件枚举，固定EventType.SECTION_READY
        :param event_payload: 事件总线model_dump后的原始dict载荷，非Pydantic对象
        """
        if self._event_queue is not None:
            self._event_queue.put_nowait(event_payload)

    async def _process_events(self) -> None:
        """
        持续消费章节就绪事件并发布 Host 讨论事件

        业务主循环：死循环从队列阻塞获取SECTION_READY事件payload；
        每一条payload触发一次完整Host Graph调用。

        快照裁剪逻辑：
        graph.ainvoke返回完整updated_state，里面包含本次瞬时字段discussion_events、section_judgement；
        但是回写_host_states的时候，**手动重建字典，只持久保存task_id、section_pair_store、judgements**；
        瞬时产物discussion_events、section_judgement不会跨事件保存在内存快照；
        设计意图：discussion_events是本次调用对外输出事件，不需要留存；section_judgement是generate→apply节点瞬时传递，apply节点已经置None，不需要持久。
        """
        queue = self._event_queue
        if queue is None:
            return
        while True:
            event_payload = await queue.get()
            try:
                await self._process_event(event_payload)
            except Exception:
                # CancelledError不属于Exception，应用关闭时仍能正常取消消费者。
                logger.exception(
                    "Host章节处理失败 task_id={} section_key={} source={}，继续处理后续事件",
                    event_payload.get("task_id"),
                    event_payload.get("section_key"),
                    event_payload.get("source"),
                )
                try:
                    self._publish_failure(event_payload)
                except Exception:
                    logger.exception("Host失败通知发布失败，继续处理后续事件")
            finally:
                queue.task_done()

    async def _process_event(self, event_payload: dict[str, Any]) -> None:
        """在副本上执行单条事件，成功后才提交快照和讨论结果。"""
        task_id = event_payload["task_id"]
        host_state = self._host_states.get(task_id)
        if host_state is None:
            host_state = {
                "task_id": task_id,
                "section_pair_store": SectionPairStore(),
                "judgements": [],
            }
            self._host_states[task_id] = host_state

        # 配对存储会在图内原地修改，必须复制，防止失败章节影响后续章节。
        invocation_state: HostState = {
            **deepcopy(host_state),
            "event_payload": event_payload,
        }
        updated_state: HostState = await self._graph.ainvoke(invocation_state)
        self._host_states[task_id] = {
            "task_id": task_id,
            "section_pair_store": updated_state["section_pair_store"],
            "judgements": updated_state["judgements"],
        }
        for discussion_event in updated_state["discussion_events"]:
            logger.info(
                f"【{role_display_name('host')}】发送讨论事件 "
                f"来源={role_display_name(discussion_event.source):<12} "
                f"章节={discussion_event.section_key:<10} "
                f"内容={discussion_event.content[:20]}..."
            )
            publish_host_discussion_message(discussion_event)

    def _publish_failure(self, event_payload: dict[str, Any]) -> None:
        """保留已生成的Agent摘要，并明确通知该章节研判未完成。"""
        output = AgentSectionOutput.from_section_ready_event(event_payload)
        publish_host_discussion_message(
            build_agent_discussion_event(event_payload["task_id"], output)
        )
        publish_host_discussion_message(HostDiscussionMessageEvent(
            task_id=event_payload["task_id"],
            source="host",
            section_key=output.section_key,
            content="该章节研判失败，尚未完成。请稍后重新发起研究。",
            status="error",
        ))
