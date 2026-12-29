"""链路一。检测异常并导出诊断表，预警只影响复核顺序。"""

import csv
import re
from difflib import SequenceMatcher

from .inputs import csv_text
from .schema import GROUPS

# 简短舆情研判的预警阈值，两组共用。长报告应根据任务调整。
MAX_ITEMS = 12
MAX_CHARS = 3000
SIMILARITY = 0.90
GENERATION_TRACE = re.compile(
    r"</?(?:think|tool_call|function_call)>|<\|[^<>\n]{1,40}\|>"
    r"|\b(?:SectionJudgement|tool[ _-]?(?:calls?|invocation)|final clean response)\b"
    r"|(?:^|\n)\s*(?:aligned_points|conflicts|host_judgement|evidence_review)\s*(?:\([^)]*\))?\s*[:：]"
    r"|(?:现在|接下来|准备)(?:开始)?(?:调用工具|输出最终(?:答案|结果))", re.I
)


def repeated_pair(parts):
    """同字段内只报告第一对重复项。精确匹配扫全量，近似比较限制规模。"""
    seen = {}
    candidates = []
    for i, text in enumerate(parts, 1):
        key = re.sub(r"[\W_]+", "", text.casefold())
        if len(key) < 8:
            continue
        if key in seen:
            return seen[key], i
        seen[key] = i
        if not 12 <= len(key) <= 512 or len(candidates) >= 100:
            continue
        match = SequenceMatcher(None, "", key, autojunk=False)
        for j, other in candidates:
            match.set_seq1(other)
            if match.quick_ratio() >= SIMILARITY and match.ratio() >= SIMILARITY:
                return j, i
        candidates.append((i, key))


def check_output(answer):
    """检查内容异常。列表按条目比较，段落按句子比较，位置从 1 开始。"""
    warnings = []
    size = 0
    for field in ("aligned_points", "conflicts", "evidence_review", "host_judgement"):
        value = answer[field]
        if isinstance(value, list):
            parts, unit = value, "条"
            size += sum(map(len, value))
            if len(parts) > MAX_ITEMS:
                warnings.append(f"长度异常：{field} 有 {len(parts)} 条，超过 {MAX_ITEMS} 条")
        else:
            parts = [s for s in re.split(r"[。！？!?\n]+", value) if s.strip()]
            unit = "句"
            size += len(value)
        pair = repeated_pair(parts)
        if pair:
            warnings.append(f"疑似重复：{field} 第 {pair[0]}、{pair[1]} {unit}")
        traces = [i for i, part in enumerate(parts, 1) if GENERATION_TRACE.search(part)]
        if traces:
            warnings.append(f"生成痕迹：{field} 共 {len(traces)} {unit}，首处在第 {traces[0]} {unit}")
    if size > MAX_CHARS:
        warnings.append(f"长度异常：正文共 {size} 字符，超过 {MAX_CHARS} 字符")
    return warnings


def flag_output(review, answer):
    """本地标记优先复核，旧评分也可复用，规则提示不发给裁判。"""
    warnings = check_output(answer)
    disagreement = review["label_match"] != bool(review["conflict_semantic"])
    needs_review = review["uncertain"] or disagreement or bool(warnings)
    return {**review, "output_warnings": warnings, "needs_review": needs_review}


def export_checks(folder, results, pairs=None):
    """单独检查时计算预警，联合运行时复用已评分记录的预警。"""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "output_checks.csv"
    flagged = 0
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["case_id", "group", "共识条数", "冲突条数", "检查结果", "复核原因"])
        for cid, row in results.items():
            for group in GROUPS:
                answer = row[group]
                if pairs is None:
                    warnings = check_output(answer)
                else:
                    warnings = pairs[cid][group]["auto"]["output_warnings"]
                reasons = "；".join(warnings)
                if warnings:
                    flagged += 1
                    print(f"{cid} / {group}  {reasons}")
                writer.writerow([csv_text(cid), group, len(answer["aligned_points"]), len(answer["conflicts"]),
                                 "建议复核" if warnings else "未触发规则", reasons])
    print(f"输出异常预警 {flagged}/{len(results) * len(GROUPS)} 份，检查明细 {path}")
