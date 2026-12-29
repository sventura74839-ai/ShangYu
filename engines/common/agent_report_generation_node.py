import json
from typing import Any

from langchain_core.prompts import PromptTemplate
from loguru import logger

from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.research_graph_state import ResearchGraphState
from engines.prompts.report import AGENT_REPORT_GENERATION_SYSTEM_PROMPT, AGENT_REPORT_GENERATION_USER_PROMPT

class AgentReportGenerationNode(ResearchNode):
    """将 Agent 的章节正文整合为独立研究报告。"""

    async def __call__(self, state: ResearchGraphState[Any]) -> dict[str, Any]:
        """
        LangGraph节点入口
        :param state: 研究图状态，包含role、query、sections
        :return: 增量state字典，写入final_report
        """
        # 获取当前执行角色，角色信息仅用于日志输出，不送入大模型
        role = state['role']
        role_info = ROLE_INFOS[role]
        logger.info(f"{role_info.agent_name} 开始将章节正文整合为独立研究报告")
        self.context.report_progress("generating", f"{role_info.agent_name} 开始生成独立报告", 70)
        # 读取业务输入：研究话题、已经全部生成完成的章节列表
        query = state["query"]
        sections = state["sections"]
        logger.info(f"开始生成独立报告,舆论话题: {query},待整合章节数: {len(sections)}")

        # 只提取title、body，丢弃section_key、原始证据、分数，减少token消耗
        # ensure_ascii=False：中文不转义为\uXXXX
        report_context = json.dumps(
            [{"title": section["title"], "body": section["body"]} for section in sections],
            ensure_ascii=False,
        )

        # 调用内部方法，使用LLM整合完整报告
        report = await self._generate_report(report_context, query)
        logger.info(f"{role_info.agent_name} 章节正文整合为独立研究报告完成")
        self.context.report_progress("generating", f"{role_info.agent_name} 独立报告生成完成", 80)
        # LangGraph约定：只返回需要更新的字段，框架自动合并到state
        return {"final_report": report}

    async def _generate_report(self, report_context: str, query: str) -> str:
        """
        组装Prompt并调用LLM生成报告
        :param report_context: json序列化后的章节标题+正文上下文
        :param query: 用户原始研究话题
        :return: LLM返回原始markdown报告文本
        """
        # 加载用户提示词模板
        prompt_template = PromptTemplate.from_template(template=AGENT_REPORT_GENERATION_USER_PROMPT)

        # 填充模板变量：研究主题、章节上下文
        user_prompt = prompt_template.format(
            research_topic=query,
            report_context=report_context,
        )

        # 调用LLM客户端，传入系统提示词+用户提示词
        raw_text = await self.context.llm_client.generate_text(
            system_prompt=AGENT_REPORT_GENERATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )
        # 直接返回原始结果，不做markdown清洗；异常直接向上抛出不捕获
        return raw_text


"""
AgentReportGenerationNode 独立单元集成测试
只测试【报告汇总节点】，手动构造模拟sections假数据
不依赖：MySQL、Milvus、前面检索/重排/路由节点
真实调用LLM，消耗token
"""
import asyncio
from pathlib import Path
from loguru import logger

from engines.common.research_graph_runtime import ResearchRunContext
from engines.contracts.agent_rules import ROLE_KEY
from engines.common.llm import LLMClient


async def test_agent_report_generation_node_single():
    task_id = "test‑report‑node‑001"
    role: ROLE_KEY = "insight"
    output_dir = Path(f"./var/reports/{task_id}")
    output_dir.mkdir(parents=True, exist_ok=True)

    # 真实context，和生产一致
    llm_client = LLMClient.from_role(role)
    context = ResearchRunContext(
        task_id=task_id,
        role=role,
        llm_client=llm_client,
        output_dir=str(output_dir),
        progress_callback=None
    )

    # ✅模拟上游输出：手动构造假章节数据，不需要前面节点
    mock_state = {
        "role": "insight",
        "query": "校园安全事件舆情分析",
        "sections": [
            {
                "title": "事件概况",
                "body": "近期网络出现多条校园安全相关讨论，网友主要讨论校园门禁、学生心理安全两大方向。"
            },
            {
                "title": "舆论观点分布",
                "body": "一部分网友认为学校应当加强安保投入；另一部分网友呼吁重视学生心理健康疏导。"
            },
            {
                "title": "舆情总结",
                "body": "校园安全话题热度较高，公众期待学校与家庭共同做好防护工作。"
            }
        ]
    }

    # 实例化报告节点
    report_node = AgentReportGenerationNode(context=context)
    out = await report_node(mock_state)
    mock_state.update(out)

    final_report = mock_state.get("final_report", "")
    logger.info(f"✅报告节点执行完成，报告总字符：{len(final_report)}")

    print("\n" + "="*80)
    print("📄生成完整报告")
    print("="*80)
    print(final_report)

    # 输出到文件方便查看
    report_file = output_dir / "single_node_report.md"
    report_file.write_text(final_report, encoding="utf‑8")
    logger.info(f"报告输出路径：{report_file.resolve()}")

    print("\n✅独立节点测试完成")
    print("校验清单：")
    print("1.手动构造mock sections假数据，不依赖检索、向量库")
    print("2.仅title、body被序列化送入prompt，无其他多余字段")
    print("3.role仅打印日志，不参与LLM输入")
    print("4.state产出final_report字段")
    print("5.异常直接上抛，无兜底逻辑")


if __name__ == "__main__":
    asyncio.run(test_agent_report_generation_node_single())