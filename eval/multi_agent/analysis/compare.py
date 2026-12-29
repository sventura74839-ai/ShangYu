"""按题比较 A 单智能体和 B 多智能体。只描述分数与记录能支持的差异。"""

from dataclasses import dataclass

from ..judging.schema import GROUPS, POINTS, SCORES
from ..judging.summary import calculate_metrics

NAMES = {"single_agent": "单智能体", "multi_agent": "多智能体"}


@dataclass
class Comparison:
    stats: dict
    pairs: list[dict]
    checks: list[dict]
    check_fields: list[str]


def changes(record):
    return [f"{k} {record['auto'][k]}→{v}" for k, v in record["manual"].items()
            if record["auto"][k] != v]


def reason(record):
    """人工改判后，原自动评语不能解释最终的扣分。"""
    note = record["note"]
    if note and note not in {"0", "1"}:
        return "人工备注为“" + note + "”"
    if changes(record):
        return "人工改分未附文字理由，需逐项核对原回答。"
    return "自动评语为“" + record["auto"]["reason"] + "”"


def compare_pair(cid, pair, gold):
    single, multi = [pair[group]["final"] for group in GROUPS]
    a = sum(single[p] for p in POINTS)
    b = sum(multi[p] for p in POINTS)
    ca, cb = single["conflict_correct"], multi["conflict_correct"]
    return {
        "case_id": cid, "场景": gold.get("scenario", ""),
        "单智能体命中数": a, "多智能体命中数": b, "命中数差": b - a,
        "单智能体冲突得分": ca, "多智能体冲突得分": cb, "冲突得分差": cb - ca,
        "仅单智能体得分项": "、".join(k for k in SCORES if single[k] > multi[k]),
        "仅多智能体得分项": "、".join(k for k in SCORES if multi[k] > single[k]),
        "共同失分项": "、".join(k for k in SCORES if single[k] == multi[k] == 0),
    }


def inspect_answer(cid, group, record, ref, answer):
    """一份回答最多一行。保留原始分、最终分、依据、预警，方便复查。"""
    auto, final = record["auto"], record["final"]
    lost = [k for k in SCORES if final[k] == 0]
    failed = [p["point_id"] + " " + p["text"] for p in ref["key_points"]
              if p["point_id"] in lost]
    conflict = ""
    if not final["conflict_correct"]:
        if auto["conflict_correct"]:
            conflict = "人工改判为错，具体原因需核对"
        elif not answer["conflicts"] and ref["has_conflict"]:
            conflict = "标准有冲突，回答的冲突列表为空"
        elif answer["conflicts"] and not ref["has_conflict"]:
            conflict = "标准无冲突，回答列出了冲突"
        else:
            conflict = "冲突标签一致，语义判分未通过"
        failed.append("冲突判据 " + ref["conflict_reason"])
    return {
        "case_id": cid, "组别": NAMES[group], "匿名编号": auto["group"],
        "需优先复核": bool(auto["needs_review"]), "失分项": "、".join(lost), "冲突失分类型": conflict,
        "对应评分标准": " / ".join(failed),
        "回答中的冲突": " / ".join(answer["conflicts"]) or "空列表",
        "回答中的综合研判": answer["host_judgement"],
        "人工填写项": "、".join(record["manual"]), "改分": "、".join(changes(record)),
        "复核说明": reason(record), "自动评分原始理由": auto["reason"],
        "人工备注原文": record["note"], "输出预警": "；".join(auto["output_warnings"]),
        **{f"自动_{k}": auto[k] for k in SCORES},
        **{f"最终_{k}": final[k] for k in SCORES},
    }


def differences(metrics):
    a, b = [metrics[group] for group in GROUPS]
    # 从整数差计算，避免对两个已经舍入的百分比相减。
    return {
        "coverage_pp": round(100 * (b["covered"] - a["covered"]) / a["points"], 6),
        "conflict_accuracy_pp": round(100 * (b["conflict_correct"] - a["conflict_correct"]) / a["cases"], 6),
    }


def analyze(data, batch):
    cases, gold, results = batch
    pairs, checks = [], []
    for cid, pair in data.pairs.items():
        pairs.append(compare_pair(cid, pair, gold[cid]))
        for group in GROUPS:
            row = inspect_answer(cid, group, pair[group], gold[cid], results[cid][group])
            checks.append(row)

    final = calculate_metrics(data.pairs)
    auto = calculate_metrics(data.pairs, "auto")
    stats = {
        "numeric_notes": sum(r["人工备注原文"] in {"0", "1"} for r in checks),
        "paired": len(pairs), "total": len(cases), "excluded": data.excluded,
        "synthetic": sum(cases[cid].get("is_synthetic") is True for cid in data.pairs),
        "audit_available": data.audit_available, "judge_model": data.config.get("model", "未记录"),
        "input_sha256": data.config["sha256"],
        "final": final, "delta_pp": differences(final),
        "automatic": {group: auto[group] for group in GROUPS}, "auto_delta_pp": differences(auto),
    }
    # 即使整批无错误也保留统一的 CSV 表头。
    fields = list(checks[0])
    issues = [r for r in checks if r["失分项"] or r["改分"] or r["需优先复核"]]
    return Comparison(stats, pairs, issues, fields)
