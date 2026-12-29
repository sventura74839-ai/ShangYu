"""在项目根目录执行 python -m eval.multi_agent --help。"""

import argparse
import asyncio
import csv
from pathlib import Path

from .pipeline import run_pipeline


def main():
    parser = argparse.ArgumentParser(description="统一评测入口。默认仅离线汇总最新批次，不发起模型请求。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--new", action="store_true", help="新建全量实验，调用回答和裁判模型")
    mode.add_argument("--resume", metavar="批次", help="补齐统一入口未完成的实验，可能调用模型")
    mode.add_argument("--run", metavar="批次", help="只在本地汇总，接受批次名、目录或 results.jsonl")
    parser.add_argument("--pause", action="store_true", help="在线评分结束后停在人工盲评表，暂不生成真实组别报告")
    parser.add_argument("--role", default="host", choices=["host", "media", "insight", "report"],
                        help="在线裁判使用的角色配置")
    parser.add_argument("--output", type=Path, help="离线模式下已有的自定义评分目录")
    try:
        asyncio.run(run_pipeline(**vars(parser.parse_args())))
    except (OSError, ValueError, KeyError, csv.Error, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
