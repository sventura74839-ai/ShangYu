"""Milvus 知识库同步协调器，离线脚本入口"""
import asyncio
from loguru import logger
from engines.insight_agent.repositories.vector_repository import VectorSearchRepository
from engines.insight_agent.repositories.sync.reader import DocumentRecordReader
from engines.insight_agent.tools.db_connection import connection_manager


class DocumentRecordSynchronizer:
    def __init__(self):
        self._vector_repo = VectorSearchRepository()
        self._reader = DocumentRecordReader()

    async def full_sync(self, drop_existing: bool = False) -> int:
        """从 MySQL 读取证据，分批编码并写入配置的 Milvus 集合。"""
        logger.info("开始执行全量同步：读取MySQL全部文档...")
        all_docs = await self._reader.read_all_document()
        documents = sorted(
            (document for document in all_docs if document.content.strip()),
            key=lambda document: len(document.content),
        )
        logger.info(f"读取完成，有效文档数量：{len(documents)}")
        await asyncio.to_thread(self._vector_repo.ensure_collection, drop_existing=drop_existing)

        count = 0
        offset = 0
        while offset < len(documents):
            # 长文档使用更小的批次，限制模型推理内存和单次写入大小。
            short_batch = documents[offset:offset + 32]
            batch = short_batch if len(short_batch[-1].content) <= 200 else short_batch[:8]
            count += await asyncio.to_thread(self._vector_repo.upsert_documents, batch)
            offset += len(batch)

        logger.success(f"全量同步完成，写入Milvus {count} 条记录")
        return count


async def main():
    """同步脚本主函数，sync_main.py调用"""
    sync = DocumentRecordSynchronizer()
    try:
        await sync.full_sync(drop_existing=False)
    finally:
        sync._vector_repo.close()
        # 脚本测试环境，事件循环存活期间主动释放mysql连接池，避免GC析构报Event loop closed警告
        await connection_manager.dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
