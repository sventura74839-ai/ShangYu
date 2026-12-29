"""报告落盘回归测试：使用临时目录和故障模拟，不调用数据库或大模型。"""
import asyncio
import errno
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from engines.common import reports
from engines.common.report_persistence_node import ReportPersistenceNode
from engines.common.research_graph_runtime import ResearchRunContext


class SaveReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("engines.common.reports.logger"))

    def assert_no_temporary_files(self):
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def test_new_report_creates_directory_and_preserves_unicode(self):
        directory = self.root / "task" / "insight"
        content = "# 舆情报告\n\n观点与证据：中文、🙂。\n"
        path = reports.save_report(str(directory), "report.md", content)
        self.assertEqual(path, directory / "report.md")
        self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.assertFalse((directory / "backups").exists())
        self.assert_no_temporary_files()

    def test_overwrites_keep_each_previous_version(self):
        path = reports.save_report(self.root, "report.md", "第一版")
        reports.save_report(self.root, "report.md", "第二版")
        reports.save_report(self.root, "report.md", "第三版")
        backups = list((self.root / "backups").glob("report.md.*.bak"))
        self.assertEqual(len(backups), 2)
        self.assertEqual({item.read_text(encoding="utf-8") for item in backups}, {"第一版", "第二版"})
        self.assertEqual(path.read_text(encoding="utf-8"), "第三版")
        self.assert_no_temporary_files()

    def test_existing_json_and_html_callers_keep_same_interface(self):
        for filename, content in (("judgements.json", json.dumps([{"结论": "一致"}], ensure_ascii=False)),
                                  ("generation.html", "<html><body>报告</body></html>")):
            with self.subTest(filename=filename):
                path = reports.save_report(self.root, filename, content)
                self.assertIsInstance(path, Path)
                self.assertEqual(path.name, filename)
                self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_transient_replace_error_retries_without_duplicate_backups(self):
        target = reports.save_report(self.root, "report.md", "旧报告")
        real_replace = os.replace
        attempts = []

        def replace(source, destination):
            if Path(destination) == target:
                attempts.append(source)
                self.assertEqual(target.read_text(encoding="utf-8"), "旧报告")
                if len(attempts) < 3:
                    raise OSError(errno.EBUSY, "temporary file lock")
            return real_replace(source, destination)

        with patch("engines.common.reports.os.replace", side_effect=replace), \
                patch("engines.common.reports.time.sleep") as sleep:
            reports.save_report(self.root, "report.md", "新报告")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "新报告")
        self.assertEqual(len(list((self.root / "backups").glob("*.bak"))), 1)
        self.assert_no_temporary_files()

    def test_windows_sharing_and_lock_violations_are_retryable(self):
        for code in (32, 33):
            with self.subTest(winerror=code):
                directory = self.root / str(code)
                error = PermissionError(errno.EACCES, "temporary Windows file lock")
                error.winerror = code
                real_replace = os.replace
                attempts = []

                def replace(source, destination):
                    attempts.append(source)
                    if len(attempts) == 1:
                        raise error
                    return real_replace(source, destination)

                with patch("engines.common.reports.os.replace", side_effect=replace), \
                        patch("engines.common.reports.time.sleep") as sleep:
                    path = reports.save_report(directory, "report.md", "内容")
                self.assertEqual(path.read_text(encoding="utf-8"), "内容")
                sleep.assert_called_once()
        self.assert_no_temporary_files()

    def test_disk_full_and_access_denied_do_not_retry_or_truncate_old_report(self):
        target = reports.save_report(self.root, "report.md", "完整旧报告")
        for code in (errno.ENOSPC, errno.EACCES):
            with self.subTest(errno=code):
                error = OSError(code, "permanent write failure")
                with patch("engines.common.reports.os.fsync", side_effect=error) as sync, \
                        patch("engines.common.reports.time.sleep") as sleep:
                    with self.assertRaises(OSError) as caught:
                        reports.save_report(self.root, "report.md", "新报告")
                self.assertIs(caught.exception, error)
                sync.assert_called_once()
                sleep.assert_not_called()
                self.assertEqual(target.read_text(encoding="utf-8"), "完整旧报告")
                self.assert_no_temporary_files()

    def test_retry_exhaustion_keeps_old_report_and_complete_backup(self):
        target = reports.save_report(self.root, "report.md", "旧报告")
        real_replace = os.replace
        attempts = []

        def replace(source, destination):
            if Path(destination) == target:
                attempts.append(source)
                raise OSError(errno.EBUSY, "still locked")
            return real_replace(source, destination)

        with patch("engines.common.reports.os.replace", side_effect=replace), \
                patch("engines.common.reports.time.sleep") as sleep:
            with self.assertRaises(OSError) as caught:
                reports.save_report(self.root, "report.md", "新报告")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "旧报告")
        backups = list((self.root / "backups").glob("*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "旧报告")
        self.assertIn(str(target), " ".join(caught.exception.__notes__))
        self.assert_no_temporary_files()

    def test_backup_failure_preserves_old_report_and_removes_partial_backup(self):
        target = reports.save_report(self.root, "report.md", "旧报告")

        def incomplete_copy(source, destination):
            Path(destination).write_text("不完整副本", encoding="utf-8")
            raise OSError(errno.ENOSPC, "disk full during backup")

        with patch("engines.common.reports.shutil.copy2", side_effect=incomplete_copy), \
                patch("engines.common.reports.time.sleep") as sleep:
            with self.assertRaises(OSError):
                reports.save_report(self.root, "report.md", "新报告")
        sleep.assert_not_called()
        self.assertEqual(target.read_text(encoding="utf-8"), "旧报告")
        self.assertEqual(list((self.root / "backups").glob("*.bak")), [])
        self.assert_no_temporary_files()


class ReportPersistenceNodeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.progress = []
        self.context = ResearchRunContext(
            task_id="persistence-test", role="insight", llm_client=None,
            output_dir=str(self.root), progress_callback=self.progress.append,
        )
        self.node = ReportPersistenceNode(self.context)
        self.enterContext(patch("engines.common.report_persistence_node.logger"))
        self.enterContext(patch("engines.common.reports.logger"))

    async def test_empty_or_invalid_report_never_overwrites_existing_file(self):
        target = self.root / "report.md"
        target.write_text("旧报告", encoding="utf-8")
        for value in ("", " \n\t", None, 123):
            with self.subTest(value=value), \
                    patch("engines.common.report_persistence_node.save_report") as save:
                with self.assertRaises(ValueError):
                    await self.node({"role": "insight", "final_report": value})
                save.assert_not_called()
                self.assertEqual(target.read_text(encoding="utf-8"), "旧报告")
        with self.assertRaises(ValueError):
            await self.node({"role": "insight"})
        self.assertEqual(self.progress, [])

    async def test_insight_and_media_save_fixed_filename_and_return_empty_update(self):
        for role in ("insight", "media"):
            with self.subTest(role=role):
                self.context.role = role
                self.context.output_dir = str(self.root / role)
                state = {"role": role, "query": "带有 / ? 的研究问题", "final_report": "# 报告\n\n正文"}
                before = state.copy()
                self.progress.clear()
                result = await self.node(state)
                self.assertEqual(result, {})
                self.assertEqual(state, before)
                self.assertEqual((self.root / role / "report.md").read_text(encoding="utf-8"), state["final_report"])
                self.assertEqual([(event.status, event.progress_pct) for event in self.progress],
                                 [("saving", 90), ("completed", 100)])

    async def test_io_failure_propagates_without_reporting_completion(self):
        error = OSError(errno.ENOSPC, "disk full")
        with patch("engines.common.report_persistence_node.save_report", side_effect=error):
            with self.assertRaises(OSError) as caught:
                await self.node({"role": "insight", "final_report": "# 正文"})
        self.assertIs(caught.exception, error)
        self.assertEqual([(event.status, event.progress_pct) for event in self.progress], [("saving", 90)])

    async def test_blocking_save_does_not_block_event_loop(self):
        started = threading.Event()
        release = threading.Event()

        def blocking_save(*args):
            started.set()
            if not release.wait(2):
                raise TimeoutError("event loop could not release the file writer")
            return self.root / "report.md"

        with patch("engines.common.report_persistence_node.save_report", side_effect=blocking_save):
            task = asyncio.create_task(self.node({"role": "insight", "final_report": "正文"}))
            try:
                self.assertTrue(await asyncio.wait_for(asyncio.to_thread(started.wait, 1), timeout=1.5))
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
                await task


if __name__ == "__main__":
    unittest.main()
