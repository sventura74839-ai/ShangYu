"""链路二。仅实际评分时需要模型服务。"""

import asyncio

from .audit import export_audit
from .checks import flag_output
from .inputs import encode
from .records import open_mapping, read_reviews
from .schema import PROMPT, SCORES, Verdict


async def judge_one(client, case, ref, answer):
    """只发一份匿名答案。规则初判不提供给裁判，避免引导评分。"""
    label = bool(answer["conflicts"])
    label_match = label == ref["has_conflict"]
    payload = {"case": case, "gold": ref, "answer": answer}
    verdict = await client.generate_object(PROMPT, encode(payload), Verdict)
    semantic = verdict.conflict_semantic
    return flag_output({
        **verdict.model_dump(),
        "predicted_conflict": label,
        "label_match": label_match,
        "conflict_correct": int(label_match and semantic == 1),
    }, answer)


async def score(batch, folder, client, role, all_cases):
    cases, gold, results = batch
    saved = open_mapping(folder, batch, role, client)
    mapping = saved["mapping"]
    reviews = read_reviews(folder, mapping, results)
    ids = results.keys() if all_cases else ["C01"]
    if (folder / "human_review.csv").exists() and len(reviews) != 2 * len(results):
        raise ValueError("已有人工表但自动评分不完整。请先检查评分文件是否受损。")
    with (folder / "review.jsonl").open("a", encoding="utf-8") as file:
        for cid in ids:
            for alias, group in mapping[cid].items():
                if (cid, alias) in reviews:
                    continue
                print(f"裁判评分 {cid} / {alias}", flush=True)
                scores = await judge_one(client, cases[cid], gold[cid], results[cid][group])
                row = {"case_id": cid, "group": alias, **scores}
                print(encode(row), file=file, flush=True)
                reviews[cid, alias] = row
    for (cid, alias), row in reviews.items():
        if cid in ids and row["output_warnings"]:
            print(f"优先复核 {cid} / {alias}", "；".join(row["output_warnings"]))
    if not all_cases:
        for alias in "XY":
            row = reviews["C01", alias]
            print(f"C01 / {alias}", {name: row[name] for name in SCORES}, row["reason"])
    if len(reviews) == 2 * len(results):
        export_audit(folder, batch, mapping, reviews)
    print(f"已保存 {len(reviews)} 份评分，目录 {folder}")
    return saved, reviews


def run_scoring(batch, folder, args):
    """加载项目模型并启动试评或全量盲评。"""
    if not args.all and "C01" not in batch[2]:
        raise ValueError("未找到 C01，请确认批次")
    from engines.common.retries import retry_config
    retry_config.max_retries = 0
    client = judge_client(args.role)
    asyncio.run(score(batch, folder, client, args.role, args.all))


def judge_client(role):
    from engines.common.llm import LLMClient
    client = LLMClient.from_role(role)
    if not client.model_name:
        raise ValueError(f"请先在 .env 配置 {role} 对应的模型")
    print("裁判模型", client.model_name)
    return client
