from typing import Any

from engines.common.section_summary import BaseSectionSummaryNode
from engines.prompts.media import MEDIA_SECTION_SUMMARY_SYSTEM_PROMPT

FALLBACK_BODY = "【数据缺口】该章节未在可用数据源中检索到相关内容,本章节暂无分析结论。"


class SectionSummaryNode(BaseSectionSummaryNode):
    """公域章节摘要节点:基于全局证据撰写章节分析并发布就绪事件。"""

    system_prompt = MEDIA_SECTION_SUMMARY_SYSTEM_PROMPT
    fallback_body = FALLBACK_BODY
    max_rendered_evidence: int = 8 
    
    def _retrieval_text(self, state: dict[str, Any], cursor: int) -> str:
        """返回当前章节的实际检索请求。"""
        return state["section_queries"][cursor]




# tests/media_agent/integration/test_summary_real_pipeline.py
"""
完整端到端真实集成测试：
SearchPlanningNode(真实LLM) → SearchNode(真实Anspire搜索) → SectionSummaryNode(真实LLM摘要)
⚠️⚠️⚠️
1. 仅本地手动执行；禁止加入CI流水线；
   消耗资源：LLM token（规划节点 + 摘要节点） + Anspire网页搜索配额；
2. 完全复刻生产Graph数据流；**不手写硬编码sections、不写死section_key**；上游节点真实输出原样向下传递；
3. 测试两个场景：
   场景A：普通新近热点舆情，大部分章节可以召回有效网页证据，走正常LLM摘要分支；
   场景B：刻意构造部分章节几乎无公域网页结果的query，触发部分章节空证据fallback缺口分支；验证跳过LLM，输出固定缺口文案。
4. 断言策略：
   ✅自动化结构性断言：数组长度、cursor完整走完0‑5、空证据章节body等于fallback_body；
   ❌禁止正文文本内容硬断言；LLM输出具备随机性，人工阅读日志评审摘要质量。
5. 人工评审检查点：
   ①钩子_retrieval_text是否成功把section_queries【本章实际搜索记录】注入摘要Prompt；
   ②max_rendered_evidence=8是否生效，送入LLM的证据最多8条；
   ③空证据章节是否跳过LLM调用，直接填充数据缺口文案；
   ④cursor游标从0走到5，完整跑完5轮节点循环；
   ⑤每个章节body正确填充；
   ⑥摘要内容是否结合证据，无幻觉编造。
"""
import asyncio
from typing import Any

from engines.common.llm import LLMClient
from engines.common.research_graph_runtime import ResearchRunContext
from engines.media_agent.nodes.search_planning_node import SearchPlanningNode
from engines.media_agent.nodes.section_search_node import SearchNode


async def run_full_real_pipeline(scene_name: str, query: str):
    """
    执行完整三段式真实链路：Planning → Search → Summary（完整模拟Graph循环调用摘要节点）
    > 注意：真实Graph是LangGraph驱动循环；本测试代码手动模拟cursor循环调用SectionSummaryNode，和graph行为保持一致。
    """
    print("\n" + "=" * 100)
    print(f"完整真实端到端测试｜场景：{scene_name}｜用户query：{query}")
    print("=" * 100)

    task_id = f"full‑summary‑real‑{scene_name}"
    llm_client = LLMClient.from_role("media")
    ctx = ResearchRunContext(
        task_id=task_id,
        role="media",
        llm_client=llm_client,
        output_dir="/tmp/media_full_real_test",
        progress_callback=None
    )

    # ========= Step1：真实执行 SearchPlanningNode 搜索规划节点 =========
    plan_node = SearchPlanningNode(ctx)
    plan_in: dict[str, Any] = {"role": "media", "query": query}
    plan_out = await plan_node(plan_in)
    sections = plan_out["sections"]
    assert len(sections) == 5, f"规划节点必须输出5个章节，实际{len(sections)}"
    print("\n【Step1 SearchPlanningNode完成】LLM规划结果：")
    for idx, sec in enumerate(sections):
        print(f"\t章节{idx} key={sec['section_key']}｜title={sec['title']}｜tool={sec['search_tool']}｜kw={sec['search_keywords']}")

    # ========= Step2：真实执行 SearchNode 检索节点 =========
    search_node = SearchNode(ctx)
    search_in: dict[str, Any] = {
        "query": query,
        "sections": sections,
        "role":"media"
    }
    search_out = await search_node(search_in)
    section_evidence_records = search_out["section_evidence_records"]
    section_queries = search_out["section_queries"]

    # SearchNode结构性断言（复用前面联合测试）
    assert len(section_evidence_records) == 5
    assert len(section_queries) == 5
    print("\n【Step2 SearchNode完成】各章节召回证据数量统计：")
    for idx in range(5):
        ev_count = len(section_evidence_records[idx])
        print(f"\t章节{idx}｜证据条数={ev_count}")

    # ========= Step3：手动模拟LangGraph游标循环，反复调用SectionSummaryNode =========
    summary_node = SectionSummaryNode(ctx)
    # 组装摘要节点初始state；cursor初始=0；把上游全部产出灌入state
    summary_state: dict[str, Any] = {
        "cursor": 0,
        "sections": sections,
        "section_evidence_records": section_evidence_records,
        "section_queries": section_queries,
        "query": query,
        "role": "media"
    }

    print("\n========== Step3 开始循环执行SectionSummaryNode，模拟LangGraph条件边循环 ==========")
    # 记录每一轮是否触发fallback分支；用于后续校验
    fallback_chapter_indexes: list[int] = []
    normal_llm_chapter_indexes: list[int] = []

    while summary_state["cursor"] < 5:
        current_cursor = summary_state["cursor"]
        print(f"\n----- 本轮处理cursor={current_cursor} -----")
        # 执行一轮摘要节点（只处理当前cursor对应单章节）
        node_in = summary_state
        node_out = await summary_node(node_in)
        # LangGraph行为：增量合并返回字段，更新state
        summary_state.update(node_out)

        # 获取本轮处理完成后的章节
        processed_sec = summary_state["sections"][current_cursor]
        body = processed_sec["body"]
        ev_list = summary_state["section_evidence_records"][current_cursor]

        if body == summary_node.fallback_body:
            fallback_chapter_indexes.append(current_cursor)
            print(f"\t章节{current_cursor}触发【空证据fallback分支】，跳过LLM，输出数据缺口文案")
            assert len(ev_list) == 0, f"cursor={current_cursor}触发fallback，但证据列表不为0，业务逻辑异常！"
        else:
            normal_llm_chapter_indexes.append(current_cursor)
            print(f"\t章节{current_cursor}【正常LLM摘要分支】生成正文完成；body预览：{body[:200]}...")

        print(f"\t本轮结束后cursor变为：{summary_state['cursor']}")

    # -------- 循环全部结束；结构性全局断言 --------
    assert summary_state["cursor"] == 5, f"全部5章处理完成后cursor必须等于5，实际={summary_state['cursor']}"
    assert len(summary_state["sections"]) == 5

    print("\nSectionSummaryNode完整循环执行完毕！")
    print(f"统计：触发fallback缺口章节下标 = {fallback_chapter_indexes}")
    print(f"统计：正常调用LLM生成摘要章节下标 = {normal_llm_chapter_indexes}")
    print("\n==================== 全部章节完整输出预览（人工评审） ====================")
    for idx, sec in enumerate(summary_state["sections"]):
        print(f"\n----------章节[{idx}] key={sec['section_key']}｜{sec['title']} ----------")
        print(f"body完整内容：\n{sec['body']}")
        print(f"本章原始搜索记录（section_queries）：\n{section_queries[idx]}")


async def test_scene_a_normal_hot_event():
    """场景A：普通新近热点舆情；预期大部分章节拿到网页证据，走正常LLM摘要；个别章节可能空触发fallback"""
    await run_full_real_pipeline(
        scene_name="sceneA‑普通热点舆情",
        query="近期校园食品安全舆情事件分析"
    )


async def test_scene_b_part_empty_evidence():
    """
    场景B：刻意选择公域网页公开信息极少的小众事件；
    预期：部分章节检索返回0证据，触发fallback数据缺口分支，跳过LLM；
    用来验证空证据分支链路完整性。
    """
    await run_full_real_pipeline(
        scene_name="sceneB‑小众事件部分章节无公域证据",
        query="分析某极小范围内部线下小众活动的网络舆情"
    )


async def main():
    await test_scene_a_normal_hot_event()
    await test_scene_b_part_empty_evidence()
    print("\n全部完整端到端真实集成测试执行完毕，请人工评审上面日志的Prompt、摘要正文、fallback分支是否符合预期！")


if __name__ == "__main__":
    asyncio.run(main())
