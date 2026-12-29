"""Build a source-only ZIP from a curated list. Run from any directory with Python 3.11."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "shangyu"
OUTPUT = ROOT / "shangyu-source.zip"
FILES = """
README.md README.html .env.example .gitignore THIRD_PARTY_NOTICES.md
main.py pyproject.toml uv.lock docker_compose_v1.yaml
docs/architecture.svg docs/workflow.svg docs/recall.csv docs/paired-scores.csv
sql/schema.sql sql/demo_data.sql scripts/package_source.py scripts/render_readme.py
crawler/MediaCrawler/docs/hit_stopwords.txt
front/package.json front/package-lock.json front/index.html front/vite.config.js
crawler/.env.example crawler/.gitignore crawler/README.md
crawler/main.py crawler/pyproject.toml crawler/uv.lock
crawler/frontend/package.json crawler/frontend/package-lock.json
crawler/frontend/index.html crawler/frontend/vite.config.ts crawler/frontend/env.d.ts
crawler/frontend/postcss.config.js crawler/frontend/tailwind.config.js crawler/frontend/tsconfig.json
crawler/MediaCrawler/LICENSE crawler/MediaCrawler/README.md crawler/MediaCrawler/pyproject.toml
crawler/MediaCrawler/setup.cfg crawler/MediaCrawler/.gitignore crawler/MediaCrawler/.env.example
eval/.gitignore eval/README.md eval/end_to_end/README.md eval/multi_agent/评测模块说明.md
eval/multi_agent/datasets/cases.jsonl eval/multi_agent/datasets/gold.jsonl
eval/retrieval/datasets/fixture/cases.jsonl eval/retrieval/datasets/fixture/corpus.jsonl
""".split()
SKIP = {".git", ".venv", ".pytest_cache", "node_modules", "__pycache__", "build",
        "dist", "browser_data", "var", "volumes", "runs", "test_data", "temp_image"}
SOURCES = {p: {".py"} for p in ("app", "engines", "examples", "test", "eval", "crawler/app", "crawler/tests")}
SOURCES.update({p: {".js", ".ts", ".css", ".vue", ".svg"} for p in ("front/src", "front/test", "crawler/frontend/src")})
UPSTREAM = ROOT / "crawler/MediaCrawler"


def source_files():
    paths = {ROOT / name for name in FILES}
    for directory, extensions in SOURCES.items():
        paths.update(p for p in (ROOT / directory).rglob("*") if p.suffix in extensions)
    for name in ("api", "base", "cache", "cmd_arg", "config", "constant", "database",
                 "libs", "media_platform", "model", "proxy", "store", "tools"):
        paths.update(p for p in (UPSTREAM / name).rglob("*")
                     if p.suffix in {".py", ".js", ".graphql", ".html", ".png", ".svg", ".css"})
    paths.update(UPSTREAM.glob("*.py"))
    for path in sorted(paths):
        rel = path.relative_to(ROOT)
        if SKIP.intersection(rel.parts) or any(part.endswith(".egg-info") for part in rel.parts):
            continue
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing file or linked path: {rel}")
        yield path


def build():
    secrets = set()
    for env in (ROOT / ".env", ROOT / "crawler/.env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8-sig").splitlines():
                key, _, value = line.partition("=")
                value = value.strip().strip(chr(34) + chr(39))
                if key.strip().endswith(("_API_KEY", "_PASSWORD", "_TOKEN")) and len(value) >= 8:
                    secrets.add(value.encode())
    files = {}
    for path in source_files():
        data = path.read_bytes()
        name = path.relative_to(ROOT).as_posix()
        if any(s in data for s in secrets):
            raise ValueError(f"Local credential detected in {name}")
        if path.name == ".env.example" and re.search(rb"(?m)^\w+_API_KEY=\S", data):
            raise ValueError(f"Check example keys in {name}")
        if name.endswith("/cases.jsonl") and not all(json.loads(line).get("is_synthetic") is True
                                                    for line in data.splitlines()):
            raise ValueError(f"Only synthetic cases are allowed: {name}")
        files[f"{PREFIX}/{name}"] = data
    temp = OUTPUT.with_suffix(".tmp.zip")
    with ZipFile(temp, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    with ZipFile(temp) as archive:
        if archive.testzip() or set(archive.namelist()) != files.keys():
            raise ValueError("Archive integrity check failed")
    temp.replace(OUTPUT)
    digest = hashlib.sha256(OUTPUT.read_bytes()).hexdigest()
    OUTPUT.with_suffix(".zip.sha256").write_text(f"{digest}  {OUTPUT.name}\n", encoding="ascii")
    print(f"{len(files)} files | {OUTPUT.name} | SHA256 {digest}")


if __name__ == "__main__":
    build()
