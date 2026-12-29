import json
from typing import Any

from langchain_core.prompts import PromptTemplate
from loguru import logger

from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.section_definitions import (
    SECTION_DEFINITIONS,
    get_section_definitions_for_role,
)
from engines.media_agent.search_plan_schema import MediaSearchPlanOutput
from engines.media_agent.state import MediaAgentState, MediaSectionState
from engines.media_agent.web_search.search_results import SEARCH_TOOL_DESCRIPTIONS
from engines.prompts.media import (
    MEDIA_SEARCH_PLAN_SYSTEM_PROMPT,
    MEDIA_SEARCH_PLAN_USER_PROMPT,
)


class SearchPlanningNode(ResearchNode):
    """为固定 Media 章节生成搜索工具与关键词。"""

    async def __call__(self, state: MediaAgentState) -> dict[str, Any]:
        """
        langgraph的节点实现函数
        :param state:
        :return:
        """
        # 打印日志
        role = state['role']
        role_info = ROLE_INFOS[role]
        research_topic = state['query']
        logger.info(f"开始生成搜索计划，角色：{role_info.agent_name}, 研究主题：{research_topic}")
        self.context.report_progress("planning", f"{role_info.agent_name} 开始规划公域搜索策略", 10)
        # 调用模型进行结构化输出
        plan_output:MediaSearchPlanOutput = await self._generate_search_plan(research_topic)
        logger.info(f"角色：{role_info.agent_name},研究主题：{research_topic},生成的搜索计划：{plan_output}")
        # 把章节信息和对应的搜索工具/关键词结合
        sections:list[MediaSectionState] = [
            {
                "section_key": section_def.key,
                "title": section_def.title,
                "search_tool": plan_item.search_tool,
                "search_keywords": [kw.strip() for kw in plan_item.search_keywords]
            } for section_def,plan_item in zip(SECTION_DEFINITIONS.values(),plan_output.sections)
        ]
        logger.info(f"【{role_info.agent_name}】搜索规划完成，共生成{len(sections)}个章节搜索策略配置")
        # LangGraph规范：只返回发生变更的字段
        self.context.report_progress("planning", f"{role_info.agent_name} 公域搜索策略规划完成", 20)
        return {"sections": sections}


    async def _generate_search_plan(self, research_topic):
        """
        组装Prompt，调用LLM结构化输出接口，返回校验完成的规划Pydantic对象
        :param research_topic: 用户原始研究query
        :return: MediaSearchPlanOutput 强校验后的规划结果
        :raises ValidationError: LLM输出JSON格式/字段不满足约束抛出；上层可捕获做LLM重试
        """
        # 组装给LLM阅读的工具描述；直接复用web_search导出常量，禁止prompt硬编码工具文本
        tool_desc_list:dict[str,str] = [
            {"name":tool_name, "description":desc}
            for tool_name,desc in SEARCH_TOOL_DESCRIPTIONS.items()
        ]

        # 获取media角色5个章节定义的信息(章节key,标题,章节写作描述)
        media_search_defs:list[dict[str,str]] = get_section_definitions_for_role("media")
        # 封装user_prompt
        user_prompt = PromptTemplate.from_template(MEDIA_SEARCH_PLAN_USER_PROMPT).format(
            research_topic=research_topic,
            section_contexts=json.dumps(media_search_defs,ensure_ascii=False,indent=4),
            search_tools=json.dumps(tool_desc_list,ensure_ascii=False,indent=4)
        )

        # 调用模型,进行结构化输出
        structured_result:MediaSearchPlanOutput = await self.context.llm_client.generate_object(
            system_prompt=MEDIA_SEARCH_PLAN_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            object_model=MediaSearchPlanOutput
        )
        return structured_result

"""
SearchPlanningNode 真实LLM集成测试
仅本地手动运行；会消耗LLM token；不加入CI流水线
无硬断言，打印日志人工评审规划结果；统计结构化输出是否成功解析。
注意: .env media的配置文件需要添加模型配置
"""
import asyncio

from engines.common.research_graph_runtime import ResearchRunContext
from engines.common.llm import LLMClient


async def test_search_planning_node_real():
    llm_client = LLMClient.from_role("media")
    ctx = ResearchRunContext(
        task_id="real‑test‑001",
        role="media",
        llm_client=llm_client,
        output_dir="/tmp/test_out",
        progress_callback=None
    )
    node = SearchPlanningNode(ctx)
    # 测试两类query：普通热点 + 历史复盘query
    test_queries = [
        "高考舆情分析",
        "复盘2020年旧校园舆情事件，还原当年传播情况"
    ]
    for query in test_queries:
        print(f"\n==========测试query:{query}==========")
        out = await node({"role":"media","query":query})
        sections = out["sections"]
        print(f"生成章节数量={len(sections)}")
        for idx,sec in enumerate(sections):
            print(f"章节{idx} key={sec['section_key']}, title={sec['title']}, tool={sec['search_tool']}, kw={sec['search_keywords']}")
        # 仅做结构性断言：数量必须等于5（业务硬约束，和LLM选什么工具无关）
        assert len(sections) == 5, "无论LLM规划内容如何，必须产出5个章节"

if __name__ == "__main__":
    asyncio.run(test_search_planning_node_real())