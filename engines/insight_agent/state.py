from engines.contracts.evidence import EvidenceRecord
from engines.contracts.research_graph_state import ResearchGraphState, SectionState


class InsightState(ResearchGraphState[SectionState], total=False):
    """
    Insight(私域)Agent专属LangGraph状态
    继承泛型基类 ResearchGraphState[SectionState]，复用公共字段：task_id、query、role、sections、cursor、final_report
    total=False：字段按需生成，不需要初始化全部字段，节点增量更新状态
    """
    retrieved_records: list[EvidenceRecord]
    """全部召回的原始证据列表：检索节点输出，所有命中的舆情证据集合"""

    records_by_id: dict[str, EvidenceRecord]
    """证据id映射表：key=doc_id，value=证据对象；用于快速根据id查找证据，做去重、取数据"""

    rrf_scores: dict[str, float]
    """RRF 初筛保留的证据，按融合名次排列。"""

    relevance_scores: dict[str, float]
    """精排模型输出的归一化相关性分数。"""

    rerank_scores: dict[str, float]
    """重排序分数：key=doc_id，value=rerank重排后的打分；用于证据筛选排序"""

    section_record_ids: dict[str, list[str]]
    """章节‑证据映射：key=section_key章节标识，value=该章节分配到的证据doc_id列表
    证据路由节点输出：记录哪些证据归属哪个章节，只存id，不存完整对象，减少状态体积"""

    section_evidence_records: list[list[EvidenceRecord]]
    """按章节分组的完整证据对象二维列表
    外层下标对应state.cursor游标；内层是当前章节对应的全部EvidenceRecord对象
    写作节点读取该数据，直接拿完整证据生成章节正文body"""
