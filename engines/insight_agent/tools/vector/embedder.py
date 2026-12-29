"""在线只计算 Dense，旧集合写入时才补齐原有的必填字段。"""
from functools import cached_property
from typing import TYPE_CHECKING, Iterable
from engines.contracts.settings import get_settings

if TYPE_CHECKING:
    from FlagEmbedding import BGEM3FlagModel


def _normalize_sparse_vector(sparse_vector: dict) -> dict[int, float]:
    return {
        int(token_id): float(weight)
        for token_id, weight in sparse_vector.items()
    }


class VectorEmbedder:
    """封装 BGE‑M3 模型的向量编码服务。"""
    @cached_property
    def model(self) -> "BGEM3FlagModel":
        from FlagEmbedding import BGEM3FlagModel

        settings = get_settings()
        device = settings.INSIGHT_EMBEDDING_DEVICE or "cpu"
        return BGEM3FlagModel(
            settings.INSIGHT_EMBEDDING_MODEL,
            use_fp16="cpu" not in device.lower(),
            devices=device,
        )

    def encode(
            self, texts: Iterable[str], *, legacy_sparse: bool = False
    ) -> list[tuple[list[float], dict[int, float]]]:
        """保留旧写入接口的二元组，默认不计算词法权重。"""
        text_items = list(texts)
        if not text_items:
            return []
        model_output = self.model.encode(
            text_items,
            return_dense=True,
            return_sparse=legacy_sparse,
        )
        dense_vectors = model_output["dense_vecs"]
        if not legacy_sparse:
            return [(dense.tolist(), {}) for dense in dense_vectors]
        return [
            (dense.tolist(), _normalize_sparse_vector(sparse))
            for dense, sparse in zip(
                dense_vectors, model_output["lexical_weights"], strict=True
            )
        ]

if __name__ == "__main__":
    result = VectorEmbedder().encode(["aaa", "bbb"])
    print(result)
