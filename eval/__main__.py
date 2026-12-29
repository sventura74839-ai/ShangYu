"""当前默认入口：检索 Recall@10 评测。"""
from .retrieval.evaluate import main

if __name__ == "__main__":
    raise SystemExit(main())
