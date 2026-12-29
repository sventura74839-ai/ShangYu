"""统一评测入口。在线模式才加载模型。离线回算与第五阶段共用同一个发布函数。"""

import hashlib
import json
from pathlib import Path

from .judging.inputs import RUNS, encode, load_dataset
from .judging.scoring import judge_client, score
from .judging.summary import load_evaluation
from .metrics import publish, rebuild


def check_run(directory, dataset, runner, client, role, resume):
    """续跑时核对题库、两组模型和提示词。持久化信息不含密钥、地址或原始提示词。"""
    from engines.prompts.host import HOST_SECTION_JUDGE_SYSTEM_PROMPT, HOST_SECTION_JUDGE_USER_PROMPT
    from .judging.schema import PROMPT

    prompts = [runner.SINGLE_PROMPT, runner.INSIGHT_SECTION_SUMMARY_SYSTEM_PROMPT,
               runner.MEDIA_SECTION_SUMMARY_SYSTEM_PROMPT, HOST_SECTION_JUDGE_SYSTEM_PROMPT,
               HOST_SECTION_JUDGE_USER_PROMPT, PROMPT]
    config = {
        "dataset_and_prompts_sha256": hashlib.sha256(encode([dataset, prompts]).encode()).hexdigest(),
        "generator": [runner.llm.model_provider_name, runner.llm.model_name],
        "judge": [role, client.model_provider_name, client.model_name],
    }
    path = directory / "run.json"
    if resume:
        if not path.is_file():
            raise ValueError("此批次没有统一入口生成的 run.json。旧批次可用 --run 离线汇总。")
        if json.loads(path.read_text(encoding="utf-8")) != config:
            raise ValueError("题库、提示词或模型配置已变化，不能混入同一批次")
    else:
        path.write_text(encode(config), encoding="utf-8")


async def run_pipeline(*, run=None, new=False, resume=None, pause=False, role="host", output=None):
    """默认离线回算。new 开始新实验，resume 恢复指定实验，pause 在解盲前返回。"""
    if sum([new, run is not None, resume is not None]) > 1:
        raise ValueError("new、run、resume 只能选一种")
    if not new and resume is None:
        if pause or role != "host":
            raise ValueError("只有新实验和续跑可设置 pause 或 role")
        return rebuild(run, output)

    if output is not None:
        raise ValueError("在线流程固定写入同批次的 judge 目录，--output 仅用于离线读取已有评分")
    print("[1/5] 校验题库和评分标准")
    cases, gold = load_dataset()
    from . import runner
    from engines.common.retries import retry_config

    client = judge_client(role)
    directory = runner.new_run() if new else run_directory(resume)
    check_run(directory, (cases, gold), runner, client, role, not new)
    folder = directory / "judge"
    print("当前批次", directory, flush=True)
    previous = retry_config.max_retries
    try:
        retry_config.max_retries = 0
        print("[2–3/5] 生成并逐题保存两组回答")
        results = await runner.generate(cases, directory / "results.jsonl")
        batch = cases, gold, results
        print("[4/5] 盲评、检测输出异常并生成复核表")
        scored = await score(batch, folder, client, role, True)
    finally:
        retry_config.max_retries = previous
    if pause:
        print("请在复核表内评分并保存", folder / "human_review.csv")
        print(f'完成后执行 python -m eval.multi_agent --run "{directory.resolve()}"')
        return {"status": "awaiting_review", "folder": str(folder)}
    data = load_evaluation(folder, batch, scored=scored)

    print("[5/5] 分组汇总、逐题对比和导出")
    return publish(folder, batch, data)


def run_directory(run):
    directory = Path(run)
    if not directory.is_dir():
        directory = RUNS / directory
    if not directory.is_dir():
        raise ValueError(f"找不到要续跑的批次 {run}")
    return directory
