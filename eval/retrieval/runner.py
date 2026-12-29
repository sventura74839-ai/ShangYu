"""复用生产 Insight 召回、RRF 和 Reranker；不执行热度融合、章节路由及 LLM。"""
import asyncio
import os
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4
from .metrics import dump, load_rows


def documents(corpus):
    from engines.contracts.evidence import EvidenceDocument

    for item in corpus:
        platform, table, pk = item["id"].split(":")
        # 旧合成语料使用原评测的固定时间；真实事件保留原有时间。
        published = datetime.fromisoformat(item.get("published_at", "2026-06-01"))
        yield EvidenceDocument(platform, table, int(pk), item["content"], published,
                               engagement=item.get("engagement", {}),
                               hotness_score=item["hotness"])


async def retrieve(case, corpus, repository=None):
    from engines.common.research_graph_runtime import ResearchRunContext
    from engines.contracts.settings import get_settings
    from engines.insight_agent.nodes.evidence_retrieval_node import EvidenceRetrievalNode
    from engines.insight_agent.nodes import evidence_reranking_node as reranking
    from engines.insight_agent.tools.search_results import SearchHit
    from engines.insight_agent.tools import retrieval_service

    query = case["query"]
    context = ResearchRunContext(case["id"], "insight", None, "", None)
    state = dict(role="insight", query=query)
    started = monotonic()
    with ExitStack() as stack:
        settings = get_settings()
        # 固定测试协议为 BM25 + BGE；禁用时间过滤，防止因当前日期变化影响回归。
        for key, value in dict(INSIGHT_VECTOR_ENABLED=True, INSIGHT_VECTOR_FILTER_DAYS=0,
                               MILVUS_INSIGHT_BM25_COLLECTION=(
                                   repository.collection_name if repository is not None else "fixture"
                               )).items():
            stack.enter_context(patch.object(settings, key, value))
        if repository is not None:
            stack.enter_context(patch.object(retrieval_service, "VectorSearchRepository", lambda: repository))
        else:
            # 仅验证规则和顺序，按 RRF 名次返回固定分数，不加载模型、不读取标注。
            stack.enter_context(patch(
                "engines.insight_agent.nodes.evidence_reranking_node.score_pairs",
                side_effect=lambda query, texts: [1 / rank for rank in range(1, len(texts) + 1)],
            ))
            # 旧回放快照使用表间不冲突的数字主键；数据校验已禁止歧义。
            docs = {d.mysql_primary_key: d for d in documents(corpus)}
            # 不实例化真实向量编码器，不连接数据库，仅回放候选结果。
            class ReplayRepository:
                pass
            for method, channel, source in (("bm25_call", "bm25", "bm25"),
                                            ("vector_call", "semantic_recall", "vector")):
                hits = [SearchHit(1 / rank, channel, docs[pk])
                        for rank, pk in enumerate(case["snapshot"][source], 1)]
                def replay(query, limit, filter_expression=None, data=hits):
                    return data[:limit]
                setattr(ReplayRepository, method, staticmethod(replay))
            stack.enter_context(patch.object(retrieval_service, "VectorSearchRepository", ReplayRepository))
        state.update(await EvidenceRetrievalNode(context)(state))
        records = state["retrieved_records"]
        limit = settings.INSIGHT_VECTOR_TOP_K
        # 直接复用生产精排节点的前两步，到模型相关性分数为止。
        candidates, rrf = reranking.rrf_candidates(records, limit)
        relevance = {}
        if candidates:
            scores = await asyncio.to_thread(
                reranking.score_pairs, query, [record.document.content for record in candidates]
            )
            if len(scores) != len(candidates) or not all(0 <= score <= 1 for score in scores):
                raise ValueError("BGE-Reranker 返回的分数数量或范围异常")
            relevance = {record.id: score for record, score in zip(candidates, scores, strict=True)}
    return dict(status="completed" if candidates else "empty",
                hits=[dict(id=record.id, channels=record.retrieval.channel_scores) for record in records],
                rrf_scores=rrf, rrf_limit=limit, relevance_scores=relevance,
                retrieval_seconds=round(monotonic() - started, 3))


def safe_error(exc):
    # 不输出连接串或认证信息。更多底层诊断由本地业务日志提供。
    return type(exc).__name__


def run_worker(folder, timeout, cases, actual):
    """真实检索和回放分进程，避免同步 SDK 或模型加载无期限阻塞。"""
    reason = "子进程未返回结果"
    failed = False
    try:
        done = subprocess.run(
            [sys.executable, "-m", "eval.retrieval.runner", str(folder), "milvus" if actual else "fixture"],
            timeout=timeout * len(cases) + 180, capture_output=True,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                 "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"},
        )
        if done.returncode:
            failed = True
            reason = f"检索子进程退出（{done.returncode}）"
    except subprocess.TimeoutExpired:
        failed = True
        reason = "检索子进程超时"
    except OSError as exc:
        failed = True
        reason = "无法启动检索子进程：" + safe_error(exc)
    output = folder / "retrieval.jsonl"
    result = {}
    if output.exists():
        import json
        for line in output.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                result[item["id"]] = item["data"]
            except (json.JSONDecodeError, KeyError):
                failed = True
                reason = "子进程结果不完整"
    for c in cases:
        result.setdefault(c["id"], dict(status="execution_error", errors=[reason]))
    if failed:
        result[cases[0]["id"]].setdefault("errors", []).append(reason)
    pending = folder / "pending_collection.txt"
    if pending.exists():
        result[cases[0]["id"]].setdefault("errors", []).append(
            "临时集合可能未清理，请查看本批次 pending_collection.txt；不得删除业务集合")
    return result


async def worker(folder, actual):
    import json
    from loguru import logger

    logger.remove()
    cases = load_rows(folder / "cases.jsonl")
    corpus = load_rows(folder / "corpus.jsonl")
    timeout = json.loads((folder / "config.json").read_text("utf-8"))["protocol"]["timeout"]
    with (folder / "retrieval.jsonl").open("x", encoding="utf-8") as out:
        def emit(case, data):
            print(dump(dict(id=case["id"], data=data)), file=out, flush=True)

        async def one(case, repo=None):
            try:
                async with asyncio.timeout(timeout):
                    data = await retrieve(case, corpus, repo)
            except Exception as exc:
                data = dict(status="execution_error", errors=[safe_error(exc)])
            emit(case, data)

        if not actual:
            for case in cases:
                await one(case)
            return

        from pymilvus import MilvusClient
        from engines.contracts.settings import get_settings
        from engines.insight_agent.repositories.vector_repository import VectorSearchRepository
        settings = get_settings()
        for kind in ("fixed", "empty"):
            group = [c for c in cases if c["corpus"] == kind]
            if not group:
                continue
            name = "eval_" + uuid4().hex
            pending = folder / "pending_collection.txt"
            client = None
            owned = False
            try:
                if urlsplit(settings.MILVUS_URI).hostname not in ("localhost", "127.0.0.1", "::1"):
                    raise ValueError("仅允许本机 Milvus")
                if not Path(settings.INSIGHT_EMBEDDING_MODEL).is_dir():
                    raise ValueError("需要已下载的本地 BGE-M3 目录")
                if pending.exists():
                    raise RuntimeError("上一临时集合未确认清理")
                client = MilvusClient(uri=settings.MILVUS_URI, db_name=settings.MILVUS_DB_NAME, timeout=12)
                if client.has_collection(name, timeout=10):
                    raise RuntimeError("集合名冲突")
                pending.write_text(name, encoding="utf-8")
                owned = True  # 唯一新名字经未存在检查；只允许清理该测试集合
                with patch.object(settings, "MILVUS_INSIGHT_BM25_COLLECTION", name):
                    repo = VectorSearchRepository()
                    repo._milvus_client = client
                    repo.ensure_collection()
                    if kind == "fixed":
                        docs = list(documents(corpus))
                        if repo.upsert_documents(docs) != len(docs):
                            raise RuntimeError("测试语料入库不完整")
                        client.flush(collection_name=name, timeout=45)
                    client.load_collection(collection_name=name, timeout=30)
                    for case in group:
                        await one(case, repo)
            except Exception as exc:
                for case in group:
                    emit(case, dict(status="execution_error", errors=["建库/检索环境失败：" + safe_error(exc)]))
            finally:
                if client is not None:
                    try:
                        if owned:
                            if client.has_collection(name, timeout=10):
                                client.drop_collection(collection_name=name, timeout=20)
                            if client.has_collection(name, timeout=10):
                                raise RuntimeError("临时集合清理未完成")
                            pending.unlink()
                    finally:
                        client.close()


if __name__ == "__main__":
    asyncio.run(worker(Path(sys.argv[1]), sys.argv[2] == "milvus"))
