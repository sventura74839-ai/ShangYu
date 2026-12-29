"""链路二、三共享的匿名映射与自动评分记录。"""

import json
import random

from .checks import flag_output
from .inputs import encode, fingerprint
from .schema import GROUPS, SCORES


def validate_mapping(mapping, results):
    if mapping.keys() != results.keys():
        raise ValueError("匿名映射与回答题号不同，请核对批次")
    for cid, pair in mapping.items():
        if set(pair) != {"X", "Y"} or set(pair.values()) != set(GROUPS):
            raise ValueError(f"{cid} 的 X/Y 必须分别对应两个不同的组")
    return mapping


def prepare_blind_run(folder, batch, role, client):
    return open_mapping(folder, batch, role, client)["mapping"]


def open_mapping(folder, batch, role=None, client=None):
    """离线只读，在线新建或验证。返回配置与映射，供后续直接复用。"""
    digest = fingerprint(batch)
    config = {"sha256": digest}
    if client is not None:
        config.update(role=role, model=client.model_name, provider=client.model_provider_name)
    mapping_file = folder / "mapping.json"
    if mapping_file.exists():
        saved = json.loads(mapping_file.read_text(encoding="utf-8-sig"))
        if any(saved["config"].get(k) != v for k, v in config.items()):
            raise ValueError("输入、裁判或提示词已变化。请用 --output 指定新的评分目录。")
        validate_mapping(saved["mapping"], batch[2])
        return saved
    if client is None:
        raise ValueError("缺少 mapping.json，请确认批次和评分目录")
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "review.jsonl").exists() or (folder / "human_review.csv").exists():
        raise ValueError("已有评分但找不到映射文件，请使用新的评分目录")
    rng = random.SystemRandom()
    mapping = {cid: dict(zip("XY", rng.sample(GROUPS, 2))) for cid in batch[2]}
    saved = {"config": config, "mapping": mapping}
    with mapping_file.open("x", encoding="utf-8") as stream:
        stream.write(encode(saved))
    return saved


def read_reviews(folder, mapping, results):
    rows = {}
    file = folder / "review.jsonl"
    if file.exists():
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            row = json.loads(line)
            cid, alias = row["case_id"], row["group"]
            if cid not in mapping or alias not in mapping[cid] or (cid, alias) in rows:
                raise ValueError(f"匿名评分编号无效或重复：{cid} / {alias}")
            for field in SCORES:
                if type(row.get(field)) is not int or row[field] not in (0, 1):
                    raise ValueError(f"{cid}/{alias} 自动评分 {field} 需要 0 或 1")
            rows[cid, alias] = flag_output(row, results[cid][mapping[cid][alias]])
    return rows
