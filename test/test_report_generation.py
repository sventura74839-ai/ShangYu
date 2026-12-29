"""报告模型配置更新和任务元数据恢复测试，不调用模型服务。"""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from engines.common.research_tasks import ResearchTaskManager
from engines.report_engine.engine import ReportEngine
from engines.report_engine.models import ReportInput


class ResearchTaskPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("engines.common.research_tasks.get_settings",
                                return_value=SimpleNamespace(RUNTIME_DIR=str(self.root))))

    def test_task_id_and_topic_survive_new_manager_instance(self):
        task = ResearchTaskManager().create_research_task("九寨沟事件舆情分析")
        restored = ResearchTaskManager().get_research_task(task.task_id)
        self.assertEqual(restored, task)
        data = json.loads((self.root / task.task_id / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"task_id", "query"})

    def test_unknown_or_unsafe_task_ids_cannot_read_other_paths(self):
        manager = ResearchTaskManager()
        for task_id in ("../outside", "unknown", "f" * 32):
            with self.subTest(task_id=task_id), self.assertRaises(KeyError):
                manager.get_research_task(task_id)

    def test_mismatched_task_metadata_is_rejected(self):
        task = ResearchTaskManager().create_research_task("研究主题")
        path = self.root / task.task_id / "task.json"
        path.write_text(json.dumps({"task_id": "other", "query": "错误主题"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            ResearchTaskManager().get_research_task(task.task_id)

    def test_metadata_save_failure_does_not_register_or_dispatch_task(self):
        manager = ResearchTaskManager()
        with patch("engines.common.research_tasks.save_report", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                manager.create_research_task("研究主题")
        self.assertEqual(manager.research_tasks, {})
        self.assertEqual(manager.async_tasks, set())


class ReportModelRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_engine_reads_latest_model_for_each_generation(self):
        engine = ReportEngine()
        first = SimpleNamespace(generate_text=AsyncMock(return_value="第一份报告"))
        second = SimpleNamespace(generate_text=AsyncMock(return_value="第二份报告"))
        report_input = ReportInput(
            generation_id="test", task_id="test", query="研究主题",
            insight_report="私域材料", media_report="公域材料", host_judgements=[],
        )
        with patch("engines.report_engine.engine.LLMClient.from_role", side_effect=[first, second]) as factory:
            self.assertEqual(await engine._generate_markdown(report_input), "第一份报告")
            self.assertEqual(await engine._generate_markdown(report_input), "第二份报告")
        self.assertEqual(factory.call_count, 2)
        factory.assert_called_with("report")
        first.generate_text.assert_awaited_once()
        second.generate_text.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
