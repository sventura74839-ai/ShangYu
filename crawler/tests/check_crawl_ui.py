"""Browser regression for task recovery. Uses mocked APIs; no real crawling or DB writes.

Run the frontend at 127.0.0.1:5174, then execute this file with crawler/.venv Python.
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect


async def main():
    state = {"task": None, "starts": 0, "offline": False}
    checks = []
    def passed(message):
        checks.append(message)
        print(message, flush=True)
    errors = []
    output = Path(__file__).resolve().parents[2] / "output" / "playwright"
    output.mkdir(parents=True, exist_ok=True)

    def make_task(config):
        started = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
        return {
            "task_id": f"ui-test-{state['starts']}", "type": "deep_sentiment", "status": "running",
            "created_at": started, "started_at": started, "ended_at": None,
            "config": config,
            "progress": {"stage": "等待微博登录", "current_platform": "wb", "platforms_completed": [],
                         "keywords_total": 5, "keywords_processed": 0, "notes_collected": 0, "elapsed_seconds": 90},
            "result": None, "error": None,
        }

    async def route_api(route):
        path = urlsplit(route.request.url).path
        task = state["task"]
        status = 200
        if state["offline"]:
            status, data = 503, {"detail": "test offline"}
        elif path == "/api/config/options":
            data = {"supported_platforms": [{"value": "wb", "label": "微博", "description": ""},
                                            {"value": "xhs", "label": "小红书", "description": ""}],
                    "default_max_keywords": 5, "default_max_notes": 20, "default_login_type": "phone", "login_types": []}
        elif path == "/api/crawl/tasks":
            active = task if task and task["status"] in ("pending", "running", "stopping") else None
            data = {"active": active, "recent": [task] if task else []}
        elif path.endswith("/stop"):
            task["status"] = "stopping"
            data = {"success": True}
        elif path.startswith("/api/crawl/tasks/"):
            data = task
        elif path == "/api/crawl/deep_sentiment":
            state["starts"] += 1
            config = route.request.post_data_json
            # Verify that nullable sources restored from old tasks cannot break a later start.
            config["sources"] = None
            state["task"] = make_task(config)
            data = {"task_id": state["task"]["task_id"], "type": "deep_sentiment", "status": "pending",
                    "created_at": state["task"]["created_at"]}
        elif path.endswith("/keywords"):
            data = {"keywords": ["DeepSeek"], "count": 1, "date": "2026-11-03"}
        elif path == "/api/topics":
            data = []
        else:
            data = {}
        await route.fulfill(status=status, json=data)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 1100})
        page.set_default_timeout(10000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if "[Vue warn]" in message.text else None)
        await page.route("**/api/**", route_api)

        def route_socket(ws):
            ws.send(json.dumps({"type": "log", "level": "info", "message": "请在爬虫窗口完成微博登录",
                                "elapsed_seconds": 90, "timestamp": datetime.now(timezone.utc).isoformat()}))
        await page.route_web_socket("**/ws/crawl/**", route_socket)

        await page.goto("http://127.0.0.1:5174/crawl")
        await expect(page.get_by_role("button", name="开始爬取", exact=True)).to_be_enabled()
        await page.get_by_text("微博", exact=True).click()
        await page.get_by_role("button", name="开始爬取", exact=True).click()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        passed("start changes button to stop")

        await page.get_by_role("link", name="话题分析").click()
        await page.get_by_role("link", name="爬虫控制").click()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        await expect(page.get_by_label("微博", exact=True)).to_be_checked()
        await expect(page.get_by_label("小红书", exact=True)).not_to_be_checked()
        await expect(page.get_by_text("请在爬虫窗口完成微博登录")).to_be_visible()
        await expect(page.get_by_text(re.compile(r"00:01:[3-9]\d"), exact=True)).to_be_visible()
        await page.screenshot(path=str(output / "crawl-recovered-running.png"), full_page=True)
        passed("returning from topics restores stop button, platform, login log and elapsed time")

        await page.reload()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        passed("refresh restores active task")

        await page.get_by_role("link", name="话题分析").click()
        state["task"]["status"] = "failed"
        state["task"]["error"] = "微博登录超时，请在爬虫打开的窗口完成登录后重试"
        state["task"]["ended_at"] = datetime.now(timezone.utc).isoformat()
        await page.get_by_role("link", name="爬虫控制").click()
        await expect(page.get_by_role("button", name="开始爬取", exact=True)).to_be_enabled()
        await expect(page.get_by_text(state["task"]["error"], exact=True)).to_be_visible()
        await page.screenshot(path=str(output / "crawl-recovered-failed.png"), full_page=True)
        passed("failure while away is restored on return")

        await page.get_by_role("button", name="开始爬取", exact=True).click()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        state["task"].update(status="failed", error="test: result event was missed", ended_at=datetime.now(timezone.utc).isoformat())
        await expect(page.get_by_role("button", name="开始爬取", exact=True)).to_be_enabled(timeout=6000)
        await expect(page.get_by_text("test: result event was missed", exact=True)).to_be_visible()
        passed("polling recovers terminal state when websocket result is missed")

        await page.get_by_role("button", name="开始爬取", exact=True).click()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        await page.get_by_role("button", name="停止爬取", exact=True).click()
        await expect(page.get_by_role("button", name="正在停止...", exact=True)).to_be_disabled()
        state["task"].update(status="stopped", error=None, ended_at=datetime.now(timezone.utc).isoformat())
        await expect(page.get_by_role("button", name="开始爬取", exact=True)).to_be_enabled(timeout=6000)
        passed("stop remains disabled until backend confirms stopped")

        await page.get_by_role("button", name="开始爬取", exact=True).click()
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_visible()
        state["offline"] = True
        await expect(page.get_by_role("button", name="停止爬取", exact=True)).to_be_disabled(timeout=6000)
        state["offline"] = False
        state["task"] = None
        await expect(page.get_by_role("button", name="开始爬取", exact=True)).to_be_enabled(timeout=6000)
        await expect(page.get_by_text("后端已无此任务，服务可能已重启，请重新发起采集", exact=True)).to_be_visible()
        passed("backend restart releases stale UI state after connection recovers")

        assert state["starts"] == 4
        assert not errors, errors
        report = {"passed": len(checks), "checks": checks, "browser_errors": errors, "real_crawls_started": 0}
        (output / "crawl-ui-regression.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
