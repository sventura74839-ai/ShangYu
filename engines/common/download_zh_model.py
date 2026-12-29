from sentence_transformers import SentenceTransformer

if __name__ == "__main__":
    model_dir = r"D:\ai_models\bge-base-zh-v1.5"

    # 直接加载已有模型，仅使用本地文件
    model = SentenceTransformer(
        model_dir,
        device="cpu",
        local_files_only=True,
    )
    
    embeddings = model.encode(
        ["测试语句"],
        normalize_embeddings=True,
    )

    print(f"模型加载位置：{model_dir}")
    print(f"嵌入向量 Shape：{embeddings.shape}")