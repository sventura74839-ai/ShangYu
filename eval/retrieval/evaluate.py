"""检索评测入口：固定 Recall@10，四组同数据对比。"""
import argparse
from datetime import datetime
from pathlib import Path

from .metrics import (STAGES, content_hash, evaluate_case, load_rows, save_json,
                      summarize, summarize_buckets, validate_dataset, write_rows)
from .runner import run_worker

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("fixture", "events"), default="events")
    parser.add_argument("--milvus", action="store_true", help="使用本地 Milvus 和真实 BGE 模型")
    parser.add_argument("--check-data", action="store_true", help="仅检查评测数据")
    parser.add_argument("--allow-unreviewed", action="store_true", help="允许未复核事件初测")
    parser.add_argument("--limit", type=int, help="仅测试前 N 条查询")
    parser.add_argument("--timeout", type=int, default=300, help="每条查询超时秒数")
    args = parser.parse_args()
    try:
        if args.timeout < 1 or (args.limit is not None and args.limit < 1):
            raise ValueError("timeout 和 limit 必须为正整数")
        dataset = ROOT / "datasets" / args.dataset
        cases, corpus = (load_rows(dataset / name) for name in ("cases.jsonl", "corpus.jsonl"))
        counts = validate_dataset(cases, corpus, args.dataset)
        cases = cases[:args.limit]
        if args.check_data:
            print(f"{args.dataset}: {counts}；本次选择 {len(cases)} 条")
            return 0
        if args.dataset == "events" and not args.milvus:
            raise ValueError("真实事件必须使用 --milvus")
        provisional = args.dataset == "fixture" or any(not c["reviewed"] for c in cases)
        if args.dataset == "events" and provisional and not args.allow_unreviewed:
            raise ValueError("事件标签尚未复核，仅初测请加 --allow-unreviewed")

        from engines.contracts.settings import get_settings
        s = get_settings()
        protocol = dict(dataset=args.dataset, dataset_hash=content_hash(cases, corpus),
                        mode="milvus" if args.milvus else "fixture_replay", top_k=10,
                        recall_limit=s.INSIGHT_RECALL_TOP_K, rrf_limit=s.INSIGHT_VECTOR_TOP_K,
                        date_filter_days=0, timeout=args.timeout, provisional=provisional,
                        ranking_endpoint="reranker", heat_fusion=False)
        if args.milvus:
            protocol.update(embedding=Path(s.INSIGHT_EMBEDDING_MODEL).name,
                            reranker=Path(s.reranker_model).name,
                            embedding_device=s.INSIGHT_EMBEDDING_DEVICE,
                            reranker_device=s.INSIGHT_RERANKER_DEVICE or s.INSIGHT_EMBEDDING_DEVICE or "cpu")
        folder = ROOT.parent / "runs" / "retrieval" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder.mkdir(parents=True)
        save_json(folder / "config.json", {"protocol": protocol})
        write_rows(folder / "cases.jsonl", cases)
        write_rows(folder / "corpus.jsonl", corpus)
        data = run_worker(folder, args.timeout, cases, args.milvus)
        records = [evaluate_case(c, data[c["id"]]) for c in cases]
        stats = summarize(records)
        stats["buckets"] = summarize_buckets(records)
        write_rows(folder / "results.jsonl", records)
        save_json(folder / "metrics.json", stats)
        report = make_report(protocol, stats, records)
        (folder / "summary.md").write_text(report, encoding="utf-8")
        print(report)
        print("结果目录：", folder)
        return int(not stats["complete"])
    except (OSError, ValueError, KeyError, ModuleNotFoundError) as exc:
        parser.error(str(exc))


def make_report(protocol, stats, records):
    label = ("模拟回放（非真实检索）" if protocol["mode"] != "milvus" else
             "合成语料实测" if protocol["dataset"] == "fixture" else
             "真实事件初测（标签未复核）" if protocol["provisional"] else
             "真实事件固定语料实测（标签已复核）")
    lines = [f"# Recall@10 检索评测：{label}", "",
             f"有效可评分查询：{stats['measured']}/{stats['expected']}；空集检查：{stats['empty_cases']}。",
             "仅代表本批固定语料，不代表生产全库。评测截止于纯 BGE-Reranker，不含热度排序。", "",
             "| 实验组 | Recall@10 |", "|---|---:|"]
    for stage, title in STAGES.items():
        score = stats["recall10"][stage]
        lines.append(f"| {title} | {'未测' if score is None else f'{score:.2%}'} |")
    if stats["complete"]:
        delta = stats["deltas"]
        lines += ["", f"纯 Reranker 方案相对较强单路基线（{STAGES[delta['baseline']]}）：{delta['reranker_vs_baseline_pp']:+.2f} 个百分点。",
                  f"Reranker 相对 RRF：{delta['reranker_vs_rrf_pp']:+.2f} 个百分点。"]
    else:
        lines += ["", "本批没有可评分的查询，无法计算提升值。"]
    if stats.get("buckets"):
        lines += ["", "## 分桶 Recall@10", "",
                  "| 桶 | 有效/应测 | " + " | ".join(STAGES.values()) + " |",
                  "|---|---:|" + "---:|" * len(STAGES)]
        for bucket, item in stats["buckets"].items():
            values = ["未测" if item["recall10"][stage] is None else
                      f"{item['recall10'][stage]:.2%}" for stage in STAGES]
            lines.append(f"| {bucket} | {item['measured']}/{item['expected']} | " + " | ".join(values) + " |")
    misses = [record for record in records if record["missing"]]
    if misses:
        lines += ["", "## Reranker 前十遗漏"]
        for record in misses:
            lines.append(f"- {record['id']}：{record['missing']}")
    return "\n".join(lines) + "\n"



if __name__ == "__main__":
    raise SystemExit(main())
