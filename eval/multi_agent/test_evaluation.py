"""离线测试。用两道小题和模拟裁判，不访问模型，也不读取用户目录。"""

import asyncio
import csv
import io
import json
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from pathlib import Path

from . import pipeline
from .judging import checks
from .analysis.compare import analyze
from .analysis.report import write_report
from .judging.checks import check_output
from .judging.schema import GROUPS, POINTS
from .judging.scoring import score
from .judging.summary import load_evaluation, summarize


class FakeJudge:
    model_provider_name = model_name = "offline"
    calls = 0

    async def generate_object(self, prompt, payload, schema):
        self.calls += 1
        assert set(json.loads(payload)) == {"answer", "case", "gold"}
        return schema(K1=1, K2=1, K3=1, K4=1, conflict_semantic=1, uncertain=False, reason="模拟")


def fixture():
    cases, gold, results = {}, {}, {}
    for cid in ("C01", "C02"):
        cases[cid] = dict(query="何时开门", insight_evidence=[], media_evidence=[])
        gold[cid] = dict(has_conflict=False, conflict_reason="一致",
                         key_points=[dict(point_id=k, text="示例") for k in POINTS])
        results[cid] = {group: dict(aligned_points=[], conflicts=[], evidence_review="材料",
                                    host_judgement="上午开门") for group in GROUPS}
    return cases, gold, results


class EvaluationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path, self.batch, self.client = Path(tmp.name), fixture(), FakeJudge()
        self.audit = self.path / "human_review.csv"
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        self.evaluate(False)
        self.assertEqual(self.client.calls, 2)
        self.evaluate(True)
        self.assertEqual(self.client.calls, 4)
        with self.audit.open(encoding="utf-8-sig", newline="") as f:
            self.table = list(csv.DictReader(f))

    def evaluate(self, full):
        asyncio.run(score(self.batch, self.path, self.client, "host", full))

    def save(self):
        with self.audit.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(self.table[0]))
            w.writeheader()
            w.writerows(self.table)

    def test_resume_keeps_manual_and_zero(self):
        mapping = json.loads((self.path / "mapping.json").read_text())["mapping"]
        row = next(r for r in self.table if mapping[r["case_id"]][r["group"]] == "single_agent")
        row.update(K1="0", conflict_correct="0", reason="0")
        self.save()
        original = self.audit.read_bytes()
        self.evaluate(True)
        self.assertEqual(self.client.calls, 4)
        self.assertEqual(self.audit.read_bytes(), original)
        report = analyze(load_evaluation(self.path, self.batch), self.batch)
        self.assertEqual(report.stats["final"], summarize(self.path, self.batch))
        self.assertEqual(report.stats["delta_pp"], dict(coverage_pp=12.5, conflict_accuracy_pp=50))
        self.assertIn("未附文字理由", report.checks[0]["复核说明"])
        write_report(self.path, report, self.batch)
        self.assertIn("12.50", (self.path / "summary.md").read_text(encoding="utf-8"))

    def test_invalid_audit(self):
        self.table[0]["K1"] = "0.5"
        self.save()
        with self.assertRaises(ValueError):
            load_evaluation(self.path, self.batch)
        self.table[0]["K1"] = ""
        self.table.pop()
        self.save()
        with self.assertRaises(ValueError):
            load_evaluation(self.path, self.batch)

    def test_input_fingerprint(self):
        self.batch[0]["C01"]["query"] = "材料变化"
        with self.assertRaises(ValueError):
            load_evaluation(self.path, self.batch)

    def test_incomplete(self):
        self.audit.unlink()
        path = self.path / "review.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(lines[:3]), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_evaluation(self.path, self.batch)
        data = load_evaluation(self.path, self.batch, partial=True)
        self.assertEqual(list(data.pairs), ["C01"])
        self.assertIn("C02", data.excluded)

    def test_negative_difference(self):
        data = load_evaluation(self.path, self.batch)
        data.pairs["C02"]["multi_agent"]["final"]["K3"] = 0
        self.assertEqual(analyze(data, self.batch).stats["delta_pp"]["coverage_pp"], -12.5)

    def test_no_errors(self):
        report = analyze(load_evaluation(self.path, self.batch), self.batch)
        self.assertEqual(report.checks, [])
        write_report(self.path, report, self.batch)
        self.assertEqual(len((self.path / "errors.csv").read_text(encoding="utf-8-sig").splitlines()), 1)

    def test_offline_pipeline(self):
        protected = [self.audit, self.path / "mapping.json", self.path / "review.jsonl"]
        before = [p.read_bytes() for p in protected]
        with patch("eval.multi_agent.metrics.locate", return_value=("test", self.path)), \
             patch("eval.multi_agent.metrics.load_batch", return_value=self.batch) as load, \
             patch.object(checks, "check_output", wraps=checks.check_output) as check, \
             patch.object(pipeline, "judge_client", side_effect=AssertionError("不应创建客户端")):
            result = asyncio.run(pipeline.run_pipeline(run="test"))
        self.assertEqual(result["status"], "reported")
        self.assertEqual(load.call_count, 1)
        self.assertEqual(check.call_count, 4)
        self.assertEqual(before, [p.read_bytes() for p in protected])
        final = json.loads((self.path / "metrics.json").read_text(encoding="utf-8"))
        comparison = json.loads((self.path / "comparison.json").read_text(encoding="utf-8"))
        self.assertEqual(final, comparison["final"])

    def test_incompatible_options(self):
        with self.assertRaises(ValueError):
            asyncio.run(pipeline.run_pipeline(run="old", new=True))
        with self.assertRaises(ValueError):
            asyncio.run(pipeline.run_pipeline(run="old", pause=True))

    def test_duplicate_warning(self):
        answer = self.batch[2]["C01"]["single_agent"]
        answer["aligned_points"] = ["景区东门已恢复通行。", "景区东门已恢复通行！"]
        self.assertIn("疑似重复", check_output(answer)[0])


if __name__ == "__main__":
    unittest.main()
