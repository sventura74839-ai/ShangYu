"""历史报告任务目录、重启恢复和材料隔离验证，不调用模型。"""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.services.report.import_loader import ReportInputLoader
from engines.common.research_tasks import ResearchTaskManager
from engines.contracts.section_definitions import SECTION_DEFINITIONS


class ReportTaskCatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = SimpleNamespace(RUNTIME_DIR=str(self.root))
        for module in ("app.services.report.import_loader", "engines.common.reports", "engines.common.research_tasks"):
            self.enterContext(patch(module + ".get_settings", return_value=settings))
        self.loader = ReportInputLoader()

    def make_task(self, task_id, query):
        directory = self.root / task_id
        directory.mkdir(parents=True)
        (directory / "task.json").write_text(json.dumps({"task_id": task_id, "query": query}, ensure_ascii=False), encoding="utf-8")
        for role in ("insight", "media"):
            (directory / role).mkdir()
            (directory / role / "report.md").write_text(f"# {query}\n{role} 的研究内容", encoding="utf-8")
        (directory / "host").mkdir()
        judgements = [{"section_key": key, "host_judgement": f"{query}的研判", "evidence_review": "来源范围有限"}
                      for key in SECTION_DEFINITIONS]
        (directory / "host" / "judgements.json").write_text(json.dumps(judgements, ensure_ascii=False), encoding="utf-8")
        return directory

    def test_two_topics_have_separate_inputs_after_fresh_manager(self):
        self.make_task("a" * 32, "九寨沟事件")
        self.make_task("b" * 32, "2026年的ai发展")
        tasks = self.loader.list_ready_tasks()
        self.assertEqual({item.query for item in tasks}, {"九寨沟事件", "2026年的ai发展"})
        manager = ResearchTaskManager()
        self.assertEqual(manager.research_tasks, {})
        with patch("app.services.report.import_loader.research_task_manager", manager):
            for task in tasks:
                status = self.loader.get_report_input_status(task.task_id)
                data = self.loader.load_report_input("generation_test", task.task_id, status.input_file_paths)
                self.assertEqual(data.query, task.query)
                self.assertIn(task.query, data.insight_report)
                self.assertIn(task.query, data.media_report)
                self.assertTrue(all(task.query in item.host_judgement for item in data.host_judgements))
                self.assertTrue(all(str(self.root / task.task_id) in path for path in status.input_file_paths.values()))

    def test_each_of_the_three_files_is_required(self):
        for index, relative in enumerate(("insight/report.md", "media/report.md", "host/judgements.json")):
            directory = self.make_task(f"{index + 1:032x}", relative)
            (directory / relative).unlink()
        self.assertEqual(self.loader.list_ready_tasks(), [])

    def test_empty_report_and_incomplete_judgements_are_not_listed(self):
        first = self.make_task("a" * 32, "空报告")
        (first / "insight/report.md").write_text("  ", encoding="utf-8")
        second = self.make_task("b" * 32, "未完成研判")
        (second / "host/judgements.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.loader.list_ready_tasks(), [])

    def test_invalid_metadata_and_json_do_not_hide_valid_task(self):
        valid = self.make_task("a" * 32, "正常任务")
        invalid = self.make_task("b" * 32, "错误主题")
        (invalid / "task.json").write_text('{"task_id":"wrong","query":"错误主题"}', encoding="utf-8")
        broken = self.make_task("c" * 32, "损坏JSON")
        (broken / "host/judgements.json").write_text("{broken", encoding="utf-8")
        self.assertEqual([item.task_id for item in self.loader.list_ready_tasks()], [valid.name])

    def test_missing_metadata_and_non_task_directories_are_ignored(self):
        directory = self.make_task("a" * 32, "缺失元数据")
        (directory / "task.json").unlink()
        self.make_task("logs", "不是任务目录")
        self.assertEqual(self.loader.list_ready_tasks(), [])

    def test_loading_rechecks_inputs_after_catalog_was_read(self):
        directory = self.make_task("a" * 32, "材料改变")
        status = self.loader.get_report_input_status(directory.name)
        self.assertEqual(len(self.loader.list_ready_tasks()), 1)
        (directory / "host/judgements.json").write_text("[]", encoding="utf-8")
        with patch("app.services.report.import_loader.research_task_manager", ResearchTaskManager()):
            with self.assertRaisesRegex(ValueError, "五个章节研判尚未齐全"):
                self.loader.load_report_input("test", directory.name, status.input_file_paths)


if __name__ == "__main__":
    unittest.main()
