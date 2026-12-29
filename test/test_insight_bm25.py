import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pymilvus import MilvusClient

from engines.contracts.evidence import EvidenceDocument
from engines.insight_agent.nodes import evidence_reranking_node as rerank
from engines.insight_agent.nodes.evidence_reranking_node import EvidenceRerankingNode
from engines.insight_agent.repositories.vector_repository import VectorSearchRepository
from engines.insight_agent.tools import retrieval_service
from engines.insight_agent.tools.search_results import SearchHit
from engines.insight_agent.tools.vector.builder import CollectionSchemaBuilder, MILVUS_OUTPUT_FIELDS


class InsightBm25Test(unittest.IsolatedAsyncioTestCase):
    def test_new_schema_has_bm25_and_dense_only(self):
        builder = CollectionSchemaBuilder(MilvusClient, 1024, enable_bm25=True)
        schema = builder.build_collection_schema()
        self.assertEqual(schema.functions[0].input_field_names, ["content"])
        self.assertEqual(schema.functions[0].output_field_names, ["bm25_sparse"])
        metrics = {
            index.field_name: index.to_dict()["metric_type"]
            for index in builder.build_index_parameters()
        }
        self.assertEqual(metrics, {"dense_vector": "COSINE", "bm25_sparse": "BM25"})
        self.assertNotIn("sparse_vector", [f.name for f in schema.fields])

    def test_bm25_sends_raw_text_and_maps_the_hit(self):
        repository = VectorSearchRepository()
        repository._milvus_client = MagicMock()
        entity = {
            "platform": "weibo", "source_table": "weibo_note", "mysql_primary_key": 1,
            "content": "志愿滑档原因", "published_at": 1760000000, "hotness_score": 0,
        }
        repository._milvus_client.search.return_value = [[{"distance": 4.2, "entity": entity}]]
        hit, = repository.bm25_call("高考志愿滑档原因")
        repository._milvus_client.search.assert_called_once_with(
            collection_name=repository.collection_name,
            data=["高考志愿滑档原因"], anns_field="bm25_sparse",
            search_params={"metric_type": "BM25"}, output_fields=MILVUS_OUTPUT_FIELDS, limit=50, filter="",
        )
        self.assertEqual((hit.retrieval_channel, hit.retrieval_score), ("bm25", 4.2))
        self.assertEqual(hit.retrieval_document.doc_id, "weibo:weibo_note:1")

    async def test_online_bm25_and_bge_results_reach_reranking(self):
        query = "高考志愿滑档原因"
        settings = SimpleNamespace(
            MILVUS_INSIGHT_BM25_COLLECTION="insight_evidence_bm25",
            INSIGHT_VECTOR_ENABLED=True,
            INSIGHT_VECTOR_FILTER_DAYS=0,
            INSIGHT_RECALL_TOP_K=50,
        )
        first, second = [
            EvidenceDocument("weibo", "weibo_note", key, query, datetime.fromtimestamp(1760000000), {}, 0)
            for key in (1, 2)
        ]
        with (
            patch.object(retrieval_service, "get_settings", return_value=settings),
            patch.object(retrieval_service, "DataBaseSearchRepository") as mysql,
            patch.object(retrieval_service, "VectorSearchRepository") as milvus,
        ):
            milvus.return_value.bm25_call.return_value = [
                SearchHit(8.0, "bm25", first), SearchHit(4.0, "bm25", second),
            ]
            milvus.return_value.vector_call.return_value = [SearchHit(0.03, "semantic_recall", first)]
            records = await retrieval_service.InsightRetrievalService().retrieve_evidence(query)

        mysql.assert_not_called()
        milvus.return_value.bm25_call.assert_called_once_with(query, limit=50, filter_expression=None)
        milvus.return_value.vector_call.assert_called_once_with(query=query, limit=50, filter_expression=None)
        reranker = EvidenceRerankingNode(context=None)
        merged, rrf = rerank.rrf_candidates(records, 40)
        self.assertEqual(
            {record.id: record.retrieval.channel_scores for record in merged},
            {first.doc_id: {"bm25": 1.0, "semantic_recall": 1.0}, second.doc_id: {"bm25": 0.5}},
        )
        self.assertAlmostEqual(rrf[first.doc_id], 2/61)
        self.assertAlmostEqual(rrf[second.doc_id], 1/62)
        with patch.object(rerank, "score_pairs", return_value=[0.3, 0.9]) as score:
            out = await reranker(dict(query=query, retrieved_records=records))
        score.assert_called_once_with(query, [first.content, second.content])
        self.assertEqual(list(out["records_by_id"]), [second.doc_id, first.doc_id])
        self.assertAlmostEqual(out["rerank_scores"][first.doc_id], 0.24)
        self.assertAlmostEqual(out["rerank_scores"][second.doc_id], 0.72)

    def test_dense_only_search_and_old_collection_writes(self):
        repo = VectorSearchRepository()
        client = repo._milvus_client = MagicMock()
        client.search.return_value = [[]]
        repo._embedder = MagicMock()
        repo._embedder.encode.return_value = [([0.1, 0.2], {})]
        repo.vector_call("话题", 50, "published_at >= 1")
        client.search.assert_called_once_with(
            collection_name=repo.collection_name, data=[[0.1, 0.2]], anns_field="dense_vector",
            search_params={"metric_type": "COSINE"}, filter="published_at >= 1",
            output_fields=MILVUS_OUTPUT_FIELDS, limit=50)
        client.hybrid_search.assert_not_called()
        doc = EvidenceDocument("weibo", "post", 1, "测试", datetime.now())
        for legacy in (False, True):
            repo._legacy_sparse = None
            client.describe_collection.return_value = {"fields": [{"name": "sparse_vector"}] if legacy else []}
            repo._embedder.encode.return_value = [([0.1, 0.2], {1: 0.2} if legacy else {})]
            self.assertEqual(repo.upsert_documents([doc]), 1)
            self.assertEqual("sparse_vector" in client.upsert.call_args.kwargs["data"][0], legacy)
            self.assertEqual(repo._embedder.encode.call_args.kwargs["legacy_sparse"], legacy)

    @staticmethod
    def hit(pk, channel, heat=0):
        doc = EvidenceDocument("weibo", "post", pk, str(pk), datetime.now(), hotness_score=heat)
        return retrieval_service.map_document_to_evidence(doc, channel, "研究", 1.0)

    async def test_rrf_keeps_40_of_80_and_final_sort_does_not_cut_again(self):
        records = [self.hit(i, "bm25") for i in range(50)]
        records += [self.hit(i, "semantic_recall") for i in range(30, 80)]
        with (patch.object(rerank, "score_pairs", return_value=[0.2]*39 + [0.9]) as score,
              patch.object(rerank, "get_settings", return_value=SimpleNamespace(INSIGHT_VECTOR_TOP_K=40))):
            out = await EvidenceRerankingNode(None)(dict(query="研究", retrieved_records=records))
        selected = list(out["rrf_scores"])
        self.assertEqual(len(selected), 40)
        self.assertEqual(set(selected), set(out["records_by_id"]))
        self.assertEqual(next(iter(out["records_by_id"])), selected[-1])
        self.assertAlmostEqual(out["rrf_scores"]["weibo:post:30"], 1/91 + 1/61)
        self.assertNotIn("weibo:post:79", selected)
        score.assert_called_once_with("研究", [key.split(":")[-1] for key in selected])

    async def test_duplicates_zero_and_log_heat(self):
        a, b = self.hit(1, "bm25", 9), self.hit(2, "bm25", 99)
        with patch.object(rerank, "score_pairs", return_value=[0.5, 0.5]):
            out = await EvidenceRerankingNode(None)(dict(query="研究", retrieved_records=[a, a, b]))
        self.assertAlmostEqual(out["rrf_scores"][a.id], 1/61)
        self.assertAlmostEqual(out["rrf_scores"][b.id], 1/62)
        self.assertAlmostEqual(out["rerank_scores"][a.id], 0.5)
        self.assertAlmostEqual(out["rerank_scores"][b.id], 0.6)

    async def test_empty_skips_model_and_bad_scores_fail(self):
        node = EvidenceRerankingNode(None)
        with patch.object(rerank, "score_pairs", return_value=[]) as score:
            out = await node(dict(query="空", retrieved_records=[]))
            self.assertEqual(out["records_by_id"], {})
            score.assert_not_called()
            with self.assertRaises(ValueError):
                await node(dict(query="研究", retrieved_records=[self.hit(1, "bm25")]))
