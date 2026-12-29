"""Use fake pages/cookies to reproduce navigation during login without contacting platforms."""

import asyncio
import inspect
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Error as PlaywrightError
from tenacity import RetryError, Future

from media_platform.xhs.login import XiaoHongShuLogin
from media_platform.weibo.login import WeiboLogin


def xhs_login():
    page = Mock()
    page.is_visible = AsyncMock(return_value=False)
    page.content = AsyncMock(return_value="login")
    page.is_closed.return_value = False
    context = Mock()
    context.cookies = AsyncMock(return_value=[])
    return XiaoHongShuLogin("phone", context, page)


def test_xhs_navigation_is_retried_then_login_can_succeed():
    login = xhs_login()
    login.context_page.content.side_effect = [
        PlaywrightError("Page.content: Unable to retrieve content because the page is navigating and changing the content."),
        "home",
    ]
    login.browser_context.cookies.return_value = [{"name": "web_session", "value": "new-session"}]
    async def check():
        check_once = inspect.unwrap(type(login).check_login_state)
        assert await check_once(login, "old-session") is False
        assert await check_once(login, "old-session") is True
    asyncio.run(check())


def test_xhs_closed_browser_error_is_not_swallowed():
    login = xhs_login()
    login.context_page.content.side_effect = PlaywrightError("Target page, context or browser has been closed")
    login.context_page.is_closed.return_value = True
    with pytest.raises(PlaywrightError, match="closed"):
        asyncio.run(inspect.unwrap(type(login).check_login_state)(login, "old-session"))


@pytest.mark.parametrize("login_class,platform", [(XiaoHongShuLogin, "小红书"), (WeiboLogin, "微博")])
def test_manual_login_timeout_raises_exception_instead_of_exiting(login_class, platform):
    page = Mock(goto=AsyncMock())
    context = Mock(cookies=AsyncMock(return_value=[]))
    login = login_class("phone", context, page)
    login.check_login_state = AsyncMock(side_effect=RetryError(Future(1)))
    with pytest.raises(RuntimeError, match=platform + "登录超时"):
        asyncio.run(login.begin())


def test_weibo_cookie_disappearing_does_not_count_as_logged_in():
    login = WeiboLogin("phone", Mock(cookies=AsyncMock(return_value=[])), Mock())
    assert asyncio.run(inspect.unwrap(type(login).check_login_state)(login, "old-session")) is False
