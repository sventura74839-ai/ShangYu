"""Milvus 集合 schema 与索引参数的构建器。"""
from dataclasses import fields
from typing import Any
from pymilvus import DataType, Function, FunctionType
from engines.contracts.evidence import Engagement

MILVUS_OUTPUT_FIELDS: list[str] = [
    "doc_id",
    "platform",
    "source_table",
    "mysql_primary_key",
    "content",
    "published_at",
    *(metric_field.name for metric_field in fields(Engagement)),
    "hotness_score",
]


class CollectionSchemaBuilder:
    """构建 Milvus 集合的 schema 与索引参数。"""
    def __init__(
        self, milvus_client: Any, dense_vector_dimension: int, *, enable_bm25: bool = False
    ) -> None:
        self._milvus_client = milvus_client
        self._dense_vector_dimension = dense_vector_dimension
        self._enable_bm25 = enable_bm25

    def build_collection_schema(self) -> Any:
        collection_schema = self._milvus_client.create_schema(
            auto_id=False, enable_dynamic_field=False,
        )
        collection_schema.add_field("doc_id", DataType.VARCHAR, is_primary=True, max_length=256)
        collection_schema.add_field("platform", DataType.VARCHAR, max_length=32)
        collection_schema.add_field("source_table", DataType.VARCHAR, max_length=64)
        collection_schema.add_field("mysql_primary_key", DataType.INT64)
        content_options = {"max_length": 65535}
        if self._enable_bm25:
            content_options.update(enable_analyzer=True, analyzer_params={"tokenizer": "jieba"})
        collection_schema.add_field("content", DataType.VARCHAR, **content_options)
        collection_schema.add_field("published_at", DataType.INT64)
        for metric_field in fields(Engagement):
            collection_schema.add_field(metric_field.name, DataType.FLOAT)
        collection_schema.add_field("hotness_score", DataType.FLOAT)
        collection_schema.add_field(
            "dense_vector",
            DataType.FLOAT_VECTOR,
            dim=self._dense_vector_dimension,
        )
        if self._enable_bm25:
            collection_schema.add_field("bm25_sparse", DataType.SPARSE_FLOAT_VECTOR)
            collection_schema.add_function(
                Function(
                    name="content_bm25",
                    input_field_names=["content"],
                    output_field_names=["bm25_sparse"],
                    function_type=FunctionType.BM25,
                )
            )
        return collection_schema

    def build_index_parameters(self) -> Any:
        index_parameters = self._milvus_client.prepare_index_params()
        index_parameters.add_index(
            field_name="dense_vector",
            index_type="AUTOINDEX",
            metric_type="COSINE",
        )
        if self._enable_bm25:
            index_parameters.add_index(
                field_name="bm25_sparse",
                index_type="SPARSE_INVERTED_INDEX",
                metric_type="BM25",
            )
        return index_parameters
