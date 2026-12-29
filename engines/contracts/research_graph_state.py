"""Insight 与 Media 研究图共享的状态契约。
作用：定义两套Agent通用的LangGraph状态数据结构，使用TypedDict做类型提示。
total=False：渐进式状态，不需要一开始所有字段全部存在，节点运行过程中逐步产生字段。
"""

from typing import Generic, TypeVar
from typing_extensions import NotRequired, TypedDict
from engines.contracts.agent_rules import ROLE_KEY


class SectionState(TypedDict):
    """
    单个章节基础状态结构
    section_key: 章节唯一标识key，例如 background_overview
    title: 报告展示用章节标题
    body: NotRequired[str]
        NotRequired = 该键不是必须存在！
        章节刚初始化的时候没有body；只有章节摘要节点执行完成之后，才会生成body正文。
    """
    section_key: str
    title: str
    body: NotRequired[str]


# 类型变量：约束子类的章节类型必须继承 SectionState
SectionStateT = TypeVar("SectionStateT", bound=SectionState)


class ResearchGraphState(TypedDict, Generic[SectionStateT], total=False):
    """
    研究图全流程共享的运行标识、章节与报告状态。
    Generic[SectionStateT] 泛型：
        InsightAgent、MediaAgent可以各自扩展自己的章节字段，同时复用这套基础state。
    total=False：渐进式状态
        不需要初始化就拥有全部key；各个节点执行过程中，一点点产出各个字段。
        LangGraph节点返回增量字典，自动合并更新状态。

    字段说明：
        task_id: 本次研究任务唯一id
        query: 用户原始查询问题
        role: Agent角色，insight私域 / media公域
        sections: 章节数组，泛型，支持Insight/Media各自扩展章节结构
        cursor: 章节循环游标，标记当前处理到第几个章节，用来控制循环
        final_report: 全部章节处理完成后生成的完整报告文本
    """
    task_id: str
    query: str
    role: ROLE_KEY
    sections: list[SectionStateT]
    cursor: int
    final_report: str