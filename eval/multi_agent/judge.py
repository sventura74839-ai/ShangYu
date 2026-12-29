"""第四阶段，对同一题的两份章节研判分别盲评。

在项目根目录运行，默认使用最新的多智能体批次，可追加 --run 批次目录名。
    python -m eval.multi_agent.judge --check    # 本地检查整批数据，生成 output_checks.csv
    python -m eval.multi_agent.judge            # 先看 C01 的匿名评分
    python -m eval.multi_agent.judge --all      # 复用已完成的评分
    python -m eval.multi_agent.judge --summary  # 按组汇总，人工 0/1 优先

默认用 Host 模型作裁判。可在试评和全量评分时均指定 --role media 等其他已配置角色。
评分存放在批次下的 judge 目录。复核时只看 human_review.csv，保留题号和 X/Y。
K1～K4 表示对应要点是否覆盖，conflict_correct 表示判断是否正确。留空沿用自动分。
输出异常只提示复核，不删改回答、不自动扣分。output_checks.csv 含真实组别，盲评时请勿参考。
"""

import argparse
import csv

# 保留旧模块常用的函数导入路径，业务逻辑放在 judging 子包。
from .judging.audit import export_audit
from .judging.checks import check_output, export_checks, flag_output, repeated_pair
from .judging.inputs import add_paths, encode, fingerprint, load_batch, read_index, resolve_paths
from .judging.records import prepare_blind_run, read_reviews
from .judging.schema import Answer, GROUPS, POINTS, PROMPT, SCORES, Verdict
from .judging.scoring import judge_one, run_scoring, score
from .judging.summary import summarize


def main():
    parser = argparse.ArgumentParser(description="默认试评 C01 的两份答案，重复执行会跳过已评分项。")
    add_paths(parser)
    parser.add_argument("--role", choices=["host", "media", "insight", "report"], default="host",
                        help="借用哪个角色的模型配置，默认 host。所有角色均使用独立裁判提示词。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只检查全量输入，不调用模型")
    mode.add_argument("--all", action="store_true", help="评测全部题目")
    mode.add_argument("--summary", action="store_true", help="从评分目录汇总两项指标，不调用模型")
    args = parser.parse_args()

    try:
        path, folder = resolve_paths(args)
        print("批次文件", path)
        batch = load_batch(path, full=args.check or args.all or args.summary)
        if args.check:
            export_checks(folder, batch[2])
        elif args.summary:
            summarize(folder, batch)
        else:
            run_scoring(batch, folder, args)
    except (FileNotFoundError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
