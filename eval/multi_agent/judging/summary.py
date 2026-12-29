"""链路三。读取同批评分，按单元格合并、还原组别，统一计算第四和第五阶段指标。"""

import json
from dataclasses import dataclass
from pathlib import Path

from .audit import read_audit
from .records import open_mapping, read_reviews
from .schema import GROUPS, POINTS, SCORES


@dataclass
class Evaluation:
    # pairs[题号][真实组别] 同时保留原始分、手填项和最终分。
    pairs: dict
    excluded: dict
    config: dict
    audit_available: bool


def load_evaluation(folder: Path, batch, *, partial=False, scored=None):
    """默认要求完整批次。仅显式临时分析时允许缺题或未生成复核表。"""
    cases, _, results = batch
    if scored is None:
        saved = open_mapping(folder, batch)
        reviews = read_reviews(folder, saved["mapping"], results)
    else:
        # 同一进程刚完成盲评，直接沿用本轮的标记和打分。
        saved, reviews = scored
    mapping = saved["mapping"]
    if not partial and len(reviews) != 2 * len(cases):
        raise ValueError("评分尚未完成，请先运行 --all")

    path = folder / "human_review.csv"
    if not path.exists() and not partial:
        raise ValueError("缺少 human_review.csv，请核对评分目录或用 --all 补齐复核表")
    manual = read_audit(path, reviews) if path.exists() else {}
    pairs, excluded = {}, {}
    for cid in sorted(cases):
        if cid not in results:
            excluded[cid] = "缺少成对回答"
            continue
        missing = [alias for alias in "XY" if (cid, alias) not in reviews]
        if missing:
            excluded[cid] = "缺少匿名评分 " + "、".join(missing)
            continue
        pairs[cid] = {}
        for alias, group in mapping[cid].items():
            auto = reviews[cid, alias]
            scores, note = manual.get((cid, alias), ({}, ""))
            pairs[cid][group] = {
                "auto": auto, "manual": scores, "note": note,
                "final": {key: scores.get(key, auto[key]) for key in SCORES},
            }
    if not pairs:
        raise ValueError("无可统计的完整配对，请先完成至少一题的两份评分")
    return Evaluation(pairs, excluded, saved["config"], path.exists())


def calculate_metrics(pairs, source="final"):
    """只用已配对的题。指定 auto 可对照人工复核前的结果。"""
    records = [record for pair in pairs.values() for record in pair.values()]
    metrics = {
        "manual_rows": sum(bool(r["manual"]) for r in records),
        "priority_pending": sum(
            r["auto"]["needs_review"] and len(r["manual"]) < len(SCORES) for r in records
        ),
    }
    for group in GROUPS:
        rows = [pair[group] for pair in pairs.values()]
        n = len(rows)
        total = len(POINTS) * n
        hits = sum(r[source][point] for r in rows for point in POINTS)
        correct = sum(r[source]["conflict_correct"] for r in rows)
        metrics[group] = dict(
            cases=n, covered=hits, points=total, conflict_correct=correct,
            coverage=hits / total, conflict_accuracy=correct / n,
            flagged_outputs=sum(bool(r["auto"]["output_warnings"]) for r in rows),
        )
    return metrics


def summarize(folder: Path, batch):
    """保留原有 metrics.json 的字段和计算口径。"""
    data = load_evaluation(folder, batch)
    return save_metrics(folder, calculate_metrics(data.pairs))


def save_metrics(folder, metrics):
    """仅展示和写入已有统计，确保两个 JSON 的最终指标一致。"""
    print(f"共 {2 * metrics[GROUPS[0]]['cases']} 份答案，{metrics['manual_rows']} 份含人工判分，"
          f"优先复核中尚未填全 {metrics['priority_pending']} 份。")
    for group in GROUPS:
        row = metrics[group]
        print(f"{group}  关键信息覆盖率 {row['covered']}/{row['points']} = {row['coverage']:.1%}，"
              f"冲突识别准确率 {row['conflict_correct']}/{row['cases']} = {row['conflict_accuracy']:.1%}，"
              f"输出预警 {row['flagged_outputs']} 份")
    (folder / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics
