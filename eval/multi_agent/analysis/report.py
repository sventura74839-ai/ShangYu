"""写入第五阶段的可读报告和可追溯的配对明细。"""

import csv
import html
import json
import re

from ..judging.inputs import csv_text
from ..judging.schema import GROUPS, POINTS


def md(value):
    text = html.escape(" ".join(str(value).split()), quote=False)
    return re.sub(r"([\\|`*_\[\]])", r"\\\1", text)


def table_scores(metrics, delta):
    a, b = [metrics[g] for g in GROUPS]
    for label, hits, total, rate in [
        ("关键信息覆盖率", "covered", "points", "coverage"),
        ("冲突识别准确率", "conflict_correct", "cases", "conflict_accuracy"),
    ]:
        cells = [f"{r[hits]}/{r[total]}（{r[rate]:.1%}）" for r in (a, b)]
        yield f"| {label} | {cells[0]} | {cells[1]} | {delta[rate + '_pp']:+.2f} |"


def overview(stats, pairs, partial):
    final = stats["final"]
    a, b = [final[g] for g in GROUPS]
    different = [p["case_id"] for p in pairs if p["仅单智能体得分项"] or p["仅多智能体得分项"]]
    title = "单智能体与多智能体舆情研判对比" + ("（临时统计）" if partial else "")
    lines = [
        "# " + title, "",
        f"共纳入 **{len(pairs)}/{stats['total']} 道配对题**，其中 {stats['synthetic']} 道标记为合成题。"
        f"每题两份回答，裁判模型为 {md(stats['judge_model'])}。",
        "",
        f"两组有 **{len(different)} 道题**的逐项得分不同，"
        f"其余 {len(pairs) - len(different)} 道题的五项得分均相同。",
    ]
    if different:
        lines.append("得分不同的题号为 " + md("、".join(different)) + "。")
        if all(stats["automatic"][g][key] == 1 for g in GROUPS for key in ("coverage", "conflict_accuracy")):
            lines.append("两组自动评分均为满分，最终分差全部来自人工改分。")
    if stats["excluded"]:
        lines += ["", "本次排除的题目如下。", ""]
        lines.extend(f"- {md(cid)}　{md(why)}" for cid, why in stats["excluded"].items())
    if not stats["audit_available"]:
        lines += ["", "**尚无人工复核表，临时结果只采用已配对的自动分。**"]
    lines += [
        "", "## 合并人工评分后的结果", "",
        "| 指标 | 单智能体 A | 多智能体 B | B 减 A（百分点） |", "|---|---:|---:|---:|",
        *table_scores(final, stats["delta_pp"]), "",
        f"单智能体有 {a['flagged_outputs']} 份输出触发预警，多智能体有 {b['flagged_outputs']} 份。"
        "预警只提醒复核，不自动扣分。",
    ]
    return lines


def review_notes(stats, checks):
    final = stats["final"]
    lines = [
        "", "## 人工复核对结果的影响", "",
        f"共 {final['manual_rows']} 份回答填过人工分，其中 {sum(bool(r['改分']) for r in checks)} 份改变了自动分。"
        f"优先复核中还有 {final['priority_pending']} 份未填全。空白评分沿用自动分。", "",
        "| 仅用自动分 | 单智能体 A | 多智能体 B | B 减 A（百分点） |", "|---|---:|---:|---:|",
        *table_scores(stats["automatic"], stats["auto_delta_pp"]), "",
    ]
    for row in checks:
        if row["改分"]:
            lines.append(f"- {md(row['case_id'])}/{md(row['匿名编号'])}（{row['组别']}）　{md(row['改分'])}。")
    if stats["numeric_notes"] > 0:
        lines += ["", "复核表中有纯数字的 reason。该列用于填写理由，数字不计分，也无法说明改分依据。"]
    return lines


def pair_table(pairs):
    lines = ["", "## 逐题对比", "", "命中数按 K1 至 K4 累加。冲突得分 1 表示判断正确，0 表示判断错误。", "",
              "| 题号 | 场景 | A 命中 | B 命中 | A 冲突 | B 冲突 |", "|---|---|---:|---:|---:|"]
    for p in pairs:
        lines.append(f"| {md(p['case_id'])} | {md(p['场景'])} | {p['单智能体命中数']}/{len(POINTS)} "
                     f"| {p['多智能体命中数']}/{len(POINTS)} | {p['单智能体冲突得分']} | {p['多智能体冲突得分']} |")
    return lines


def error_notes(checks, batch):
    lines = ["", "## 失分与复核依据"]
    if not checks:
        lines += ["", "没有失分、改分或优先复核记录。"]
    for row in checks:
        cid = row["case_id"]
        lines += ["", f"### {md(cid)} · {row['组别']}（{md(row['匿名编号'])}）", "",
                  md(batch[0][cid]["query"]), "",
                  f"- 失分项为 {md(row['失分项'] or '无')}。", "- " + md(row["复核说明"])]
        if row["输出预警"]:
            lines.append("- 输出预警　" + md(row["输出预警"]))
        if row["失分项"]:
            lines += ["", "**失分项对应的评分标准**", ""]
            for point in batch[1][cid]["key_points"]:
                if point["point_id"] in row["失分项"].split("、"):
                    lines.append(f"- {md(point['point_id'])}　{md(point['text'])}")
            if row["冲突失分类型"]:
                lines.append("- 冲突判据　" + md(batch[1][cid]["conflict_reason"]))
                lines.append("- 判分记录　" + md(row["冲突失分类型"]))
        if row["改分"] or row["失分项"]:
            lines += ["", "**原回答摘录**", ""]
            for field in ["回答中的冲突", "回答中的综合研判"]:
                text = row[field]
                excerpt = text if len(text) <= 550 else text[:185] + " … " + text[-185:]
                lines += [f"{field}", "", "> " + md(excerpt), ""]
        if row["改分"]:
            lines.append("改分前的自动评语　" + md(row["自动评分原始理由"]))
    return lines


def markdown(report, batch, partial):
    lines = overview(report.stats, report.pairs, partial)
    lines += review_notes(report.stats, report.checks)
    lines += pair_table(report.pairs)
    lines += error_notes(report.checks, batch)
    lines += ["", "## 如何解读", "",
              "单智能体直接阅读两侧原文，多智能体先按来源生成摘要，再交给 Host 研判。"
              "两组使用相同题目，差值只描述本批次表现。"
              "逐项得分和预警可以定位待查回答，无法单独证明具体哪个环节导致了差异。"]
    return "\n".join(lines) + "\n"


def write_csv(path, rows, header):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_text(v) if isinstance(v, str) else v for k, v in row.items()})


def write_report(target, report, batch, partial=False):
    target.mkdir(parents=True, exist_ok=True)
    content = markdown(report, batch, partial)
    write_csv(target / "pairs.csv", report.pairs, list(report.pairs[0]))
    write_csv(target / "errors.csv", report.checks, report.check_fields)
    result = json.dumps(report.stats, ensure_ascii=False, indent=2)
    (target / "comparison.json").write_text(result + "\n", encoding="utf-8")
    (target / "summary.md").write_text(content, encoding="utf-8")
