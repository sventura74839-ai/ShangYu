from collections import defaultdict
from functools import lru_cache
from typing import Any, List

import numpy as np
from loguru import logger

from engines.common.research_graph_runtime import ResearchNode
from engines.contracts.agent_rules import ROLE_INFOS
from engines.contracts.evidence import EvidenceRecord
from engines.contracts.section_definitions import get_insight_routing_rules, SECTION_DEFINITIONS
from engines.contracts.settings import get_settings
from engines.insight_agent.state import InsightState
# 导入路由专用向量化单例
from engines.insight_agent.tools.vector.embedder_small import routing_embedder


class SectionEvidenceRoutingNode(ResearchNode):
    """
    章节证据路由节点
    职责：将召回重排完成的证据，分配到5个预定义报告章节。只做证据ID映射，**不修改证据本体内容**。

    输入：
        state["records_by_id"]: dict[str, EvidenceRecord]
            key=证据id, value=完整EvidenceRecord对象
            示例: {"ev_001": EvidenceRecord(...), "ev_002": EvidenceRecord(...)}

    输出增量：
        {"section_record_ids": dict[str, list[str]]}
            key=章节key，value=归属该章节的证据id列表
            示例: {"market": ["ev_001","ev_003"], "risk": ["ev_002"]}

    两套工作模式：
        1. 规则关键词匹配(兜底降级方案，无模型依赖)
        2. embedding语义向量匹配(增强方案，需要embedding模型配置)

    语义模式启用条件必须同时满足：
        ①输入证据列表非空
        ②配置项 INSIGHT_SEMANTIC_ROUTING_ENABLED = true
    """
    async def __call__(
        self,
        state: InsightState,
    ) -> dict[str, Any]:
        """
        业务入口：进行章节证据路由
        :param state: graph全局状态，携带所有召回完成的证据集合
        :return: 状态增量，携带章节‑证据id映射
        """
        role = state["role"]
        role_info = ROLE_INFOS.get(role)
        logger.info(f"{role_info.agent_name} 开始为章节选择证据")

        # 获取所有已经去重、合并完成的证据对象
        evidence_records: List[EvidenceRecord] = list(state["records_by_id"].values())

        # 判断是否满足开启语义条件分支
        if is_semantic_enabled(evidence_records):
            logger.info("开始进行语义匹配证据路由")
            section_record_ids = _route_by_semantics(evidence_records)
        else:
            logger.info("开始进行规则匹配证据路由")
            section_record_ids = _route_by_rules(evidence_records)

        logger.info(f"{role_info.agent_name} 章节候选证据完成")
        # 返回状态增量，合并到graph的全局state
        return {"section_record_ids": section_record_ids}


def is_semantic_enabled(evidence_records: List[EvidenceRecord]) -> bool:
    """
    判断是否可以开启语义向量路由
    返回True：全部条件满足；False：走关键词规则兜底
    """
    settings = get_settings()
    if not settings.INSIGHT_SEMANTIC_ROUTING_ENABLED:
        return False
    if not bool(evidence_records):
        return False
    return True


def _route_by_semantics(evidence_records: List[EvidenceRecord]) -> dict[str, list[str]]:
    """
    语义向量匹配路径【增强模式】
    核心原理：使用embedding把证据、章节描述转为向量，计算余弦相似度，分配给相似度最高的章节

    重要特性：
        全部证据强制分配某一个章节，**不存在丢弃逻辑**；哪怕相似度整体很低也会分配
        章节向量使用lru_cache缓存，进程生命周期内只编码一次，减少模型调用开销

    数据维度示例：
        evidence_records 共3条证据，共5个章节，向量维度D=512
        record_vectors shape = (3, 512)   # N条证据 × 向量维度
        section_vectors shape = (5, 512)  # 5个章节 × 向量维度
        similarities = np.dot(record_vectors, section_vectors.T)
            → shape=(3,5)，每一行代表一条证据对5个章节的余弦相似度
            示例值：
            [
                [0.82, 0.11, 0.05, 0.02, 0.00],
                [0.03, 0.76, 0.10, 0.05, 0.01],
                [0.02, 0.04, 0.06, 0.81, 0.03]
            ]
        best_indices = np.argmax(similarities, axis=1)
            → 取每行最大值下标，示例输出：[0,1,3]
    """
    # 批量拼接每一条证据的输入文本：检索匹配词 + 证据正文
    # ⚠️注意：列表内每个字符串独立编码；单条文本过长模型内部静默截断，不会报错
    contents: List[str] = []
    MAX_SAFE_CHAR = 750  # 粗略约束，避免单条文本token超过模型512上限
    for record in evidence_records:
        raw_text = (
            f"{' '.join(record.retrieval.matched_queries)} "
            f"{record.document.content}"
        ).strip()
        safe_text = raw_text[:MAX_SAFE_CHAR]
        contents.append(safe_text)

    # 调用外部工具类获取已经L2归一化向量矩阵
    record_vectors: np.ndarray = routing_embedder.encode(contents)

    # 获取缓存的章节key列表、章节向量矩阵
    section_keys, section_vectors = _get_section_vectors()

    # 矩阵点积计算相似度矩阵 (N,D) @ (D,5) = (N,5)
    similarities = np.dot(record_vectors, section_vectors.T)

    # axis=1：横向遍历每一行，取该行最大值的索引，得到每条证据匹配最佳章节的下标
    best_indices: np.ndarray = np.argmax(similarities, axis=1)

    # key：章节key；value：该章节归属的证据id集合
    # defaultdict(list):访问不存在key自动创建空list，避免KeyError，直接append
    section_record_ids: dict[str, list[str]] = defaultdict(list)

    # 证据对象 和 最佳章节下标一一对应，完成id归类
    for record, best_idx in zip(evidence_records, best_indices):
        section_key = section_keys[best_idx]
        section_record_ids[section_key].append(record.id)

    # defaultdict转为普通dict对外输出，隐藏内部实现，防止外部读取不存在key时隐式新增key
    return dict(section_record_ids)


def _route_by_rules(evidence_records: List[EvidenceRecord]) -> dict[str, list[str]]:
    """
    规则关键词匹配路径【兜底降级】
    逻辑：
        1. 拼接检索query+帖子正文作为待匹配文本
        2. 严格按照section_definitions字典顺序遍历5个章节
        3. 只要命中当前章节任意一个关键词，立刻归属该章节，不再继续匹配后面章节
        4. 所有章节均未命中：该证据id直接丢弃，不加入输出字典

    注意：
        Python3.7+字典保留插入顺序，章节定义顺序会直接影响多关键词命中时的分配结果

    输入示例：
        evidence_records: [EvidenceRecord(id="ev001"), EvidenceRecord(id="ev002")]
    返回示例：
        {"market":["ev001"], "risk":["ev002"]}
    """
    # key：章节key；value：该章节下证据id集合
    # defaultdict(list):访问不存在key自动创建空list，避免KeyError，直接append
    section_record_ids: dict[str, list[str]] = defaultdict(list)

    # 获取全部章节路由关键词配置 {"章节名" : [关键字列表]}
    # 示例: {"market":["销量","营收"],"risk":["亏损","危机"]}
    rules = get_insight_routing_rules()

    for record in evidence_records:
        # 拼接待匹配文本：检索query + 证据正文
        text = (
            f"{' '.join(record.retrieval.matched_queries)} "
            f"{record.document.content}"
        )

        # next(生成器, None)
        # 遍历rules，按顺序找到第一个满足any(keyword in text)的section_key
        # 找到匹配 → 返回第一个命中的section_key
        # 全部都不匹配 → 返回第二个参数None
        section_key = next(
            (
                section_key
                for section_key, keywords in rules.items()
                if any(keyword in text for keyword in keywords)
            ),
            None
        )
        if section_key is not None:
            section_record_ids[section_key].append(record.id)

    # 对外输出标准原生dict
    # 风险：如果直接返回defaultdict，外部读取不存在key会自动插入空列表，悄悄篡改数据
    return dict(section_record_ids)


@lru_cache(maxsize=None)
def _get_section_vectors() -> tuple[list[str], np.ndarray]:
    """
    缓存【章节标题+路由关键词】编码后的向量
    坑点：lru_cache进程内存缓存；修改.env配置不会自动刷新缓存，需要重启服务才生效
    返回：
        section_keys: list[str]
            章节key有序列表，和向量顺序一一对应，示例：["market","risk","trend",...]
        section_vectors: np.ndarray
            shape=(5,D)，5个章节的embedding矩阵，D为模型向量维度(512)
    """
    rules = get_insight_routing_rules()
    # 组装每个章节的描述文本：章节标题 + 全部路由关键词
    section_texts = [
        f"{SECTION_DEFINITIONS[section_key].title}: {' '.join(keywords)}"
        for section_key, keywords in rules.items()
    ]
    # 向量化逻辑下沉到embedder_small工具
    section_vectors = routing_embedder.encode(section_texts)
    section_keys = list(rules.keys())
    return section_keys, section_vectors

async def test_section_routing_real():
    """完整链路真实测试，输出各章节分配统计与ID列表"""
    from engines.insight_agent.nodes.evidence_retrieval_node import EvidenceRetrievalNode
    from engines.insight_agent.nodes.evidence_reranking_node import EvidenceRerankingNode

    input_state: InsightState = {
        "query": "校园安全事件",
        "role": "insight"
    }

    print("===== SectionEvidenceRoutingNode 真实环境测试 =====")
    retrieve_node = EvidenceRetrievalNode(context=None)
    retrieve_inc = await retrieve_node(input_state)

    rerank_node = EvidenceRerankingNode(context=None)
    rerank_inc = await rerank_node({**input_state, **retrieve_inc})

    routing_node = SectionEvidenceRoutingNode(context=None)
    full_state = {**input_state, **retrieve_inc, **rerank_inc}
    routing_inc = await routing_node(full_state)

    section_record_ids = routing_inc["section_record_ids"]

    print("\n【章节证据分配结果】")
    for sec_key, doc_id_list in section_record_ids.items():
        print(f"{sec_key:25s} | {len(doc_id_list):2d} 条 | {doc_id_list}")

    total_all = len(full_state["records_by_id"])
    total_assign = sum(len(v) for v in section_record_ids.values())
    print(f"\n统计：原始总证据 {total_all}，分配进入章节 {total_assign}")
    print("规则模式：total_assign ≤ total_all；语义模式：total_assign == total_all")
    print("\n=====测试结束 =====")


if __name__ == "__main__":
    import asyncio
    import gc
    asyncio.run(test_section_routing_real())
    gc.collect()