"""Host格式兼容与后台消费恢复测试：使用模拟研判器和临时目录，不调用真实模型。"""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from app.schemas.host_schema import HostDiscussionRecordsResponse
from app.services.host.discuss_buffer import DiscussionBuffer
from app.services.report.import_loader import ReportInputLoader
from engines.common.events import (
    EventType,
    HostDiscussionMessageEvent,
    publish,
    subscribe,
    unsubscribe,
)
from engines.contracts.judgement import SectionJudgement
from engines.contracts.section_definitions import SECTION_DEFINITIONS
from engines.host_agent.section_ready_listener import SectionReadyListener


class JudgementValidationTests(unittest.TestCase):
    def make_judgement(self, evidence_review):
        return SectionJudgement(
            section_key="background_overview",
            evidence_review=evidence_review,
            host_judgement="测试综合研判",
        )

    def test_text_review_is_preserved(self):
        self.assertEqual(self.make_judgement("第一行\n第二行").evidence_review, "第一行\n第二行")

    def test_list_review_is_normalized_and_serialized_as_text(self):
        judgement = self.make_judgement(["样本覆盖有限。", "缺少交叉证据。"])
        expected = "样本覆盖有限。\n缺少交叉证据。"
        self.assertEqual(judgement.evidence_review, expected)
        self.assertEqual(json.loads(judgement.model_dump_json())["evidence_review"], expected)
        self.assertIn(expected, judgement.content)

    def test_empty_review_list_has_no_fabricated_content(self):
        judgement = self.make_judgement([])
        self.assertEqual(judgement.evidence_review, "")
        self.assertIn("暂无补充", judgement.content)

    def test_invalid_review_types_still_fail_validation(self):
        for value in (None, 123, {"text": "意见"}, ["意见", 123], [["意见"]]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.make_judgement(value)

    def test_failure_status_survives_buffer_and_response_validation(self):
        buffer = DiscussionBuffer()
        event = HostDiscussionMessageEvent(
            task_id="test-task",
            source="host",
            section_key="heat_and_spread",
            content="该章节研判失败",
            status="error",
        )
        buffer.append_message(event.model_dump())
        response = HostDiscussionRecordsResponse(**buffer.read_messages("test-task"))
        self.assertEqual(response.discussion_records[0].status, "error")
        legacy_record = response.discussion_records[0].model_dump(exclude={"status"})
        legacy_response = HostDiscussionRecordsResponse(discussion_records=[legacy_record])
        self.assertEqual(legacy_response.discussion_records[0].status, "completed")


class FakeJudge:
    """模拟真实模型的列表输出，并允许指定章节失败一次或等待取消。"""

    def __init__(self):
        self.fail_once = set()
        self.calls = []
        self.block_on = None
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def judge_section(self, pair):
        self.calls.append(pair.section_key)
        if pair.section_key in self.fail_once:
            self.fail_once.remove(pair.section_key)
            raise ValueError("模拟模型返回格式错误")
        if pair.section_key == self.block_on:
            self.started.set()
            await self.release.wait()
        return SectionJudgement(
            section_key=pair.section_key,
            evidence_review=["样本覆盖有限。", "需要交叉验证。"],
            host_judgement=f"{pair.title}的测试研判",
        )


class HostRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.task_id = "host-recovery-test"
        self.section_keys = list(SECTION_DEFINITIONS)
        self.enterContext(patch("engines.host_agent.nodes.get_output_dir", self.output_dir))
        self.enterContext(patch("app.services.report.import_loader.get_output_dir", self.output_dir))
        for module in (
            "engines.host_agent.section_ready_listener",
            "engines.host_agent.nodes",
            "engines.common.events",
        ):
            self.enterContext(patch(f"{module}.logger"))
        for role in ("insight", "media"):
            output = Path(self.output_dir(self.task_id, role))
            output.mkdir(parents=True)
            (output / "report.md").write_text("测试独立报告", encoding="utf-8")

        self.buffer = DiscussionBuffer()
        self.callback = lambda _event, data: self.buffer.append_message(data)
        subscribe(EventType.HOST_DISCUSSION_MESSAGE, self.callback)
        self.addCleanup(unsubscribe, self.callback)
        self.judge = FakeJudge()
        self.listener = SectionReadyListener(judge=self.judge)
        self.listener.start()
        self.addAsyncCleanup(self.stop_listener)

    def output_dir(self, task_id, role):
        return str(self.temp_dir / task_id / role)

    @property
    def judgement_path(self):
        return Path(self.output_dir(self.task_id, "host")) / "judgements.json"

    async def stop_listener(self):
        worker = self.listener._consumer_task
        self.listener.stop()
        if worker is not None:
            await asyncio.gather(worker, return_exceptions=True)

    def publish_section(self, source, section_key):
        publish(EventType.SECTION_READY, {
            "task_id": self.task_id,
            "source": source,
            "section_key": section_key,
            "body": f"{source}已生成{section_key}的摘要",
        })

    async def send_section(self, source, section_key):
        self.publish_section(source, section_key)
        await asyncio.wait_for(self.listener._event_queue.join(), timeout=5)

    async def send_all_insight_sections(self):
        for section_key in self.section_keys:
            await self.send_section("insight", section_key)

    def records(self):
        return self.buffer.read_messages(self.task_id)["discussion_records"]

    def completed_host_sections(self):
        return {
            record["dimension_key"] for record in self.records()
            if record["source"] == "host" and record["status"] == "completed"
        }

    def assert_report_ready(self):
        self.assertTrue(ReportInputLoader().get_report_input_status(self.task_id).prepared)
        judgements = json.loads(self.judgement_path.read_text(encoding="utf-8"))
        self.assertEqual({item["section_key"] for item in judgements}, set(self.section_keys))
        self.assertEqual(len(judgements), len(self.section_keys))
        self.assertTrue(all(isinstance(item["evidence_review"], str) for item in judgements))

    async def test_five_sections_produce_complete_report_inputs(self):
        await self.send_all_insight_sections()
        self.assertFalse(self.judgement_path.exists())
        for section_key in self.section_keys:
            await self.send_section("media", section_key)
        self.assertEqual(self.completed_host_sections(), set(self.section_keys))
        self.assert_report_ready()

    async def test_failed_section_keeps_agent_summary_and_does_not_block_later_sections(self):
        failed_section = self.section_keys[1]
        self.judge.fail_once.add(failed_section)
        await self.send_all_insight_sections()
        for section_key in self.section_keys:
            await self.send_section("media", section_key)

        self.assertFalse(self.listener._consumer_task.done())
        self.assertEqual(self.completed_host_sections(), set(self.section_keys) - {failed_section})
        self.assertFalse(ReportInputLoader().get_report_input_status(self.task_id).prepared)
        failed_records = [r for r in self.records() if r["dimension_key"] == failed_section]
        self.assertTrue(any(r["source"] == "media" for r in failed_records))
        self.assertEqual(failed_records[-1]["status"], "error")

        # 重新提交失败章节后，应可以完成，不能被错误的已完成标记或旧配对卡住。
        await self.send_section("media", failed_section)
        self.assertEqual(self.completed_host_sections(), set(self.section_keys))
        latest_host_record = [r for r in self.records() if r["source"] == "host"][-1]
        self.assertEqual(latest_host_record["status"], "completed")
        self.assert_report_ready()

    async def test_save_failure_does_not_commit_completion_and_can_be_retried(self):
        await self.send_all_insight_sections()
        for section_key in self.section_keys[:-1]:
            await self.send_section("media", section_key)
        with patch("engines.host_agent.nodes.save_report", side_effect=OSError("模拟写入失败")):
            await self.send_section("media", self.section_keys[-1])
        self.assertEqual(self.completed_host_sections(), set(self.section_keys[:-1]))
        self.assertFalse(self.judgement_path.exists())
        self.assertFalse(self.listener._consumer_task.done())

        await self.send_section("media", self.section_keys[-1])
        self.assert_report_ready()

    async def test_shutdown_cancels_inflight_judgement_without_publishing_failure(self):
        section_key = self.section_keys[0]
        self.judge.block_on = section_key
        await self.send_section("insight", section_key)
        self.publish_section("media", section_key)
        await asyncio.wait_for(self.judge.started.wait(), timeout=5)
        worker = self.listener._consumer_task
        self.listener.stop()
        with self.assertRaises(asyncio.CancelledError):
            await worker
        self.assertFalse(any(r["status"] == "error" for r in self.records()))


if __name__ == "__main__":
    unittest.main()
