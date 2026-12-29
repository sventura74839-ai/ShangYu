"""Wait for the user to refresh a browser session; never submit credentials or solve verification."""

import asyncio
import time

from tools import utils


async def wait_for_manual_relogin(page, context, url, cookie_names, platform, timeout=600):
    async def session():
        cookies = await context.cookies(urls=[url])
        return {(item["name"], item.get("domain", "")): item["value"] for item in cookies
                if item["name"] in cookie_names and item.get("value")}
    original = await session()
    utils.logger.warning(
        f"{platform}搜索接口不接受当前登录态。请在爬虫窗口手动登录；"
        "如果已显示登录，请先退出再登录，并手动完成页面验证。最多等待 10 分钟。"
    )
    await page.goto(url, wait_until="domcontentloaded")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if page.is_closed():
            raise RuntimeError(f"{platform}登录窗口已关闭")
        updated = await session()
        if updated and updated != original:
            utils.logger.info(f"{platform}登录会话已更新，准备重新验证搜索接口")
            return
        await asyncio.sleep(1)
    raise RuntimeError(f"{platform}重新登录超时，请在爬虫窗口完成登录后重试")
