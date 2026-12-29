import json
from typing import Any

from langchain_core.prompts import PromptTemplate
from loguru import logger

from engines.common.events import publish_section_ready
from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.evidence import EvidenceRecord, EvidenceContext, build_evidence_context
from engines.prompts.shared import SECTION_SUMMARY_USER_PROMPT
from engines.contracts.section_definitions import find_section_definition


class BaseSectionSummaryNode(ResearchNode):
    """章节摘要节点基类:游标推进、证据组装、LLM 生成摘要与事件发布。"""
    # 子类可以重写这几个类变量
    system_prompt: str = ""
    user_prompt_template: str = SECTION_SUMMARY_USER_PROMPT
    max_rendered_evidence: int = 10   # 每个章节最多喂给LLM多少条证据，防止上下文溢出
    fallback_body: str = ""           # 章节无证据时候填充的默认正文

    async def __call__(self, state: dict[str, Any]) -> dict[str, Any]:
        """按游标取证据包生成章节正文并发布就绪事件。"""
        role = state['role']
        role_info = ROLE_INFOS[role]
        logger.info(f"{role_info.agent_name} 开始按游标取章节证据包生成章节正文。")
        self.context.report_progress("summary", f"{role_info.agent_name} 开始生成章节摘要", 50)
        cursor = state.get("cursor", 0)   # 取出当前游标，默认0
        sections = list(state.get("sections", [])) # copy一份列表，不修改原始state对象
        # 终止条件：游标超过/等于章节总数，循环结束，直接返回sections
        if cursor >= len(sections):
            return {"sections": sections}

        section = sections[cursor]   # 拿到当前需要处理的章节dict

        # 取出当前章节对应的证据列表 section_evidence_records[cursor]
        section_records = self._section_records(state, cursor)
        if not section_records:
            # 当前章节没有证据，跳过LLM调用，直接填充fallback_body
            logger.info(f"【章节 {section.get('section_key')}】证据上下文为空,跳过生成。")
            section["body"] = self.fallback_body
        else:
            # 把证据列表组装成LLM可用的文本上下文对象 EvidenceContext
            evidence_context = build_evidence_context(
                retrieval_text=self._retrieval_text(state,cursor),
                records=section_records,
                max_rendered=self.max_rendered_evidence,
            )
            # 调用LLM生成章节正文body
            section["body"] = await self._generate_section_body(
                state,
                section,
                evidence_context,
            )
        # 把修改完body的章节写回数组对应下标
        sections[cursor] = section

        # TODO 发布摘要生成事件给HostAgent，做章节研判（事件总线预留点）
        publish_section_ready(state, section)

        logger.info(f"{role_info.agent_name} 按游标取章节证据包生成章节正文完成。")
        # 返回：更新后的sections，游标+1，下一轮处理下一章
        self.context.report_progress("summary", f"{role_info.agent_name} 生成章节摘要完成", 60)
        return {"sections": sections, "cursor": cursor + 1}

    def _section_records(self, state: dict[str, Any], cursor: int) -> list[EvidenceRecord]:
        """取当前游标章节的证据记录,缺省返回空列表。"""
        section_records = state.get("section_evidence_records", [])
        if cursor >= len(section_records):
            return []
        return section_records[cursor]

    def _retrieval_text(self, state: dict[str, Any],cursor:int) -> str:
        """章节证据对应的检索文本，默认取研究主题query；子类可以重写。"""
        return state["query"]

    async def _generate_section_body(
            self,
            state: dict[str, Any],
            section: dict[str, Any],
            evidence_context: EvidenceContext,
    ) -> str:
        """调用 LLM 生成章节正文并清洗 Markdown"""
        section_key = section["section_key"]
        section_definition = find_section_definition(section_key)

        # 组装章节元信息
        section_context = {
            "title": section.get("title"),
            "section_key": section_key,
            "section_guidance": section_definition.section_guidance_for(state["role"])
        }

        # PromptTemplate填充用户提示词
        user_prompt = PromptTemplate.from_template(template=self.user_prompt_template).format(
            retrieval_text=evidence_context.retrieval_text,
            section_context=json.dumps(section_context, ensure_ascii=False, indent=2),
            evidence_text=evidence_context.evidence_text,
        )

        # 使用节点持有的llm_client发起调用
        body = await self.context.llm_client.generate_text(self.system_prompt, user_prompt)

        return body