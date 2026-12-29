"""Run the crawler web backend with `cd crawler; python main.py`.

Keep this launcher standard-library-only: the caller may still be using the
parent project's Python environment. All backend imports run in crawler/.venv.
"""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="启动 Sentinel Crawler 网页后端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8083)
    parser.add_argument("--reload", action="store_true", help="开发时监测后端代码变动并重启")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")

    python = PROJECT_ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print("未找到 crawler/.venv，请先在 crawler 目录执行 uv sync --locked --python 3.11。", file=sys.stderr)
        return 1

    probe_host = "127.0.0.1" if args.host == "0.0.0.0" else "::1" if args.host == "::" else args.host
    try:
        connection = socket.create_connection((probe_host, args.port), timeout=1)
    except OSError:
        pass
    else:
        connection.close()
        print(
            f"端口 {args.port} 已被占用。若已有爬虫后端，请沿用该服务；"
            "需要加载修改后的代码时，请先在原服务终端按 Ctrl+C，再运行 python main.py。",
            file=sys.stderr,
        )
        return 1

    command = [str(python), "-m", "uvicorn", "app.web.main:app", "--host", args.host, "--port", str(args.port)]
    if args.reload:
        command.append("--reload")
    print(f"正在启动爬虫后端：http://{probe_host}:{args.port}（使用 crawler/.venv）", flush=True)
    try:
        return subprocess.call(command, cwd=PROJECT_ROOT)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
