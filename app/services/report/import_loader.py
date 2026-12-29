"""
app/services/report/input_loader.py
报告输入加载器
职责：
1. get_report_input_status：快速扫描task磁盘输出目录，检查insight/media/host三份必需产物文件是否存在；
   只做文件存在性判断，不解析文件内部内容；用于生成报告前的前置快速校验。
2. load_report_input：深度读取三份磁盘产物；读取md正文、反序列化judgements.json为List[SectionJudgement]；
   关联原始任务query，组装ReportInput输入模型，交给报告引擎做渲染。
3. list_ready_tasks：从运行目录读取任务元数据，列出两份报告非空、五章研判齐全的历史任务。
"""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger
from engines.common.reports import get_output_dir
from engines.common.research_tasks import research_task_manager
from engines.contracts.judgement import SectionJudgement
from engines.contracts.section_definitions import SECTION_DEFINITIONS
from engines.contracts.settings import get_settings
from engines.report_engine.models import ReportInput


@dataclass(slots=True)
class ReportInputStatus:
    """
    综合报告输入文件的准备状态
    用于前置快速判断：磁盘上三份必需产物文件是否全部存在。
    注意：prepared=True 仅代表文件全部存在，**不代表文件内容合法、非空、json可解析**。
    """
    task_id: str
    found_files: list[str]
    input_file_paths: dict[str, str]

    @property
    def prepared(self) -> bool:
        """判断综合报告所需输入文件是否【全部磁盘存在】；不校验内容合法性"""
        return len(self.input_file_paths) == 3


@dataclass(slots=True)
class ReportTaskSummary:
    task_id: str
    query: str
    found_files: list[str]
    updated_at: str


class ReportInputLoader:
    """
    报告输入加载器
    三个对外方法：
    1. get_report_input_status：快速扫描磁盘，返回文件就绪状态，用于接口层前置拦截；
    2. load_report_input：深度读取+解析磁盘文件，组装ReportInput；会抛出IO/JSON/Pydantic校验异常。
    3. list_ready_tasks：读取磁盘任务清单，筛选可以生成报告的历史研究任务。
    """

    def get_report_input_status(self, task_id: str) -> ReportInputStatus:
        """
        检查所有必需角色的报告文件是否已就绪。
        仅做文件存在性扫描，不读取、不解析文件内容。
        :param task_id: 舆情任务ID
        :return: ReportInputStatus，包含已发现文件清单、输入文件路径字典、prepared布尔标记
        """
        found_files = []
        input_file_paths = {}
        # 约定三份报告输入产物的磁盘相对路径
        expected_files = {
            "insight": Path(get_output_dir(task_id, "insight")) / "report.md",
            "media": Path(get_output_dir(task_id, "media")) / "report.md",
            "host": Path(get_output_dir(task_id, "host")) / "judgements.json"
        }
        for role_key, path in expected_files.items():
            if path.is_file():
                found_files.append(f"{role_key}: {path.name}")
                input_file_paths[role_key] = str(path)
        return ReportInputStatus(
            task_id=task_id,
            found_files=found_files,
            input_file_paths=input_file_paths
        )

    def list_ready_tasks(self) -> list[ReportTaskSummary]:
        """从磁盘枚举材料齐全的历史任务，服务重启后也可使用。"""
        root = Path(get_settings().RUNTIME_DIR)
        if not root.is_dir():
            return []
        tasks = []
        for directory in root.iterdir():
            if (not directory.is_dir() or directory.is_symlink()
                    or not re.fullmatch(r"[0-9a-f]{32}", directory.name)):
                continue
            metadata_path = directory / "task.json"
            if not metadata_path.is_file():
                continue
            status = self.get_report_input_status(directory.name)
            if not status.prepared:
                continue
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if (not isinstance(metadata, dict) or metadata.get("task_id") != directory.name
                        or not isinstance(metadata.get("query"), str) or not metadata["query"].strip()):
                    raise ValueError("任务主题元数据无效")
                self._read_inputs(status.input_file_paths)
                updated = max(Path(path).stat().st_mtime for path in status.input_file_paths.values())
                tasks.append(ReportTaskSummary(
                    task_id=directory.name, query=metadata["query"],
                    found_files=status.found_files,
                    updated_at=datetime.fromtimestamp(updated, timezone.utc).isoformat(),
                ))
            except (OSError, ValueError, TypeError) as exc:
                logger.warning(f"历史报告任务暂不可用: task_id={directory.name}, reason={exc}")
        return sorted(tasks, key=lambda task: (task.updated_at, task.task_id), reverse=True)

    @staticmethod
    def _read_inputs(file_paths: dict[str, str]) -> tuple[str, str, list[SectionJudgement]]:
        insight = Path(file_paths["insight"]).read_text(encoding="utf-8")
        media = Path(file_paths["media"]).read_text(encoding="utf-8")
        if not insight.strip() or not media.strip():
            raise ValueError("研究报告正文为空")
        raw = json.loads(Path(file_paths["host"]).read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Host 研判必须是章节列表")
        judgements = [SectionJudgement.model_validate(item) for item in raw]
        if (len(judgements) != len(SECTION_DEFINITIONS)
                or {item.section_key for item in judgements} != set(SECTION_DEFINITIONS)):
            raise ValueError("Host 五个章节研判尚未齐全")
        return insight, media, judgements

    def load_report_input(
            self,
            generation_id: str,
            task_id: str,
            file_paths: dict[str, str]
    ) -> ReportInput:
        """
        读取双Agent报告与Host研判，封装最终报告输入
        执行动作：
        1. 从task_manager获取原始research_task，拿到任务原始query；
        2. 读取insight/report.md、media/report.md原始markdown全文；
        3. 读取host/judgements.json，json.loads，再用SectionJudgement.model_validate做pydantic反序列化校验；
        4. 组装ReportInput对象返回，供ReportEngine渲染报告。

        :param generation_id: 本次报告生成记录唯一ID
        :param task_id: 舆情任务ID
        :param file_paths: 已经过get_report_input_status确认存在的三份文件路径字典
        :return: ReportInput 报告引擎输入对象
        :raises: 会抛出IOError、json.JSONDecodeError、pydantic.ValidationError；上层需要捕获异常，标记generation状态为ERROR
        """
        research_task = research_task_manager.get_research_task(task_id)
        insight, media, judgements = self._read_inputs(file_paths)
        return ReportInput(
            generation_id=generation_id,
            task_id=task_id,
            query=research_task.query,
            insight_report=insight,
            media_report=media,
            host_judgements=judgements
        )
