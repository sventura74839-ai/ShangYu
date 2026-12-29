import asyncio
from typing import Any

from loguru import logger

# 通用报告保存工具，多个Agent共用
from engines.common.reports import save_report
from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.research_graph_state import ResearchGraphState


class ReportPersistenceNode(ResearchNode):
    """将 Agent 独立报告落盘并注册到研究运行。"""

    async def __call__(self, state: ResearchGraphState[Any]) -> dict[str, Any]:
        """
        LangGraph节点入口，报告持久化落盘
        :param state: 研究图状态，需要包含role、final_report
        :return: 空字典，本节点不更新graph状态，只做文件IO副作用
        """
        # 获取角色信息，仅用于日志打印，不参与文件逻辑
        role = state['role']
        role_info = ROLE_INFOS[role]
        logger.info(f"{role_info.agent_name} 开始进行独立报告落盘")
        # 读取上游节点生成完毕的完整markdown报告文本
        final_report = state.get("final_report")
        if not isinstance(final_report, str) or not final_report.strip():
            raise ValueError(f"{role_info.agent_name} 报告正文为空或不是字符串，停止保存")

        self.context.report_progress("saving", f"{role_info.agent_name} 开始保存独立报告", 90)
        # 固定文件名供结果接口读取；磁盘 IO 和重试等待放到线程中，避免阻塞事件循环。
        try:
            md_path = await asyncio.to_thread(
                save_report, self.context.output_dir, "report.md", final_report,
            )
        except OSError:
            logger.exception(f"{role_info.agent_name} 独立报告保存失败，输出目录：{self.context.output_dir}")
            raise

        logger.info(f"{role_info.agent_name} 独立报告落盘完成：{md_path}")
        # 节点约定：无状态变更，返回空字典
        self.context.report_progress("completed", f"{role_info.agent_name} 独立报告保存完成", 100)
        return {}


"""
ReportPersistenceNode 独立单节点测试
mock假报告文本，仅测试文件落盘逻辑
不依赖MySQL、Milvus、LLM大模型调用
"""
from pathlib import Path
from loguru import logger

from engines.common.research_graph_runtime import ResearchRunContext
from engines.contracts.agent_rules import ROLE_KEY


async def test_report_persistence_node_single():
    task_id = "test‑persist‑node‑001"
    role: ROLE_KEY = "insight"
    output_dir = Path(f"./var/reports/{task_id}")
    output_dir.mkdir(parents=True, exist_ok=True)

    # 构造运行上下文，不需要llm_client，本节点不调用大模型
    context = ResearchRunContext(
        task_id=task_id,
        role=role,
        llm_client=None,
        output_dir=str(output_dir),
        progress_callback=None
    )

    # mock模拟上游输出状态，构造假报告
    mock_state = {
        "role": "insight",
        "query": "校园安全事件舆情分析",
        "final_report": """
# 校园安全事件舆情分析报告

## 事件概况
网络平台大量出现校园安全相关讨论。

## 舆论观点
公众关注校园安保投入与学生心理健康。

## 总结
呼吁家庭学校协同保障学生安全。
"""
    }

    # 实例化持久化节点执行
    persist_node = ReportPersistenceNode(context=context)
    out = await persist_node(mock_state)

    # 节点返回空字典，不修改state
    logger.info(f"✅持久化节点执行完成，返回dict={out}")

    print("\n✅独立节点测试完成")
    print("校验清单：")
    print("1.role角色信息仅用于日志打印，不参与文件逻辑")
    print("2.读取state final_report作为待写入内容")
    print("3.输出目录取自self.context.output_dir")
    print("4.调用公共工具save_report完成文件写入")
    print("5.节点返回空字典，不更新LangGraph状态")
    print("6.检查磁盘目录生成对应的md报告文件")


if __name__ == "__main__":
    asyncio.run(test_report_persistence_node_single())
