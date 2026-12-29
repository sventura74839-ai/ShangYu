"""从 MySQL 读取全部文档，作为Milvus同步的原料。"""
import asyncio
from dataclasses import fields
from datetime import datetime
from typing import Any, Mapping
from engines.contracts.evidence import Engagement
from engines.insight_agent.tools.db_connection import connection_manager
from engines.insight_agent.tools.search_results import EvidenceDocument
from engines.insight_agent.tools.sql import vector_sql_statement


class DocumentRecordReader:

    def __init__(self):
        self._connection_manager = connection_manager

    async def read_all_document(self) -> list[EvidenceDocument]:
        """
        用于离线查询mysql数据
        :return:
        """
        engine = self._connection_manager.get_async_engine()
        async with engine.connect() as conn:
            stem = vector_sql_statement()
            res  = await  conn.execute(stem)
            rows = res.mappings().all()
        result_list:list[EvidenceDocument] = [self._map_row_to_document(row) for row in rows]
        return result_list


    def _map_row_to_document(self, row: dict[str, Any]) -> EvidenceDocument:
        """数据库行字典 → DocumentRecord 统一模型"""
        engage_dict = {
            field.name: float(row[f"eng_{field.name}"])
            for field in fields(Engagement)
        }
        return EvidenceDocument(
            platform=row["platform"],
            source_table=row["source_table"],
            mysql_primary_key=row["mysql_primary_key"],
            content=row.get("title_or_content") or row.get("content"),
            published_at=datetime.fromtimestamp(row["published_at"]),
            engagement=engage_dict,
            hotness_score=float(row["hotness_score"])
        )

async def main():
    db_r = DocumentRecordReader()
    try:
        result = await db_r.read_all_document()
        print(f"一共获取 {len(result)} 条记录")
    finally:
        # 在事件循环存活期间，主动释放mysql连接池，避免GC后报错
        await connection_manager.dispose_engine()

if __name__ == "__main__":
    asyncio.run(main())