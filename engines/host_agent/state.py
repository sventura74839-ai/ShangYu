# engines/host_agent/state.py
"""
流转范围：仅host_agent包内部：section_ready_listener ↔ graph ↔ nodes；
不经过事件总线；不直接写磁盘。
"""
from typing import Any, TypedDict

from engines.common.events import HostDiscussionMessageEvent
from engines.contracts.judgement import SectionJudgement
from engines.host_agent.section_pair_store import SectionPairStore #此处后补


class HostState(TypedDict, total=False):
    """Host LangGraph单次调用State；快照模式"""
    task_id: str
    # 本次触发Graph执行的原始SECTION_READY事件载荷，事件总线回调拿到的dict
    event_payload: dict[str, Any]
    # 快照内的配对存储实例；本次Graph全部配对、就绪判断都操作该store
    section_pair_store: SectionPairStore
    # 已经完成的结构化裁决缓存；类型是公共契约SectionJudgement对象列表
    judgements: list[SectionJudgement]
    # 本次Graph调用新产出的全部讨论事件对象；Graph结束，监听器取出批量publish总线
    discussion_events: list[HostDiscussionMessageEvent]
    # 本次generate节点生成的单条裁决；瞬时字段；仅本次调用generate→apply节点之间传递
    section_judgement: SectionJudgement | None