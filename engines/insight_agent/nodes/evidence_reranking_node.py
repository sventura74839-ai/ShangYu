"""双路排名融合初筛，按语义相关性与互动热度精排。"""
import asyncio
from collections import defaultdict
from functools import lru_cache
from math import log1p
from threading import Lock
from typing import Any

from loguru import logger

from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.evidence import EvidenceRecord
from engines.contracts.settings import get_settings
from engines.insight_agent.state import InsightState

RRF_K = 60
RELEVANCE_WEIGHT = 0.8
_model_lock = Lock()


@lru_cache(maxsize=1)
def _load_reranker(model_path: str, device: str):
    from FlagEmbedding import FlagReranker

    return FlagReranker(model_path, devices=device, use_fp16=device.startswith("cuda"),
                        batch_size=8, max_length=512, normalize=True)


def score_pairs(query: str, contents: list[str]) -> list[float]:
    """模型内置 Sigmoid 归一化。多任务复用同一个模型，避免重复加载和并发占满显存。"""
    settings = get_settings()
    device = settings.INSIGHT_RERANKER_DEVICE or settings.INSIGHT_EMBEDDING_DEVICE or "cpu"
    with _model_lock:
        model = _load_reranker(settings.reranker_model, device)
        return [float(s) for s in model.compute_score([(query, text) for text in contents])]


def rrf_candidates(records: list[EvidenceRecord], limit: int):
    """按各路原始顺序独立计名次。同一 doc_id 在同一路只能贡献一次。"""
    merged: dict[str, EvidenceRecord] = {}
    seen: dict[str, set[str]] = defaultdict(set)
    scores: dict[str, float] = defaultdict(float)
    for record in records:
        key = record.id
        if key not in merged:
            merged[key] = EvidenceRecord(document=record.document)
        meta = merged[key].retrieval
        for query in record.retrieval.matched_queries:
            if query not in meta.matched_queries:
                meta.matched_queries.append(query)
        for channel, value in record.retrieval.channel_scores.items():
            if key in seen[channel]:
                continue
            seen[channel].add(key)
            meta.channel_scores[channel] = value
            rank = len(seen[channel])
            scores[key] += 1 / (RRF_K + rank)

    # 同分沿用召回顺序。只在模型调用前截断一次，保留各通道的命中信息。
    selected = sorted(scores, key=scores.get, reverse=True)[:limit]
    return [merged[key] for key in selected], {key: scores[key] for key in selected}


class EvidenceRerankingNode(ResearchNode):
    async def __call__(self, state: InsightState) -> dict[str, Any]:
        records = state.get("retrieved_records", [])
        candidates, rrf = rrf_candidates(records, get_settings().INSIGHT_VECTOR_TOP_K)
        logger.info("Insight 原始命中 {} 条，RRF 初筛送入精排 {} 条", len(records), len(candidates))
        if not candidates:
            return {"records_by_id": {}, "rerank_scores": {}, "rrf_scores": {}, "relevance_scores": {}}

        # 模型推理在工作线程执行，避免阻塞其余 Agent 的事件循环。
        relevance = await asyncio.to_thread(
            score_pairs, state["query"], [r.document.content for r in candidates]
        )
        if len(relevance) != len(candidates) or not all(0 <= s <= 1 for s in relevance):
            raise ValueError("BGE-Reranker 返回的分数数量或范围异常")

        # 对长尾互动量做对数压缩，在同一批候选内归一化。全零时热度贡献为零。
        heat = {r.id: log1p(max(0.0, r.document.hotness_score)) for r in candidates}
        scale = max(heat.values()) or 1.0
        semantic = {r.id: s for r, s in zip(candidates, relevance, strict=True)}
        scores = {
            key: RELEVANCE_WEIGHT * score + (1 - RELEVANCE_WEIGHT) * heat[key] / scale
            for key, score in semantic.items()
        }
        # 全部精排结果交给五章路由，章节内仍按原逻辑取 Top-20。
        candidates.sort(key=lambda r: scores[r.id], reverse=True)
        return {
            "records_by_id": {r.id: r for r in candidates},
            "rerank_scores": scores,
            "rrf_scores": rrf,
            "relevance_scores": semantic,
        }


async def test_evidence_reranking_node_real():
    """
    真实链路测试：
    1. 先执行证据检索节点拿到原始retrieved_records
    2. 送入EvidenceRerankingNode执行去重合并打分
    3. 打印统计信息，观察合并效果、分数
    """
    from engines.insight_agent.nodes.evidence_retrieval_node import EvidenceRetrievalNode

    input_state: InsightState = {
        "query": "校园安全事件",
        "role": "insight"
    }

    print("===== EvidenceRerankingNode 真实环境测试 =====")
    # 第一步：执行上游检索节点，拿到原始召回
    from engines.common.research_graph_runtime import ResearchRunContext
    retrieve_node = EvidenceRetrievalNode(ResearchRunContext("demo", "insight", None, "", None))
    retrieve_inc = await retrieve_node(input_state)
    retrieved_records = retrieve_inc["retrieved_records"]
    print(f"原始召回条数: {len(retrieved_records)}")

    # 第二步：执行本重排节点
    rerank_node = EvidenceRerankingNode(context=None)
    rerank_inc = await rerank_node({**input_state, **retrieve_inc})

    records_by_id = rerank_inc["records_by_id"]
    rerank_scores = rerank_inc["rerank_scores"]

    print(f"去重合并之后条数: {len(records_by_id)}")
    print(f"原始条数 / 去重之后条数 = {len(retrieved_records)} / {len(records_by_id)}")
    print("-"*70)

    # 打印前5条合并之后证据，查看元数据与融合分数
    show_cnt = 5
    for idx, (doc_id, rec) in enumerate(list(records_by_id.items())[:show_cnt]):
        print(f"\n【{idx+1}】doc_id={doc_id}")
        print(f"命中检索词 matched_queries: {rec.retrieval.matched_queries}")
        print(f"通道分数 channel_scores: {rec.retrieval.channel_scores}")
        print(f"融合排序分 rerank_score: {rerank_scores[doc_id]:.4f}")
        print(f"帖子片段: {rec.document.content[:100]}...")

    print("\n=====测试结束 =====")


if __name__ == "__main__":
    import asyncio
    asyncio.run(test_evidence_reranking_node_real())
