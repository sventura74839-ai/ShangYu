"""纯 Python：数据校验、固定 Recall@10 和四阶段汇总。"""
import hashlib
import json
import math
from collections import Counter
from datetime import datetime
from statistics import mean


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def write_rows(path, rows):
    path.write_text("".join(dump(row) + "\n" for row in rows), encoding="utf-8")


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def content_hash(cases, corpus):
    return hashlib.sha256(dump([cases, corpus]).encode()).hexdigest()


def validate_dataset(cases, corpus, dataset):
    if not cases or not corpus:
        raise ValueError("数据集为空")
    doc_ids = [d["id"] for d in corpus]
    case_ids = [c["id"] for c in cases]
    if len(set(doc_ids)) != len(doc_ids) or len(set(case_ids)) != len(case_ids):
        raise ValueError("文档或用例 ID 重复")
    available = set(doc_ids)
    numeric_ids = Counter(int(d["id"].rsplit(":", 1)[-1]) for d in corpus)
    for d in corpus:
        p, t, pk = d["id"].split(":")
        if not p or not t or int(pk) < 0 or not d["content"].strip():
            raise ValueError("文档 ID 或正文无效")
        if not math.isfinite(d["hotness"]) or d["hotness"] < 0:
            raise ValueError("热度无效")
        if dataset == "events":
            datetime.fromisoformat(d["published_at"])
    for c in cases:
        if not c["query"].strip() or type(c["reviewed"]) is not bool:
            raise ValueError("查询或复核状态无效")
        gold = c["relevant_ids"]
        if len(set(gold)) != len(gold) or not set(gold) <= available:
            raise ValueError(f"{c['id']} 标注重复或引用不存在的文档")
        if c["corpus"] == "empty":
            if gold or c["expected_status"] != "empty":
                raise ValueError("空集合用例标注不合法")
        elif c["corpus"] != "fixed" or not gold or c["expected_status"] != "completed":
            raise ValueError("非空用例必须具有候选相关 ID")
        if dataset == "fixture":
            for pk in c["snapshot"]["bm25"] + c["snapshot"]["vector"]:
                if numeric_ids[pk] != 1:
                    raise ValueError("旧快照数字 ID 缺失或存在跨表冲突")
    return dict(cases=len(cases), documents=len(corpus),
                reviewed=sum(c["reviewed"] for c in cases),
                empty_cases=sum(c["corpus"] == "empty" for c in cases))


STAGES = {
    "bm25": "BM25",
    "dense": "BGE-M3 Dense",
    "rrf": "BM25 + BGE-M3 + RRF",
    "reranker": "RRF + BGE-Reranker",
}


def recall_at_10(ranking, relevant_ids):
    """前十个结果位置内的唯一相关文档数 / 全部相关文档数。"""
    gold = set(relevant_ids)
    return len(gold.intersection(ranking[:10])) / len(gold) if gold else None


def stage_rankings(data):
    """只读取生产节点输出，不重写检索算法；同分保留生产顺序。"""
    hits = data["hits"]
    rrf = data["rrf_scores"]
    relevance = data["relevance_scores"]
    ids = {h["id"] for h in hits}
    selected = set(rrf)
    if (not selected <= ids or len(selected) != min(data["rrf_limit"], len(ids))
            or list(rrf) != sorted(rrf, key=rrf.get, reverse=True)
            or set(relevance) != selected):
        raise ValueError("RRF/精排候选集合、分数或排序不一致")
    for mapping in (rrf, relevance):
        if not all(math.isfinite(v) for v in mapping.values()):
            raise ValueError("排序分数不是有限值")
    if not all(0 <= v <= 1 for v in relevance.values()):
        raise ValueError("模型相关性分数超出范围")
    return {
        "bm25": [h["id"] for h in hits if "bm25" in h["channels"]],
        "dense": [h["id"] for h in hits if "semantic_recall" in h["channels"]],
        "rrf": list(rrf),
        "reranker": sorted(rrf, key=relevance.get, reverse=True),
    }


def evaluate_case(case, data):
    gold = case["relevant_ids"]
    row = dict(id=case["id"], query=case["query"], bucket=case.get("bucket"), relevant_ids=gold,
               status=data.get("status", "execution_error"), errors=list(data.get("errors", [])),
               recall10={stage: None for stage in STAGES}, top10={}, missing=[])
    if row["errors"] or row["status"] == "execution_error":
        row["errors"] = row["errors"] or ["执行失败"]
        return row
    try:
        rankings = stage_rankings(data)
        expected = "completed" if rankings["reranker"] else "empty"
        if row["status"] != expected:
            raise ValueError("检索状态与实际结果不一致")
        if case["corpus"] == "empty" and any(rankings.values()):
            raise ValueError("空语料返回了检索结果")
        row["top10"] = {stage: ids[:10] for stage, ids in rankings.items()}
        row["recall10"] = {stage: recall_at_10(ids, gold) for stage, ids in rankings.items()}
        row["missing"] = sorted(set(gold) - set(rankings["reranker"][:10]))
    except (ValueError, KeyError, TypeError) as exc:
        row["errors"].append(str(exc))
    return row


def summarize(records):
    # 同一批成功的可评分查询用于所有四组，避免各组分母不同。
    valid = [r for r in records if r["relevant_ids"] and not r["errors"]]
    expected = sum(bool(r["relevant_ids"]) for r in records)
    errors = sum(bool(r["errors"]) for r in records)
    scores = {stage: mean(r["recall10"][stage] for r in valid) if valid else None
              for stage in STAGES}
    complete = len(valid) == expected and errors == 0 and expected > 0
    deltas = None
    if complete:
        baseline = max(("bm25", "dense"), key=scores.get)
        deltas = {
            "baseline": baseline,
            "reranker_vs_baseline_pp": 100 * (scores["reranker"] - scores[baseline]),
            "reranker_vs_rrf_pp": 100 * (scores["reranker"] - scores["rrf"]),
        }
    return dict(total=len(records), expected=expected, measured=len(valid), errors=errors,
                empty_cases=sum(not r["relevant_ids"] and not r["errors"] for r in records),
                complete=complete, recall10=scores, deltas=deltas)


def summarize_buckets(records):
    """按已有 bucket 字段分组；旧 fixture 没有分桶时返回空字典。"""
    return {bucket: summarize([r for r in records if r.get("bucket") == bucket])
            for bucket in sorted({r["bucket"] for r in records if r.get("bucket")})}
