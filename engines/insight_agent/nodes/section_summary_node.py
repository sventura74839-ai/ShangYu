from engines.common.section_summary import BaseSectionSummaryNode
from engines.prompts.insight import (
    INSIGHT_SECTION_SUMMARY_SYSTEM_PROMPT,
)


class SectionSummaryNode(BaseSectionSummaryNode):
    """基于私域证据生成章节正文。"""
    # 只覆盖父类里的配置项，**不用重写__call__执行逻辑**
    system_prompt = INSIGHT_SECTION_SUMMARY_SYSTEM_PROMPT
    max_rendered_evidence = 20


"""
真实集成测试：InsightAgent 5节点完整链路
evidence_retrieval_node
→ evidence_reranking_node
→ section_evidence_routing_node
→ section_preparation_node
→ SectionSummaryNode【业务子类，真实LLM生成章节body】

注意：真实查询MySQL、Milvus，真实请求大模型，消耗token；需要.env配置、库内有测试数据。
"""
import asyncio
from pathlib import Path
from loguru import logger

from engines.common.research_graph_runtime import ResearchRunContext
from engines.insight_agent.nodes.evidence_retrieval_node import EvidenceRetrievalNode
from engines.insight_agent.nodes.evidence_reranking_node import EvidenceRerankingNode
from engines.insight_agent.nodes.section_evidence_routing_node import SectionEvidenceRoutingNode
from engines.insight_agent.nodes.section_preparation_node import SectionPreparationNode
from engines.insight_agent.state import InsightState
from engines.common.llm import LLMClient


async def test_insight_section_summary_real():
    query = "校园安全事件"
    task_id = "test‑insight‑real‑003"
    logger.info(f"🚀真实集成测试 task_id={task_id} query={query}")

    output_dir = Path(f"./var/reports/{task_id}")
    output_dir.mkdir(parents=True, exist_ok=True)

    # 真实运行上下文，生产graph完全一样构造方式
    llm_client = LLMClient.from_role("insight")
    context = ResearchRunContext(
        task_id=task_id,
        role="insight",
        llm_client=llm_client,
        output_dir=str(output_dir),
        progress_callback=None
    )

    state: InsightState = {
        "query": query,
        "role": "insight"
    }

    # Node1 证据检索
    node_retrieve = EvidenceRetrievalNode(context=context)
    out1 = await node_retrieve(state)
    state.update(out1)
    logger.info(f"Node1‑检索：retrieved_records = {len(state['retrieved_records'])}")

    # Node2 重排
    node_rerank = EvidenceRerankingNode(context=context)
    out2 = await node_rerank(state)
    state.update(out2)
    logger.info(f"Node2‑重排：records_by_id = {len(state['records_by_id'])}")

    # Node3 章节路由
    node_routing = SectionEvidenceRoutingNode(context=context)
    out3 = await node_routing(state)
    state.update(out3)

    print("\n" + "="*80)
    print("Node3 章节‑证据ID分配")
    for sec_key, ev_ids in state["section_record_ids"].items():
        print(f"{sec_key:<28} → {len(ev_ids)} 条证据")

    # Node4 章节预处理
    node_prep = SectionPreparationNode(context=context)
    out4 = await node_prep(state)
    state.update(out4)

    print("\n" + "="*80)
    print("Node4 章节预处理结果")
    print("="*80)
    sections = state["sections"]
    section_evidence_records = state["section_evidence_records"]
    total_ev = 0
    for idx, sec in enumerate(sections):
        ev_list = section_evidence_records[idx]
        total_ev += len(ev_list)
        print(f"\n【{sec['section_key']}】{sec['title']}｜证据:{len(ev_list)}条")
        for i, ev in enumerate(ev_list[:2]):
            score = state["rerank_scores"].get(ev.id, 0.0)
            print(f"    [{i+1}] score={score:.3f} id={ev.id}")
        if len(ev_list) > 2:
            print(f"    ...省略 {len(ev_list)-2}")
    print(f"\n分配总证据数：{total_ev}")

    # ========= Node5：使用【业务子类 SectionSummaryNode】真实跑章节摘要 =========
    state["cursor"] = 0
    summary_node = SectionSummaryNode(context=context)

    print("\n" + "="*80)
    print("Node5 开始游标循环生成章节正文（真实LLM调用）")
    print("="*80)

    step = 0
    while True:
        current_cursor = state.get("cursor", 0)
        logger.info(f"-----摘要循环 step={step}, cursor={current_cursor} -----")

        out5 = await summary_node(state)
        state.update(out5)
        next_cursor = state.get("cursor", 0)

        finished_sec = state["sections"][current_cursor]
        body_raw = finished_sec.get("body", "")
        preview = body_raw[:350]

        print(f"\n已处理章节：{finished_sec['section_key']}｜{finished_sec['title']}")
        print(f"body预览:\n{preview}{'…' if len(body_raw)>350 else ''}")

        if next_cursor >= len(state["sections"]):
            logger.info("✅全部章节处理完毕")
            break
        step += 1

    # 输出全部章节最终结果
    print("\n" + "="*80)
    print("📋全部章节最终输出汇总")
    print("="*80)
    for sec in state["sections"]:
        print(f"\n## {sec['section_key']}｜{sec['title']}")
        body = sec.get("body", ">>>无正文<<<")
        print(body)

    print("\n✅真实集成测试完成")
    print("校验清单：")
    print("1.使用子类 SectionSummaryNode，继承BaseSectionSummaryNode全部游标逻辑，带入insight专属prompt、max_rendered_evidence=20")
    print("2.无证据章节不会调用LLM，填充 fallback_body")
    print("3.cursor自动 +=1，全部章节走完退出循环")
    print("4.每个section['body']为真实大模型返回markdown")


if __name__ == "__main__":
    asyncio.run(test_insight_section_summary_real())