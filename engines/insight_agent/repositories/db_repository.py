import asyncio
from dataclasses import fields
from datetime import datetime
from typing import Any
from engines.contracts.evidence import Engagement
from engines.insight_agent.tools.db_connection import connection_manager
from engines.insight_agent.tools.search_results import SearchResult
from engines.contracts.evidence import EvidenceDocument
from engines.insight_agent.tools.sql import  db_sql_statement

class DataBaseSearchRepository:

    def __init__(self):
        self._connect_manager = connection_manager

    async def db_call(self,query:str,limit : int =100) -> SearchResult:
        # 1.获取会话工厂
        session_factory = self._connect_manager.get_async_session_factory()
        # 2. 执行sql,传入动态参数
        async with session_factory() as session:
            rows: list[dict[str,Any]] = await self._fetch_db_rows(session,query,limit)

        # 3.查询结果转成实体类型
        records:list[EvidenceDocument] = [self._map_row_to_document(row) for row in rows]
        return SearchResult(retrieval_channel="db_call",retrieval_results=records)

    async def _fetch_db_rows(self,session,keyword:str,limit:int)->list[dict[str,Any]]:
        # 查询sql语句
        select_sql = db_sql_statement()
        # 拼接查询动态条件
        params = {
            "search_term":f"%{keyword}%",
            "limit":limit
        }
        # 执行查询语句
        result = await session.execute(select_sql,params)
        # 获取查询结果转成字典
        """
        ① await session.execute(select_sql, params)
        执行 SQL，返回的对象类型是：Result（SQLAlchemy 的 Result 结果集对象）
        Result 不是数据列表！它只是一个 “结果迭代器容器”，里面存放数据库返回的多条记录，不能直接 for 拿字段。
        ② result.mappings()
        调用.mappings()，把 Result 转为 RowMapping迭代器。
        RowMapping：按字段名访问的行对象。
        对比：如果不写.mappings()，默认返回Row对象，只能用数字下标取数据：row[0], row[1]，可读性极差，顺序一变代码直接 bug。
        示例 RowMapping 使用方式：
        python
        for r in result.mappings().all():
            print(r["platform"])
            print(r["mysql_primary_key"])
        ✅可以用数据库字段名字符串取值，不用关心 select 里面列的顺序。
        这对于我们UNION ALL多表查询非常重要，列顺序一旦调整，代码不会崩。
        ③ .all()
        all() 把迭代器全部消费掉，返回list[RowMapping]，把数据库全部行读到内存，变成 Python 列表。
        到此：拿到的是列表，每一个元素是 RowMapping 对象，还不是普通 Python dict 字典！
        ④ dict[r]
        RowMapping 是类字典对象，不是真正的 python 内置dict。
        """
        return [dict(r) for r in result.mappings().all()]


    # 结果处理
    def _map_row_to_document(self,row:dict[str,Any]) -> EvidenceDocument:
        """数据库行字典 → EvidenceDocument 统一模型"""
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
    db_r = DataBaseSearchRepository()
    try:
        result = await db_r.db_call("高考",limit=20)
        print(f"一共获取 {len(result.retrieval_results)} 条记录")
        for item in result.retrieval_results[:3]:
            print(item.platform, item.content[:60])
    finally:
        # 在事件循环存活期间，主动释放mysql连接池，避免GC后报错
        await connection_manager.dispose_engine()

if __name__ == "__main__":
    asyncio.run(main())