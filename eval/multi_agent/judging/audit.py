"""人工复核表的写入和读取。人工分数和理由单独保存，便于追溯。"""

import csv
import random

from .inputs import csv_text
from .schema import SCORES


def export_audit(folder, batch, mapping, reviews):
    """抽检表只展示匿名答案。两组同题一起抽检，保留人工填写的分数。"""
    cases, gold, results = batch
    path = folder / "human_review.csv"
    if path.exists():
        return
    sample = set(random.sample(list(results), max(1, len(results) // 5)))
    keys = ["case_id", "group", "复核类型", "问题", "原始材料", "评分标准", "匿名研判", *SCORES, "reason", "输出预警"]
    with path.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(keys)
        for (cid, alias), review in sorted(reviews.items()):
            case, ref = cases[cid], gold[cid]
            answer = results[cid][mapping[cid][alias]]
            kind = "优先复核" if review["needs_review"] else ("随机抽检" if cid in sample else "可选")
            evidence = case["insight_evidence"] + case["media_evidence"]
            source = "\n".join(f"{e['evidence_id']} {e['text']}" for e in evidence)
            points = "\n".join(f"{p['point_id']} {p['text']}" for p in ref["key_points"])
            conflict = "有冲突" if ref["has_conflict"] else "无冲突"
            text = (f"共识　{' / '.join(answer['aligned_points']) or '无'}\n"
                    f"冲突　{' / '.join(answer['conflicts']) or '无'}\n"
                    f"证据审查　{answer['evidence_review']}\n综合研判　{answer['host_judgement']}")
            writer.writerow([csv_text(cid), alias, kind, "问题 " + case["query"], "材料\n" + source,
                             f"{points}\n{conflict}，{ref['conflict_reason']}", text,
                             *[""] * (len(SCORES) + 1), "；".join(review["output_warnings"])])


def read_audit(path, reviews):
    """按 (题号, 匿名组) 读取手填项。留空与手填 0 的含义不同。"""
    manual = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        header = reader.fieldnames or []
        required = {"case_id", "group", *SCORES}
        if not required.issubset(header) or len(set(header)) != len(header):
            raise ValueError("人工复核表缺少必要列或存在重名列，请保留原表头")
        for entry in reader:
            if None in entry or None in entry.values():
                raise ValueError(f"人工复核表第 {reader.line_num} 行列数异常")
            key = (entry["case_id"], entry["group"])
            if key not in reviews:
                key = (key[0].removeprefix("'"), key[1])
            if key not in reviews or key in manual:
                raise ValueError(f"人工复核题号或组别错误、重复：{key}")
            scores = {}
            for name in SCORES:
                value = entry[name].strip()
                if value not in ("", "0", "1"):
                    raise ValueError(f"{key} 的 {name} 请填 0、1 或留空")
                if value:
                    scores[name] = int(value)
            manual[key] = (scores, entry.get("reason", "").strip())
    if manual.keys() != reviews.keys():
        raise ValueError(f"人工复核表有缺行：{sorted(reviews.keys() - manual.keys())}")
    return manual
