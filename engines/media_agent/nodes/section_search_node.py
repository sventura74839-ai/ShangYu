import asyncio
from itertools import zip_longest
from typing import Any

from loguru import logger

from engines.common.research_graph_runtime import ResearchNode, ResearchRunContext
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.evidence import EvidenceRecord
from engines.media_agent.state import MediaAgentState, MediaSectionState
from engines.media_agent.web_search.retrieval_service import MediaRetrievalService





class SearchNode(ResearchNode):
    """遍历章节组合关键词检索并聚合去重证据。"""

    def __init__(self, context: ResearchRunContext) -> None:
        super().__init__(context)
        self._retrieval_service = MediaRetrievalService()

    async def __call__(self, state: MediaAgentState) -> dict[str, Any]:
        """遍历章节执行检索并去重产出证据池。"""
        role = state["role"]
        role_info = ROLE_INFOS[role]
        logger.info(f"【{role_info.agent_name}】网页检索执行节点开始执行")
        self.context.report_progress("searching", f"{role_info.agent_name} 开始执行公域信息搜索", 30)

        research_topic: str = state["query"]
        sections: list[MediaSectionState] = state["sections"]

        # 输出两个核心数组，下标必须与sections严格对齐，长度=5
        section_evidence_records: list[list[EvidenceRecord]] = []
        section_queries: list[str] = []

        for section in sections:
            tool = section["search_tool"]
            keywords = section["search_keywords"]
            # 拼接完整检索query：原始研究主题 + 每一条补充关键词
            full_query_list = [f"{research_topic} {kw}".strip() for kw in keywords]
            # =========同一个章节内部：多条查询并发执行 =========
            query_tasks = [
                self._retrieval_service.retrieve_evidence(
                tool_name=tool, query=full_q)
                for full_q in full_query_list
            ]
            per_query_evidence_list:list[list[EvidenceRecord]] = await asyncio.gather(*query_tasks)

            # 执行核心业务算法：章内平衡合并、排序、章内去重
            # 把同一个查询问题 + 不同关键词的内容进行合并!
            chapter_final_evidences:list[EvidenceRecord] = _merge_query_results(per_query_evidence_list)

            # 后续章节查询提示词!
            chapter_query_log:str = "\n".join(f"[{tool}] {full_q}" for full_q in full_query_list)
            section_evidence_records.append(chapter_final_evidences)
            section_queries.append(chapter_query_log)
        logger.info(f"【{role_info.agent_name}】网页检索执行节点结束执行")
        self.context.report_progress("searching", f"{role_info.agent_name} 执行公域信息搜索完成", 40)
        return {
            "section_evidence_records": section_evidence_records,
            "section_queries": section_queries,
        }

def _merge_query_results(query_results: list[list[EvidenceRecord]]) -> list[EvidenceRecord]:
    """
    【核心业务：章内平衡合并算法】
    输入：一个章节下，多条并发查询各自返回的证据列表 list[list[EvidenceRecord]]
    输出：经过「查询内降序排序 → 查询间zip_longest轮询交织 → 章内id去重」之后的单章节有序证据列表

    三步流程：
    1. 查询内部排序：每一组query返回的证据，依据web_call渠道分数降序；高分排在本组证据前面； [不用排序]
    2. 查询之间轮询交织：使用zip_longest，依次取每个查询的第1条、第2条...；
       禁止简单sum(list,[])直接拼接；拼接会导致第一条query全部证据霸占列表头部，证据多样性变差；
    3. 章内证据去重：用evidence.id做seen集合；**仅本章节内部去重；跨章节不做去重**。

    示例
    queryA原始无序：[A3(70),A1(90),A2(80)] → 内部排序后 [A1,A2,A3]
    queryB原始无序：[B2(60),B1(95)] → 内部排序后 [B1,B2]
    zip_longest轮询取出顺序：A1 → B1 → A2 → B2 → A3
    如果中间出现重复id，只保留第一次出现的实例。
    """
    seen_ev_id: set[str] = set()
    final_records: list[EvidenceRecord] = []

    # Step1：每个查询内部，基于web_call分数降序排序
    ranked_per_query = [
        sorted(
            records,
            key=lambda ev: ev.retrieval.channel_scores.get("web_call", 0.0),
            reverse=True
        )
        for records in query_results
    ]

    for record_tuple in zip_longest(*ranked_per_query):
        for one_env in record_tuple:
            if not one_env:
                continue
            ev_id = one_env.id
            if ev_id in seen_ev_id:
                continue
            seen_ev_id.add(ev_id)
            final_records.append(one_env)

    logger.info(f"【章内证据去重】{len(final_records)}")
    return final_records




"""
SearchNode 真实集成测试：【联合上游 SearchPlanningNode 完整端到端链路】
重要提醒
1. 仅本地手动执行，**禁止加入CI流水线**；
   消耗：LLM token(规划节点) + Anspire网页搜索配额(SearchNode)
2. 完整链路：
    用户原始query
        → SearchPlanningNode(真实LLM) 【不再手写硬编码sections！章节key/title全部读取SECTION_DEFINITIONS配置】
        → 将LLM规划产出的sections原样输入SearchNode
        → SearchNode真实调用MediaRetrievalService → Anspire搜索接口
        → 输出 section_evidence_records、section_queries
3. 为什么不手写sections：
   硬编码写死bg_overview/hot_spread这类章节key，一旦SECTION_DEFINITIONS配置改动，key、顺序全部不一致；
   联合上游Planning节点，拿到运行时真实配置生成的sections，和生产Graph运行逻辑100%对齐。
4. 断言设计：
   结构性硬断言（必须通过）：
      - Planning输出sections长度=5；
      - SearchNode输出 section_evidence_records / section_queries 长度等于sections长度；
      - 每个章节字段齐全、类型合法；
   禁止业务内容断言：不要断言证据条数、固定标题、特定域名；网页数据动态变化，会产生flaky不稳定测试。
5. 人工评审关注点（看控制台输出日志）：
   ① LLM规划：每个章节选的search_tool、搜索关键词是否适配当前query（普通热点/历史复盘两种case）
   ② SearchNode拼接出来完整搜索query是否合理；
   ③ 每种搜索工具召回结果是否符合工具语义：
      source_search：优先政府/央媒域名；
      realtime_search：微博/知乎/头条近一周内容；
      comprehensive_search：来源广泛，包含历史网页；
   ④ 是否出现大面积章节0证据；如果出现，分析：是LLM工具选错？还是query本身无公域网页？
"""
import asyncio
from typing import Any

from engines.common.research_graph_runtime import ResearchRunContext
from engines.common.llm import LLMClient
from engines.media_agent.nodes.search_planning_node import SearchPlanningNode


async def run_planning_then_search(scene_name: str, query: str):
    """
    执行完整联合链路：真实SearchPlanningNode → 真实SearchNode
    :param scene_name: 场景名称，日志标记
    :param query: 用户原始研究query
    """
    print("\n" + "=" * 90)
    print(f"联合集成测试 | 场景：{scene_name} | 用户query：{query}")
    print("=" * 90)

    # 构造全局运行上下文，和生产graph传入context完全一致
    task_id = f"real‑plan‑search‑{scene_name}"
    llm_client = LLMClient.from_role("media")
    ctx = ResearchRunContext(
        task_id=task_id,
        role="media",
        llm_client=llm_client,
        output_dir="/tmp/media_agent_real_test",
        progress_callback=None
    )

    # -------- Step1：真实执行【SearchPlanningNode】，获取LLM规划后的sections，不手写！--------
    plan_node = SearchPlanningNode(ctx)
    plan_input_state: dict[str, Any] = {
        "role": "media",
        "query": query
    }
    plan_out = await plan_node(plan_input_state)
    sections = plan_out["sections"]

    # -------- Planning节点结构性断言（和Planning真实集成测试保持一致）--------
    assert len(sections) == 5, f"SearchPlanningNode必须输出5个章节，实际输出：{len(sections)}"
    print("\n【SearchPlanningNode执行完成】LLM规划结果：")
    for idx, sec in enumerate(sections):
        print(f"\t章节[{idx}] | key={sec['section_key']} | title={sec['title']}")
        print(f"\t\t选择工具：{sec['search_tool']}")
        print(f"\t\t补充关键词：{sec['search_keywords']}")

    # -------- Step2：把Planning输出sections【原样直接喂给SearchNode】，和生产graph流转完全一致 --------
    search_node = SearchNode(ctx)
    search_input_state: dict[str, Any] = {
        "query": query,
        "role" : "media",
        "sections": sections
    }
    search_out = await search_node(search_input_state)

    section_evidence_records = search_out["section_evidence_records"]
    section_queries = search_out["section_queries"]

    # ===================== SearchNode 结构性硬断言 =====================
    # 铁律：sections / section_evidence_records / section_queries 三者下标一一对应，长度完全相等
    assert len(section_evidence_records) == len(sections), \
        f"section_evidence_records长度异常：expect={len(sections)}, actual={len(section_evidence_records)}"
    assert len(section_queries) == len(sections), \
        f"section_queries长度异常：expect={len(sections)}, actual={len(section_queries)}"

    for idx in range(len(sections)):
        assert isinstance(section_evidence_records[idx], list), f"第{idx}章证据必须为list"
        assert isinstance(section_queries[idx], str), f"第{idx}章搜索记录必须为字符串"

    print("\n【SearchNode执行完成】开始打印各章节检索详情，人工评审：")
    # ===================== 打印日志，人工评审业务质量，无自动化业务断言 =====================
    for idx, sec in enumerate(sections):
        ev_list = section_evidence_records[idx]
        query_log = section_queries[idx]

        print(f"\n---------- 📖章节[{idx}] key={sec['section_key']}｜{sec['title']} ----------")
        print(f"本章节选用搜索工具：{sec['search_tool']}")
        print(f"实际执行的全部搜索语句：\n{query_log}")
        print(f"本章节召回证据总数：{len(ev_list)}")

        if len(ev_list) == 0:
            print("警告：本章节没有召回任何公域网页证据！")
            continue

        show_max = 3
        print(f"展示前{show_max}条证据摘要：")
        for ev_idx, ev in enumerate(ev_list[:show_max]):
            doc = ev.document
            score = ev.retrieval.channel_scores.get("web_call", 0.0)
            print(f"\t证据{ev_idx+1}｜score={score:.2f}｜来源域名={doc.platform}")
            print(f"\t\t标题：{doc.title}")
            print(f"\t\tURL：{doc.url}")
            print(f"\t\t发布时间：{doc.published_at}")
            print(f"\t\t正文片段：{doc.content[:120]}...")

        # 简单统计本章节证据域名分布，方便人工看工具是否生效
        domain_counter = {}
        for ev in ev_list:
            dom = ev.document.platform
            domain_counter[dom] = domain_counter.get(dom, 0) + 1
        print(f"\t本章召回域名统计：{domain_counter}")


async def test_real_pipeline_hot_event():
    """场景1：新近发生热点舆情，适合realtime_search获取社交舆情"""
    await run_planning_then_search(
        scene_name="hot‑近期热点舆情",
        query="近期校园食品安全舆情事件分析"
    )


async def test_real_pipeline_history_event():
    """场景2：历史事件复盘；期望LLM规划时，部分章节主动避开realtime_search，切换comprehensive_search"""
    await run_planning_then_search(
        scene_name="history‑历史舆情复盘",
        query="复盘2020年某校园舆情事件，还原当年传播情况与各方观点"
    )


async def main():
    """本地手动执行入口，依次跑2个业务场景"""
    await test_real_pipeline_hot_event()
    await test_real_pipeline_history_event()
    print("\n🎉✅ Planning → Search 联合完整集成测试全部跑完，请查看上面日志人工评审规划&搜索质量！")


if __name__ == "__main__":
    asyncio.run(main())