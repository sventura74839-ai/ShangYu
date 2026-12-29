"""数据库与向量检索共享的结果模型。"""
from dataclasses import dataclass, field
from datetime import datetime
# 新导入
from engines.contracts.evidence import EvidenceDocument


# @dataclass(slots=True)
# class DocumentRecord:
#     """跨 MySQL 与 Milvus 的归一化的文档记录。"""
#     platform: str       # 平台 douyin / weibo
#     source_table: str   # 来源表
#     mysql_primary_key: int # 主键
#     content: str           # 不同的表的内容
#     published_at: datetime
#     engagement: dict[str, float] = field(default_factory=dict)  #engines/contracts/evidence.py
#     hotness_score: float = 0.0  # 热度分 根据热度规则定义
#
#     @property
#     def doc_id(self) -> str:
#         """根据来源字段生成稳定文档标识，用作Milvus主键"""
#         return f"{self.platform}:{self.source_table}:{self.mysql_primary_key}"


@dataclass(slots=True)
class SearchResult:
    """MySQL召回结果集合。"""
    retrieval_channel: str
    # 切换
    retrieval_results: list[EvidenceDocument] = field(default_factory=list)

"""
  milvus召回的时候是一个list[SearchHit]
"""
@dataclass(slots=True)
class SearchHit:
    """Milvus包含检索元数据的单条向量命中结果。"""
    retrieval_score: float
    retrieval_channel: str
    # 切换
    retrieval_document: EvidenceDocument