"""第五阶段入口。在项目根目录运行 python -m eval.multi_agent.metrics。"""

import argparse
import csv
from pathlib import Path

from .analysis.compare import analyze
from .analysis.report import write_report
from .judging.inputs import add_paths, load_batch, locate
from .judging.summary import load_evaluation, save_metrics
from .judging.checks import export_checks


def main():
    parser = argparse.ArgumentParser(description="按题配对并生成对比报告。报告还原组别，建议盲评结束后运行。")
    add_paths(parser)
    parser.add_argument("--partial", action="store_true", help="仅临时统计已有完整配对，单独保存到 partial 子目录")
    args = parser.parse_args()
    try:
        rebuild(args.run, args.output, partial=args.partial)
    except (ValueError, OSError, csv.Error, KeyError) as exc:
        parser.error(str(exc))


def rebuild(run=None, output=None, *, partial=False):
    """回算旧批次，复用原始评分。只读题库、回答与复核记录。"""
    path, folder = locate(run, Path(output) if output else None)
    print("离线批次", path)
    batch = load_batch(path, full=not partial)
    data = load_evaluation(folder, batch, partial=partial)
    return publish(folder, batch, data, partial=partial)


def publish(folder, batch, data, *, partial=False):
    """一套计算结果同时生成基础统计、配对报告与预警表。"""
    report = analyze(data, batch)
    stats = report.stats
    target = folder / "partial" if partial else folder
    if not partial:
        export_checks(folder, batch[2], data.pairs)
        save_metrics(folder, stats["final"])
    write_report(target, report, batch, partial)
    delta = stats["delta_pp"]
    print(f"实际配对 {stats['paired']}/{stats['total']} 题，以下为多智能体减单智能体。")
    print(f"覆盖率差 {delta['coverage_pp']:+.2f} 个百分点，"
          f"冲突识别准确率差 {delta['conflict_accuracy_pp']:+.2f} 个百分点。")
    print("报告", target / "summary.md")
    if not stats["final"]["manual_rows"]:
        print("尚无人工评分，本次结果仅采用自动分。")
    return {"status": "reported", "folder": str(target), "stats": stats}


if __name__ == "__main__":
    main()
