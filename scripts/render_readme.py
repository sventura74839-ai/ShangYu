"""Generate a self-contained browser view of README.md with local diagrams embedded."""
import base64
import re
from pathlib import Path

import mistune

ROOT = Path(__file__).resolve().parents[1]
STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#20394d;background:#f2f6f8;font:16px/1.85 "Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1100px;margin:auto;padding:42px 6% 80px;background:white;border-top:6px solid #087668}
h1,h2,h3{line-height:1.4;color:#112f47}
h1{margin:8px 0;font-size:2.5em;letter-spacing:.04em}
h2{margin:2em 0 .8em;border-top:1px solid #ccdce3;padding-top:1em;font-size:1.55em}
h3{margin:1.8em 0 .6em;font-size:1.17em;color:#075f58}
a{color:#11669a;text-underline-offset:3px} strong{color:#075f58}
img{width:100%;height:auto;display:block}
p,li,td{overflow-wrap:anywhere}li{margin:.6em 0}
nav{display:flex;flex-wrap:wrap;gap:.6em 1.3em;font-size:.93em;border-bottom:1px solid #ccdce3;padding:0 0 18px}
nav a{text-decoration:none;color:#075f58;font-weight:600}
table{border-collapse:collapse;width:100%;font-size:.94em}
td,th{text-align:left;vertical-align:top;padding:10px 14px;border:1px solid #dce7eb}
th{background:#e6f3f0;color:#104b46}tr:nth-child(even){background:#f6f9fb}
code{font: .92em/1.7 Consolas,monospace;background:#edf4f6;color:#16516a;border-radius:4px;padding:1px 4px}
pre{padding:16px 20px;overflow:auto;background:#132e47;border-radius:10px}
pre code{color:#effbff;background:none;padding:0}
@media(max-width:650px){main{padding:24px 4%}body{font-size:14px}td,th{padding:6px}ul,ol{padding-left:20px}}
@media print{main{padding:0}nav{display:none}h2,h3{break-after:avoid}pre,img,tr{break-inside:avoid}body{font-size:11pt}}
"""


def render():
    markdown = mistune.create_markdown(plugins=["table"])
    body = markdown((ROOT / "README.md").read_text(encoding="utf-8"))
    sections = [("intro", "项目简介")] if "<h2>项目简介</h2>" in body else []
    body = body.replace("<h2>项目简介</h2>", '<h2 id="sintro">项目简介</h2>')
    sections.extend(re.findall(r"<h2>(\d+)\. (.*?)</h2>", body))
    nav = "".join(f'<a href="#s{i}">{title}</a>' for i, title in sections)
    body = re.sub(r"<h2>(\d+)\.", r'<h2 id="s\1">\1.', body)
    body = body.replace("</h1>", "</h1><nav>" + nav + "</nav>")
    for name in ("architecture", "workflow"):
        path = f"docs/{name}.svg"
        encoded = base64.b64encode((ROOT / path).read_bytes()).decode("ascii")
        body = body.replace(f'src="{path}"', f'src="data:image/svg+xml;base64,{encoded}"')
    page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>尚舆分析平台 · 项目与运行指南</title>'
            f'<style>{STYLE}</style><body><main>{body}</main></body></html>')
    (ROOT / "README.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    render()
