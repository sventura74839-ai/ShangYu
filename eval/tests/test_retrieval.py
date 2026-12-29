import unittest
from collections import Counter
from pathlib import Path

from eval.retrieval.evaluate import make_report
from eval.retrieval.metrics import (STAGES, evaluate_case, load_rows, recall_at_10,
                                   summarize, summarize_buckets, validate_dataset)

ROOT = Path(__file__).resolve().parents[1] / 'retrieval' / 'datasets'


def case(gold=('a',), corpus='fixed', bucket='A'):
    return dict(id='q', query='测试', relevant_ids=list(gold), corpus=corpus, bucket=bucket)


def snapshot():
    ids = [str(i) for i in range(12)] + ['a']
    rrf = {key: 1 / (60 + i) for i, key in enumerate(ids, 1)}
    relevance = {key: 0.1 for key in ids}
    relevance['a'] = 0.9
    return dict(status='completed', hits=[dict(id=i, channels={'bm25': 1}) for i in ids]
                + [dict(id='a', channels={'semantic_recall': 1})],
                rrf_limit=40, rrf_scores=rrf, relevance_scores=relevance)


class RetrievalTests(unittest.TestCase):
    def test_recall(self):
        self.assertEqual(recall_at_10(['a', 'a', 'c'], ['a', 'b']), 0.5)
        self.assertEqual(recall_at_10([str(i) for i in range(10)] + ['a'], ['a']), 0)
        self.assertIsNone(recall_at_10([], []))

    def test_four_stages_and_missing(self):
        row = evaluate_case(case(), snapshot())
        self.assertFalse(row['errors'])
        self.assertEqual(row['recall10'], dict(bm25=0, dense=1, rrf=0, reranker=1))
        self.assertEqual(row['missing'], [])
        self.assertEqual(row['top10']['reranker'][0], 'a')
        stats = summarize([row])
        self.assertTrue(stats['complete'])
        self.assertEqual(stats['deltas']['reranker_vs_rrf_pp'], 100)
        self.assertEqual(stats['deltas']['reranker_vs_baseline_pp'], 0)

    def test_heat_fields_ignored(self):
        data = snapshot()
        expected = evaluate_case(case(), data)
        # Historical log may still contain obsolete heat scores; they must not affect the result.
        data.update(ranking=['a', 'a'], scores={'a': float('nan')})
        self.assertEqual(evaluate_case(case(), data), expected)

    def test_empty_and_zero(self):
        data = dict(status='empty', hits=[], rrf_limit=40, rrf_scores={}, relevance_scores={})
        row = evaluate_case(case(), data)
        self.assertEqual(row['recall10']['reranker'], 0)
        empty = evaluate_case(case((), 'empty'), data)
        self.assertIsNone(empty['recall10']['reranker'])
        self.assertEqual(summarize([row, empty])['measured'], 1)

    def test_error_not_scored(self):
        row = evaluate_case(case(), dict(snapshot(), errors=['failed']))
        self.assertIsNone(row['recall10']['reranker'])
        stats = summarize([row])
        self.assertFalse(stats['complete'])
        self.assertIsNone(stats['deltas'])

    def test_invalid_relevance(self):
        data = snapshot()
        del data['relevance_scores']['a']
        row = evaluate_case(case(), data)
        self.assertTrue(row['errors'])
        self.assertIsNone(row['recall10']['reranker'])

    def test_bucket_and_report(self):
        a = evaluate_case(case(), snapshot())
        b = evaluate_case(case(('b',), bucket='B'), snapshot())
        records = [a, b]
        stats = summarize(records)
        stats['buckets'] = summarize_buckets(records)
        self.assertEqual(stats['buckets']['A']['recall10']['reranker'], 1)
        self.assertEqual(stats['buckets']['B']['recall10']['reranker'], 0)
        report = make_report(dict(mode='milvus', dataset='events', provisional=True), stats, records)
        self.assertIn('分桶 Recall@10', report)
        self.assertIn('Reranker 前十遗漏', report)
        self.assertNotIn('完整混合检索（含热度）', report)
        self.assertEqual(set(stats['recall10']), set(STAGES))

    def test_fixture(self):
        cases, corpus = [load_rows(ROOT / 'fixture' / f) for f in ('cases.jsonl', 'corpus.jsonl')]
        counts = validate_dataset(cases, corpus, 'fixture')
        self.assertEqual((counts['cases'], counts['documents']), (5, 48))

    @unittest.skipUnless((ROOT / 'events').is_dir(), '真实事件数据集不随源码包分发')
    def test_events(self):
        cases, corpus = [load_rows(ROOT / 'events' / f) for f in ('cases.jsonl', 'corpus.jsonl')]
        counts = validate_dataset(cases, corpus, 'events')
        self.assertEqual((counts['cases'], counts['documents']), (100, 800))
        self.assertEqual(Counter(c['bucket'] for c in cases), {'A':40,'B':20,'C':20,'D':20})
        ids = {d['id'] for d in corpus}
        for d in corpus:
            if d.get('kind') == 'comment':
                self.assertIn(d['parent_id'], ids)
        for c in cases:
            negatives = set(c.get('hard_negative_ids', []))
            self.assertTrue(negatives <= ids)
            self.assertFalse(negatives.intersection(c['relevant_ids']))


if __name__ == '__main__':
    unittest.main()
