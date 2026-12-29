"""研究 Agent 图的共享上下文、节点基类与执行辅助。
职责：
1. 定义进度回调数据载体 ProgressUpdate、回调类型 ProgressCallback
2. ResearchRunContext：单次研究运行上下文，存放所有运行时依赖资源（不可序列化，禁止放入LangGraph State）
3. ResearchNode：所有业务节点抽象基类，统一节点构造、调用签名规范
4. handle_research_graph：统一图执行入口，构造最小初始state，对外复用
5. route_after_section_summary + SECTION_SUMMARY_LOOP_MAPPING：公共章节循环路由，Insight/Media两套Agent直接复用
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from engines.common.llm import LLMClient
from engines.contracts.agent_rules import ROLE_KEY


@dataclass(slots=True)
class ProgressUpdate:
    """
    节点进度更新载荷【数据载体】
    作用：节点调用report_progress()向上层业务推送进度时，封装状态、提示消息、进度百分比
    """
    status: str          # 状态标记，例如 "starting" / "finished"
    message: str         # 人类可读进度提示文本
    progress_pct: int    # 进度百分比 0‑100


ProgressCallback = Callable[[ProgressUpdate], None]
"""
进度回调函数类型别名
上层业务传入一个回调函数；节点内部 report_progress 会调用该回调，把ProgressUpdate传递出去
用途：前端页面、日志可以拿到Agent实时执行进度
"""


@dataclass(slots=True)
class ResearchRunContext:
    """
    单次 Insight/Media 研究运行所需的共享依赖与元数据。
    重要：本类存放**运行时资源，不可序列化，绝对不能存入LangGraph State！**
    包含：任务标识、角色、LLM客户端、报告输出目录、上层进度回调
    使用方式：构建Graph实例化各个节点时，通过构造函数注入给每一个节点；节点内部 self.context 访问资源
    """
    task_id: str                      # 当前研究任务唯一ID
    role: ROLE_KEY                     # Agent角色: insight / media
    llm_client: LLMClient             # LLM客户端实例（不可序列化！）
    output_dir: str                   # 报告输出本地目录路径
    progress_callback: ProgressCallback | None # 上层传入的进度回调函数，可以为None

    def report_progress(self, status: str, message: str, pct: int) -> None:
        """存在回调时上报当前节点执行进度。
        如果外部传入了进度回调，则封装ProgressUpdate对象，触发回调通知上层业务
        """
        if self.progress_callback:
            self.progress_callback(ProgressUpdate(status, message, pct))

# 继承 ABC（Abstract Base Class 抽象基类）
class ResearchNode(ABC):
    """
    研究 Agent 图节点抽象基类。
    所有LangGraph业务节点（检索/重排/路由/摘要/报告生成/持久化）必须继承该基类
    强制规范：
    1. __init__ 接收 ResearchRunContext 运行上下文，保存 self.context
    2. 子类必须实现 async __call__(state) 抽象方法，这是LangGraph调用节点的入口
    3. __call__ 返回值：**只返回变更字段的增量字典，不要返回完整state对象，LangGraph自动做增量合并**
    """
    def __init__(self, context: ResearchRunContext) -> None:
        """
        :param context: 单次研究运行上下文（工具包），注入节点实例
        """
        self.context = context

    @abstractmethod
    async def __call__(self, state: dict[str, Any]) -> dict[str, Any]:
        """
        节点执行入口。
        :param state: LangGraph流转的状态字典（传送带，业务数据）
        :return: dict，仅返回发生变更的字段，增量更新graph state

        LangGraph本身支持两种写法：
            方案A：普通async函数 async def node_func(state, ctx): ...
            方案B：可调用类实例（实现 __call__），本项目选用该方案

        痛点：如果用普通函数实现节点，会遇到几个现实工程问题：
        1.【依赖传入麻烦】每个节点都要用到 ResearchRunContext（llm_client、output_dir、progress_callback）
           - 普通函数：构建graph时要用lambda闭包捕获context：lambda s: my_func(s, context)
           - 闭包坑：循环构建节点、多次实例graph的时候，很容易出现闭包变量捕获延迟绑定bug，拿错context对象。
           - 类方案：实例化节点的时候 __init__(context) 直接注入依赖，实例保存self.context，没有闭包陷阱。
        2.【多套Agent复用，统一约束】
           本项目后面要做 Insight(私域)、Media(公域)两套Agent。
           抽象基类ResearchNode可以用 @abstractmethod 强制子类必须实现 __call__，编译/编码阶段就校验签名。
           普通函数没有语法层面强制约束，人写错参数、返回值只能运行时才报错。
        3.【节点可以拥有自己的实例成员变量】
        部分节点需要缓存自己内部对象：比如检索节点内部持有RetrievalService实例。
           - 函数实现：每次执行节点都要重复new对象，或者用全局变量（全局变量线程不安全，多任务并发会乱）
           - 类实例：__init__阶段一次性初始化service，保存为self.xxx；同一个节点实例复用内部对象，并发安全。
        4.【语义更贴合真实业务节点】
        每一个节点是一个独立处理单元，有自己的依赖、配置、内部资源；用类表达“处理单元”语义更自然。
        """
        ...


async def handle_research_graph(
        context: ResearchRunContext,
        graph: Any,
        query: str,
):
    """
    以统一初始状态执行研究 Agent 的 LangGraph。
    Insight、Media两套Agent共用该执行函数，消除重复代码
    - 只构造最小初始state：task_id / query / role
    - 其余全部业务字段，在各个节点运行过程中逐步产出
    :param context: 运行上下文工具包
    :param graph: 已经编译完成的langgraph图对象
    :param query: 用户原始查询问题
    """
    initial_state = {"task_id": context.task_id, "query": query, "role": context.role}
    await graph.ainvoke(initial_state)


def route_after_section_summary(state: Mapping[str, Any]) -> str:
    """
    按游标判断继续下一章节摘要或全部完成。
    公共同步路由函数，**不是业务节点**，两套Agent直接复用
    逻辑：读取state中的cursor游标与sections章节列表
        cursor < len(sections) → 返回 "next_section"：继续循环，写下一个章节
        cursor >= len(sections) → 返回 "all_done"：全部章节完成，退出循环进入报告生成
    :param state: graph状态字典，读取cursor、sections字段
    :return: 字符串key，匹配SECTION_SUMMARY_LOOP_MAPPING映射表
    """
    cursor = state.get("cursor", 0)
    sections = state.get("sections")
    return "next_section" if cursor < len(sections) else "all_done"


SECTION_SUMMARY_LOOP_MAPPING = {
    "next_section": "summarize_sections",
    "all_done": "generate_agent_report",
}
"""
条件边映射字典，配合 route_after_section_summary 使用
key：路由函数返回的字符串
value：目标节点名称
- next_section → 回到 summarize_sections 继续写章节（循环）
- all_done → 跳转到 generate_agent_report 生成总报告
"""
