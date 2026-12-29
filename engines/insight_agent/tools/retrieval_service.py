import asyncio
from datetime import datetime, timedelta

import jieba.analyse

from engines.contracts.evidence import EvidenceRecord, EvidenceDocument, RetrievalMeta
from engines.contracts.settings import get_settings
from engines.insight_agent.repositories.db_repository import DataBaseSearchRepository
from engines.insight_agent.repositories.vector_repository import VectorSearchRepository
from engines.insight_agent.tools.search_results import SearchResult, SearchHit


class InsightRetrievalService:
    """
    私域检索服务：并行执行关键词检索和 BGE-M3 向量检索。
    将底层返回的原始文档进行封装(EvidenceRecord) ，返回给上层业务调用
    """

    def __init__(self):
        settings = get_settings()
        self._bm25_enabled = bool(settings.MILVUS_INSIGHT_BM25_COLLECTION.strip())
        self._vector_enabled = settings.INSIGHT_VECTOR_ENABLED
        self._recall_limit = settings.INSIGHT_RECALL_TOP_K
        self._db_repository = None if self._bm25_enabled else DataBaseSearchRepository()
        self._vector_repository = (
            VectorSearchRepository() if self._bm25_enabled or self._vector_enabled else None
        )

    async def retrieve_evidence(self, query: str) -> list[EvidenceRecord]:
        """
        对外统一检索入口
        并行执行关键词检索、向量语义检索，合并两个通道结果返回
        :param query: 用户查询语句
        :return: 合并后的证据记录列表 EvidenceRecord
        """
        retrieve_keywords = self._retrieve_bm25_evidence if self._bm25_enabled else self._retrieve_db_evidence
        keyword_records, vector_records = await asyncio.gather(
            retrieve_keywords(query),
            self._retrieve_vector_evidence(query)
        )
        return [*keyword_records, *vector_records]

    async def _retrieve_bm25_evidence(self, query: str) -> list[EvidenceRecord]:
        vector_repository = self._vector_repository
        assert vector_repository is not None
        hits = await asyncio.to_thread(
            vector_repository.bm25_call, query, limit=self._recall_limit,
            filter_expression=_build_published_at_filter(),
        )
        return _map_ranked_hits(hits, query)

    async def _retrieve_db_evidence(self, query: str) -> list[EvidenceRecord]:
        """
        MySQL关键词检索分支
          1. 使用jieba TF‑IDF提取关键词，生成多组检索词
          2. 并行对每个检索词执行数据库查询
          3. 将数据库返回原始文档映射封装为EvidenceRecord
        :param query: 用户原始查询
        :return: DB通道召回的EvidenceRecord列表
        """
        db_repository = self._db_repository
        assert db_repository is not None
        # 1. 生成多组检索词：原始query + jieba提取top2关键词
        search_terms: list[str] = _build_db_search_terms(query)

        # 2. 并行执行多轮数据库查询，gather返回顺序和search_terms一一对应
        db_results: list[SearchResult] = await asyncio.gather(
            *(
                db_repository.db_call(search_term, limit=20)
                for search_term in search_terms
            )
        )

        # 3. 遍历每一组查询结果，转换为EvidenceRecord
        evidence_list: list[EvidenceRecord] = []
        for db_result, search_term in zip(db_results, search_terms):
            for evidence_document in db_result.retrieval_results:
                evidence_list.append(
                    map_document_to_evidence(
                        document=evidence_document,
                        retrieval_channel=db_result.retrieval_channel,
                        matched_query=search_term,
                        channel_score=1.0,  # DB关键词通道统一给固定分数1.0
                    )
                )
        return evidence_list

    async def _retrieve_vector_evidence(self, query: str) -> list[EvidenceRecord]:
        """
        Milvus向量语义检索分支
         1. 如果向量功能关闭直接返回空列表
         2. vector_call底层pymilvus是同步阻塞IO，使用asyncio.to_thread丢线程池执行
         3. 保留通道内的原始顺序，RRF 按名次融合，不比较不同通道的分值
        :param query: 用户原始查询
        :return: 向量通道召回的EvidenceRecord列表
        """
        if not self._vector_enabled:
            return []
        vector_repository = self._vector_repository
        assert vector_repository is not None

        # 向量库同步SDK，放入线程池执行，不阻塞asyncio事件循环
        vector_hits: list[SearchHit] = await asyncio.to_thread(
            vector_repository.vector_call,
            query=query,
            limit=self._recall_limit,
            filter_expression=_build_published_at_filter(),
        )
        return _map_ranked_hits(vector_hits, query)

def _map_ranked_hits(hits: list[SearchHit], query: str) -> list[EvidenceRecord]:
    """按每次检索的最高分归一化，再封装为可重排的证据。"""
    max_score = max((hit.retrieval_score for hit in hits), default=0.0)
    return [
        map_document_to_evidence(
            document=hit.retrieval_document,
            retrieval_channel=hit.retrieval_channel,
            matched_query=query,
            channel_score=hit.retrieval_score / max_score if max_score > 0 else 0.0,
        )
        for hit in hits
    ]


def _build_db_search_terms(query: str) -> list[str]:
    """
    构建数据库关键词检索词列表
    ✨jieba.analyse.extract_tags：基于TF‑IDF算法提取query的核心关键词
    逻辑：
    1. 原始query作为第一个检索词
    2. jieba提取top2关键词，过滤长度2‑4字，去重追加到检索词列表
    目的：扩大数据库召回范围，避免单纯整句搜索召回过少
    """
    search_terms = [query]
    for extracted_term in jieba.analyse.extract_tags(query, 2):
        if (
            2 <= len(extracted_term) <= 4
            and extracted_term not in search_terms
        ):
            search_terms.append(extracted_term)
    return search_terms


def _build_published_at_filter() -> str | None:
    """
    构建Milvus向量检索时间过滤条件
    读取配置：INSIGHT_VECTOR_FILTER_DAYS，只检索最近N天数据
    配置为<=0则不做时间过滤，返回None
    """
    filter_days = get_settings().INSIGHT_VECTOR_FILTER_DAYS
    if filter_days <= 0:
        return None
    start_timestamp = int(
        (
            datetime.now()
            - timedelta(days=filter_days)
        ).timestamp()
    )
    return f"published_at >= {start_timestamp}"


def map_document_to_evidence(
    document: EvidenceDocument,
    retrieval_channel: str,
    matched_query: str,
    channel_score: float,
) -> EvidenceRecord:
    """
    统一转换函数：把底层返回的EvidenceDocument，包装成EvidenceRecord
    填充召回元数据RetrievalMeta：命中查询词、各通道得分
    """
    return EvidenceRecord(
        document=document,
        retrieval=RetrievalMeta(
            matched_queries=[matched_query],
            channel_scores={
                retrieval_channel: channel_score,
            },
        ),
    )
"""
map_document_to_evidence 这个函数，是「单次命中」的包装。一次命中只会有一个触发词，所以写[matched_query]，列表里面只有 1 项。
那为什么不用字符串str，非要搞个list[str]？
因为后面_dedupe_and_merge合并的时候，要把多条 EvidenceRecord 里面的命中词收集到一起。
举个真实例子：
帖子 A 的doc_id = weibo:weibo_post:111
查询词校园安全事件（原始 query）MySQL 命中 → R1
python
R1.retrieval.matched_queries = ["校园安全事件"]
查询词校园安全（jieba 分词关键词）MySQL 也命中同一篇帖子 A → R2
python
R2.retrieval.matched_queries = ["校园安全"]
Milvus 向量，拿完整 query校园安全事件命中帖子 A → R3
python
R3.retrieval.matched_queries = ["校园安全事件"]
上游原始召回拿到 3 条EvidenceRecord，id全部相同。
进入去重合并逻辑：
python
# 合并：把所有记录的matched_queries拼起来再set去重
matched_queries=list(set(
    R1.retrieval.matched_queries
    + R2.retrieval.matched_queries
    + R3.retrieval.matched_queries
))
# 结果：["校园安全事件", "校园安全"]
合并之后，一条 EvidenceRecord 里面就保存了这篇文档被哪些检索词命中过的全部集合。
如果字段定义是matched_queries: str（字符串），合并的时候就存不下多个命中词，只能保留其中一个，丢失业务信息。
"""

# ===================== 真实环境测试函数（连接真实DB + Milvus） =====================
async def test_real_retrieval_service():
    """
    真实环境测试：
    依赖：数据库、Milvus服务正常连通，配置文件加载正确
    会打印DB召回条数、向量召回条数、每条记录的元数据、归一化分数
    """
    service = InsightRetrievalService()

    # 修改这里为你的测试query
    test_query = "校园安全事件"

    print(f"===== 真实检索测试，查询语句：{test_query} =====")
    print(f"向量检索开关：{get_settings().INSIGHT_VECTOR_ENABLED}")

    try:
        all_records = await service.retrieve_evidence(test_query)

        # 拆分DB和向量结果，方便看各自召回
        keyword_recs = [
            r for r in all_records if r.retrieval.channel_scores.keys() & {"bm25", "db_call"}
        ]
        vec_recs = [r for r in all_records if "semantic_recall" in r.retrieval.channel_scores]

        print(f"\n✅ 总召回记录：{len(all_records)}")
        print(f"✅ 关键词通道召回：{len(keyword_recs)} 条")
        print(f"✅ 向量语义通道召回：{len(vec_recs)} 条")

        print("\n----- 关键词通道结果 -----")
        for idx, rec in enumerate(keyword_recs):
            print(f"\n【关键词-{idx+1}】")
            print(f"文档id: {rec.document.doc_id}")
            print(f"命中查询词: {rec.retrieval.matched_queries}")
            print(f"通道得分: {rec.retrieval.channel_scores}")
            print(f"文档片段: {rec.document.content[:100]}...")

        print("\n----- 向量通道结果 -----")
        for idx, rec in enumerate(vec_recs):
            print(f"\n【VEC-{idx+1}】")
            print(f"文档id: {rec.document.doc_id}")
            print(f"命中查询词: {rec.retrieval.matched_queries}")
            print(f"归一化得分: {rec.retrieval.channel_scores}")
            print(f"文档片段: {rec.document.content[:100]}...")

    except Exception as e:
        print(f"\n❌ 检索发生异常：{repr(e)}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    # 运行真实环境测试
    asyncio.run(test_real_retrieval_service())
