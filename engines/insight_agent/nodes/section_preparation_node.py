from typing import Any, Mapping

from loguru import logger

from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.evidence import EvidenceRecord
from engines.contracts.research_graph_state import SectionState
from engines.contracts.section_definitions import SECTION_DEFINITIONS
from engines.insight_agent.state import InsightState





class SectionPreparationNode(ResearchNode):
    """
       章节预处理节点：初始化固定章节元数据，并为每个章节筛选、排序、截断证据。

       输入state依赖字段：
           records_by_id: dict[str, EvidenceRecord]
               全部证据ID -> 完整证据对象
           section_record_ids: dict[str, list[str]]
               上一步路由节点输出：章节key → 证据id列表
           rerank_scores: dict[str, float]
               证据id → 融合重排分数，分数越高优先级越高

       输出增量（两个列表严格下标一一对应）：
           sections: list[SectionState]
               每一章的元数据：section_key、title中文标题
           section_evidence_records: list[list[EvidenceRecord]]
               下标和sections一一对应；每个章节最多保留20条证据，按融合分数降序
   """

    async def __call__(
        self,
        state: InsightState,
    ) -> dict[str, Any]:
        """生成固定章节状态及供摘要节点消费的章节证据列表。"""
        role = state['role']
        role_info = ROLE_INFOS[role]
        logger.info(f"{role_info.agent_name} 开始初始化固定章节并为各章节选择、排序和截取证据。")
        self.context.report_progress("planning", f"{role_info.agent_name} 开始固定章节与证据准备", 30)
        # 从Graph状态取出上游输出
        records_by_id: Mapping[str, EvidenceRecord] = state["records_by_id"]
        section_record_ids: Mapping[str, list[str]] = state["section_record_ids"]
        rerank_scores: Mapping[str, float] = state["rerank_scores"]

        sections: list[SectionState] = []
        section_evidence_records: list[list[EvidenceRecord]] = []

        # 遍历全局定义全部章节；循环顺序 = 报告最终输出章节顺序
        for definition in SECTION_DEFINITIONS.values():
            # 组装章节基础元数据 key + 中文标题
            sections.append(
                {
                    "section_key": definition.key,
                    "title": definition.title,
                }
            )
            # 获取章节证据对象，按分数降序，最多取20条
            chapter_records:list[EvidenceRecord] = _select_section_records(
                definition.key,
                records_by_id,
                section_record_ids,
                rerank_scores,
            )[:20] # 最多保留20条
            section_evidence_records.append(chapter_records)
        logger.info(
            f"{role_info.agent_name} 初始化章节完成，总章节数:{len(sections)}，"
            f"各章节证据数量：{[len(x) for x in section_evidence_records]}"
        )
        self.context.report_progress("planning", f"{role_info.agent_name} 固定章节与证据准备完成", 40)
        return {
            "sections": sections,
            "section_evidence_records": section_evidence_records,
        }

def _select_section_records(section_key, records_by_id, section_record_ids, rerank_scores)->list[EvidenceRecord]:
    """
    按章节键筛选证据，将id还原为完整EvidenceRecord对象，按融合重排分数降序排列。

    :param section_key: 章节唯一key，如 background_overview
    :param records_by_id: 证据id ->完整证据对象 全量映射
    :param section_record_ids: 章节 → 证据id列表（上一步路由输出）
    :param rerank_scores: 证据id →融合排序分数，分数越高越靠前
    """
    record_id_list:list[str] = section_record_ids.get(section_key, [])
    # id还原完整证据对象
    matched_records:list[EvidenceRecord] = [
        records_by_id[record_id]  for record_id in record_id_list
    ]
    # 进行排序
    return sorted(
        matched_records,
        key = lambda record: rerank_scores.get(record.id, 0.0),
        reverse = True
    )


"""
完整4节点集成测试，对齐项目真实节点签名
evidence_retrieval_node → evidence_reranking_node → section_evidence_routing → section_preparation_node
"""
import asyncio
import dataclasses
from loguru import logger

from engines.insight_agent.nodes.evidence_retrieval_node import EvidenceRetrievalNode
from engines.insight_agent.nodes.evidence_reranking_node import EvidenceRerankingNode
from engines.insight_agent.nodes.section_evidence_routing_node import SectionEvidenceRoutingNode
from engines.insight_agent.state import InsightState


async def test_full_4node_chain():
    query = "校园安全事件"
    logger.info(f"🚀4节点完整链路测试 query={query}")

    # graph初始state，和你单测的输入保持一致
    state: InsightState = {
        "query": query,
        "role": "insight"
    }

    # ========= Node1 EvidenceRetrievalNode（和你单测一模一样） =========
    retrieve_node = EvidenceRetrievalNode(context=None)
    out1 = await retrieve_node(state)
    state.update(out1)
    logger.info(f"Node1 检索完成，retrieved_records={len(state['retrieved_records'])}条")

    # ========= Node2 EvidenceRerankingNode 重排节点 =========
    rerank_node = EvidenceRerankingNode(context=None)
    out2 = await rerank_node(state)
    state.update(out2)
    logger.info(f"Node2 重排完成 records_by_id={len(state['records_by_id'])}条")

    # ========= Node3 SectionEvidenceRoutingNode 章节路由 =========
    routing_node = SectionEvidenceRoutingNode(context=None)
    out3 = await routing_node(state)
    state.update(out3)

    print("\n" + "="*80)
    print("Node3 section_record_ids输出")
    for sec_key, ev_ids in state["section_record_ids"].items():
        print(f"    {sec_key:25} → {len(ev_ids)} 条")

    # ========= Node4 SectionPreparationNode 章节预处理 =========
    prep_node = SectionPreparationNode(context=None)
    out4 = await prep_node(state)
    state.update(out4)

    print("\n" + "="*80)
    print("Node4 章节预处理输出")
    print("="*80)

    sections = state["sections"]
    section_evidence_records = state["section_evidence_records"]

    total = 0
    for idx, sec in enumerate(sections):
        ev_list = section_evidence_records[idx]
        total += len(ev_list)
        print(f"\n【{sec['section_key']}】｜{sec['title']}｜证据:{len(ev_list)}条")
        for i, ev in enumerate(ev_list[:3]):
            score = state["rerank_scores"].get(ev.id, 0.0)
            # 调试：打印对象全部字段，找到真实文本字段，替换下面ev.xxx
            print(f"    [{i+1}] score={score:.3f} | id={ev.id}")
            print(f"        object_fields: {dataclasses.asdict(ev)}")
        if len(ev_list) > 3:
            print(f"    ...省略 {len(ev_list)-3} 条")

    print(f"\n全部节点执行完毕，分配总证据:{total}")
    print("校验：")
    print("1.完全复用项目节点构造函数(context=None)，和真实Graph实例化一致")
    print("2.数据流：retrieved_records → records_by_id+rerank_scores → section_record_ids → sections+section_evidence_records")
    print("3.数据库数据变化无需修改测试代码")


if __name__ == "__main__":
    asyncio.run(test_full_4node_chain())