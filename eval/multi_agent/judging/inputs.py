"""定位实验批次，校验三份输入，并计算与旧版一致的数据指纹。"""

import hashlib
import json
from pathlib import Path

from .schema import POINTS, GROUPS, PROMPT, Answer

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "datasets"
RUNS = BASE.parent / "runs" / "multi_agent"


def add_paths(parser):
    parser.add_argument("--run", help="批次名、批次目录或 results.jsonl 路径，默认取最新批次")
    parser.add_argument("--output", type=Path, help="评分目录，默认使用批次下的 judge 目录")


def resolve_paths(args):
    return locate(args.run, args.output)


def locate(run=None, output=None):
    if run:
        path = Path(run)
        if not path.exists():
            path = RUNS / path
        if path.is_dir():
            path = path / "results.jsonl"
    else:
        path = max(RUNS.glob("*/results.jsonl"), key=lambda f: f.parent.name, default=None)
    if not path or not path.is_file():
        raise ValueError("找不到 results.jsonl，请用 --run 指定结果文件")
    folder = output or path.parent / "judge"
    return path, folder


def read_index(path: Path) -> dict:
    """按 case_id 对齐文件，禁止重复题号静默覆盖。"""
    rows = {}
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            row = json.loads(line)
            cid = row.get("case_id")
            if not isinstance(cid, str) or not cid.strip() or cid in rows:
                raise ValueError(f"{path.name} 第 {number} 行题号为空或重复：{cid}")
            rows[cid] = row
    if not rows:
        raise ValueError(f"{path} 为空，请确认第三阶段已写入答案")
    return rows


def load_dataset():
    """先检查题目、答案、证据引用，再允许发起模型请求。"""
    cases = read_index(DATA / "cases.jsonl")
    gold = read_index(DATA / "gold.jsonl")
    if cases.keys() != gold.keys():
        raise ValueError(f"题目与标准答案不对应：{cases.keys() ^ gold.keys()}")
    for cid, case in cases.items():
        ref = gold[cid]
        if not case["section_key"].strip() or not case["section_title"].strip():
            raise ValueError(f"{cid} 缺少章节标识或标题")
        ids = [p["point_id"] for p in ref["key_points"]]
        evidence = case["insight_evidence"] + case["media_evidence"]
        sources = {e["evidence_id"] for e in evidence}
        if (sorted(ids) != list(POINTS) or type(ref["has_conflict"]) is not bool
                or not ref["conflict_reason"].strip()
                or bool(ref["conflict_evidence_ids"]) != ref["has_conflict"]
                or not set(ref["conflict_evidence_ids"]) <= sources):
            raise ValueError(f"{cid} 请核对 K1～K4、冲突标签和证据编号")
        if (not case["query"].strip() or not case["insight_evidence"] or not case["media_evidence"]
                or len(sources) != len(evidence) or any(not e["text"].strip() for e in evidence)
                or any(not p["text"].strip() or not p["evidence_ids"]
                       or not set(p["evidence_ids"]) <= sources for p in ref["key_points"])):
            raise ValueError(f"{cid} 原始材料或评分点的证据引用不完整")
    return cases, gold


def validate_pair(cid, row, case):
    """只保留约定的回答字段，确保生成、续跑和旧批次读入采用同样的标准。"""
    if row.get("case_id") != cid:
        raise ValueError(f"{cid} 生成的回答题号不一致")
    for group in GROUPS:
        if not isinstance(row.get(group), dict):
            raise ValueError(f"{cid} 缺少 {group} 的回答")
        answer = Answer.model_validate(row[group])
        if answer.section_key != case["section_key"]:
            raise ValueError(f"{cid} / {group} 的 section_key 不匹配")
        row[group] = answer.model_dump()
    return row


def load_batch(path: Path, full: bool) -> tuple[dict, dict, dict]:
    cases, gold = load_dataset()
    results = read_index(path)
    unknown = results.keys() - cases.keys()
    missing = cases.keys() - results.keys()
    if unknown or (full and missing):
        raise ValueError(f"结果题号不匹配，未知 {sorted(unknown)}，缺失 {sorted(missing)}")
    if missing:
        print("当前批次未包含：", sorted(missing))

    mismatches = 0
    for cid, row in results.items():
        validate_pair(cid, row, cases[cid])
        mismatches += sum(bool(row[g]["conflicts"]) != gold[cid]["has_conflict"] for g in GROUPS)
    print(f"结构检查通过：{len(results)} 题，{2 * len(results)} 份回答，冲突标签与标准不一致 {mismatches} 份。")
    return cases, gold, results


def encode(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def fingerprint(batch):
    return hashlib.sha256(encode([batch, PROMPT]).encode()).hexdigest()


def csv_text(value):
    """表格软件中以特殊符号开头的输入按文本处理。"""
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
