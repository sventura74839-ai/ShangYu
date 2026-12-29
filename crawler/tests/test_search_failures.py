"""Validate search failures with fake API responses; never contact real platforms."""

import asyncio
import importlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest


@pytest.fixture
def platforms(monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parents[1] / "MediaCrawler")
    dy_core = importlib.import_module("media_platform.douyin.core")
    ks_core = importlib.import_module("media_platform.kuaishou.core")
    mc_config = importlib.import_module("config")
    monkeypatch.setattr(mc_config, "KEYWORDS", "keyword")
    monkeypatch.setattr(mc_config, "START_PAGE", 1)
    monkeypatch.setattr(mc_config, "CRAWLER_MAX_NOTES_COUNT", 20)
    monkeypatch.setattr(mc_config, "CRAWLER_MAX_SLEEP_SEC", 2)
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    dy_store = AsyncMock()
    ks_store = AsyncMock()
    monkeypatch.setattr(dy_core.douyin_store, "update_douyin_aweme", dy_store)
    monkeypatch.setattr(ks_core.kuaishou_store, "update_kuaishou_video", ks_store)
    return SimpleNamespace(dy=dy_core, ks=ks_core, config=mc_config, sleep=sleep, dy_store=dy_store, ks_store=ks_store)


def dy_crawler(platforms, responses):
    crawler = object.__new__(platforms.dy.DouYinCrawler)
    crawler.dy_client = SimpleNamespace(search_info_by_keyword=AsyncMock(side_effect=responses))
    crawler.get_aweme_media = AsyncMock()
    crawler.batch_get_note_comments = AsyncMock()
    return crawler


def ks_crawler(platforms, responses):
    crawler = object.__new__(platforms.ks.KuaishouCrawler)
    crawler.ks_client = SimpleNamespace(search_info_by_keyword=AsyncMock(side_effect=responses))
    crawler.batch_get_video_comments = AsyncMock()
    return crawler


@pytest.mark.parametrize("response", [{}, {"data": None}, {"data": {}}, None, {"status_code": 8, "data": []}])
def test_douyin_missing_or_invalid_data_is_failure(platforms, response):
    crawler = dy_crawler(platforms, [response])
    asyncio.run(crawler.search())
    result = crawler.search_results["keyword"]
    assert result["success"] is False and result["status"] == "failed"
    assert "DataFetchError" in result["error"]
    platforms.dy_store.assert_not_awaited()


def test_douyin_normal_empty_list_is_not_counted_as_success(platforms):
    crawler = dy_crawler(platforms, [{"status_code": 0, "data": []}])
    asyncio.run(crawler.search())
    assert crawler.search_results["keyword"]["status"] == "empty"
    assert crawler.search_results["keyword"]["success"] is False


def test_douyin_keyword_failures_do_not_mask_later_success(platforms, monkeypatch):
    monkeypatch.setattr(platforms.config, "KEYWORDS", "failed,good")
    crawler = dy_crawler(platforms, [{}, {"data": [{"aweme_info": {"aweme_id": "video1"}}], "has_more": 0}])
    asyncio.run(crawler.search())
    assert crawler.search_results["failed"]["status"] == "failed"
    assert crawler.search_results["good"]["success"] is True
    assert crawler.search_results["good"]["notes_count"] == 1
    assert crawler.dy_client.search_info_by_keyword.await_count == 2


def test_douyin_comments_failure_retains_saved_note_count(platforms):
    crawler = dy_crawler(platforms, [{"data": [{"aweme_info": {"aweme_id": "video1"}}]}])
    crawler.batch_get_note_comments.side_effect = platforms.dy.DataFetchError("comments failed")
    asyncio.run(crawler.search())
    result = crawler.search_results["keyword"]
    assert result["status"] == "partial" and result["success"] is False
    assert result["notes_count"] == 1


def test_douyin_does_not_exceed_note_limit_when_pages_return_15_items(platforms):
    data = [{"aweme_info": {"aweme_id": f"video{index}"}} for index in range(15)]
    crawler = dy_crawler(platforms, [{"data": data}, {"data": data}])
    asyncio.run(crawler.search())
    assert crawler.search_results["keyword"]["notes_count"] == 20
    assert platforms.dy_store.await_count == 20


@pytest.mark.parametrize("response", [{}, {"visionSearchPhoto": None}, {"visionSearchPhoto": {"result": 2, "description": "need login"}}, {"visionSearchPhoto": {"result": 1}}])
def test_kuaishou_invalid_response_has_bounded_retry(platforms, response):
    crawler = ks_crawler(platforms, [response] * 3)
    asyncio.run(crawler.search())
    assert crawler.ks_client.search_info_by_keyword.await_count == 3
    assert [call.args[0] for call in platforms.sleep.await_args_list] == [2, 4]
    assert crawler.search_results["keyword"]["status"] == "failed"
    platforms.ks_store.assert_not_awaited()


def test_kuaishou_connection_error_does_not_loop_forever(platforms, monkeypatch):
    monkeypatch.setattr(platforms.config, "KEYWORDS", "one,two")
    crawler = ks_crawler(platforms, [httpx.ConnectError("TLS failed")] * 6)
    asyncio.run(crawler.search())
    assert crawler.ks_client.search_info_by_keyword.await_count == 6
    assert all(item["status"] == "failed" for item in crawler.search_results.values())
    assert [call.args[0] for call in platforms.sleep.await_args_list] == [2, 4, 2, 4]


def test_kuaishou_retry_can_recover_and_save_video(platforms):
    crawler = ks_crawler(platforms, [{}, {}, {"visionSearchPhoto": {"result": 1, "feeds": [{"photo": {"id": "v1"}}]}}])
    asyncio.run(crawler.search())
    assert crawler.search_results["keyword"]["success"] is True
    assert crawler.search_results["keyword"]["notes_count"] == 1
    platforms.ks_store.assert_awaited_once()


def test_kuaishou_normal_empty_list_is_not_retried(platforms):
    crawler = ks_crawler(platforms, [{"visionSearchPhoto": {"result": 1, "feeds": []}}])
    asyncio.run(crawler.search())
    assert crawler.ks_client.search_info_by_keyword.await_count == 1
    assert crawler.search_results["keyword"]["status"] == "empty"
    platforms.sleep.assert_not_awaited()


@pytest.mark.parametrize("platform,payload,status", [
    ("douyin", {"status_code": 8, "status_msg": "need login"}, 200),
    ("douyin", {"status_code": 0, "data": []}, 403),
    ("kuaishou", {"errors": [{"message": "need login"}]}, 200),
    ("kuaishou", {"data": None}, 200),
    ("kuaishou", {"data": {}}, 503),
])
def test_client_errors_keep_http_and_business_diagnostics(platforms, monkeypatch, platform, payload, status):
    module = importlib.import_module(f"media_platform.{platform}.client")
    cls = module.DouYinClient if platform == "douyin" else module.KuaiShouClient
    client = object.__new__(cls)
    client.proxy = None
    client.timeout = 1
    client._refresh_proxy_if_expired = AsyncMock()
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=payload))
    monkeypatch.setattr(module, "make_async_client", lambda **_: httpx.AsyncClient(transport=transport))
    with pytest.raises(module.DataFetchError) as error:
        asyncio.run(client.request("GET", "https://unit.invalid/test"))
    assert f'"http_status": {status}' in str(error.value)
    assert "status_code" in str(error.value) or "keys" in str(error.value)


@pytest.mark.parametrize("platform", ["douyin", "kuaishou"])
def test_client_non_json_does_not_dump_html_or_cookies(platforms, monkeypatch, platform):
    module = importlib.import_module(f"media_platform.{platform}.client")
    cls = module.DouYinClient if platform == "douyin" else module.KuaiShouClient
    client = object.__new__(cls)
    client.proxy, client.timeout = None, 1
    client._refresh_proxy_if_expired = AsyncMock()
    transport = httpx.MockTransport(lambda request: httpx.Response(403, text="<html>private-cookie</html>"))
    monkeypatch.setattr(module, "make_async_client", lambda **_: httpx.AsyncClient(transport=transport))
    with pytest.raises(module.DataFetchError) as error:
        asyncio.run(client.request("GET", "https://unit.invalid/test"))
    assert '"http_status": 403' in str(error.value)
    assert "private-cookie" not in str(error.value)


def test_response_summary_excludes_content_headers_and_secrets():
    from tools.search_diagnostics import response_summary
    response = httpx.Response(200, json={"data": []}, headers={"set-cookie": "secret"})
    summary = response_summary(response, {"data": [{"content": "private post"}], "cookie": "private cookie", "status_msg": "token=secret"})
    assert "private post" not in summary and "private cookie" not in summary and "secret" not in summary
    assert '"data_items": 1' in summary


def test_orchestrator_counts_actual_keyword_results_and_unknown_counts(monkeypatch):
    from app.deep_sentiment.platform_crawler import PlatformCrawler
    crawler = PlatformCrawler()
    monkeypatch.setattr(crawler, "_init_common_config", Mock())
    agent = SimpleNamespace(start=AsyncMock(), search_results={
        "good": {"success": True, "status": "completed", "notes_count": 1, "comments_count": None},
        "bad": {"success": False, "status": "failed", "notes_count": 0, "comments_count": None, "error": "missing data"},
    })
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(CrawlerFactory=SimpleNamespace(create_crawler=lambda **_: agent)))
    result = asyncio.run(crawler.run_multi_platform_crawl_by_keywords(["good", "bad"], ["dy"]))
    assert result["successful_tasks"] == 1 and result["failed_tasks"] == 1
    assert result["total_notes"] == 1 and result["total_comments"] is None
    assert result["keyword_results"]["good"]["dy"]["success"] is True
    assert result["keyword_results"]["bad"]["dy"]["success"] is False


def test_orchestrator_does_not_mark_zero_data_crawler_successful(monkeypatch):
    from app.deep_sentiment.platform_crawler import PlatformCrawler
    crawler = PlatformCrawler()
    agent = SimpleNamespace(start=AsyncMock(), search_results={
        "topic": {"success": False, "status": "empty", "notes_count": 0, "comments_count": None, "error": "no data"},
    })
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(CrawlerFactory=SimpleNamespace(create_crawler=lambda **_: agent)))
    result = asyncio.run(crawler._run_crawler_async("dy", ["topic"], "phone", 20))
    assert result["success"] is False
    assert result["notes_count"] == 0 and "no data" in result["error"]


def test_pipeline_fails_when_douyin_and_kuaishou_both_return_invalid_data(platforms, monkeypatch):
    from app.pipeline import CrawlerPipeline
    dy = dy_crawler(platforms, [{}])
    ks = ks_crawler(platforms, [{}, {}, {}])
    dy.start = AsyncMock(side_effect=dy.search)
    ks.start = AsyncMock(side_effect=ks.search)
    factory = SimpleNamespace(create_crawler=lambda platform: {"dy": dy, "ks": ks}[platform])
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(CrawlerFactory=factory))
    pipeline = CrawlerPipeline()
    monkeypatch.setattr(pipeline.platform_crawler, "_init_common_config", Mock())
    monkeypatch.setattr(pipeline.keyword_manager, "get_latest_keywords", AsyncMock(return_value=["keyword"]))
    result = asyncio.run(pipeline.run_deep_sentiment(platforms=["dy", "ks"]))
    assert result["success"] is False
    assert result["crawl_results"]["successful_tasks"] == 0
    assert result["crawl_results"]["failed_tasks"] == 2
    assert result["crawl_results"]["total_notes"] == 0
    assert "dy:" in result["error"] and "ks:" in result["error"]


def test_douyin_2483_is_explicit_login_error(platforms, monkeypatch):
    module = importlib.import_module("media_platform.douyin.client")
    client = object.__new__(module.DouYinClient)
    client.proxy, client.timeout = None, 1
    client._refresh_proxy_if_expired = AsyncMock()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"status_code": 2483, "status_msg": "请先登录"}))
    monkeypatch.setattr(module, "make_async_client", lambda **_: httpx.AsyncClient(transport=transport))
    with pytest.raises(module.LoginRequiredError, match="2483"):
        asyncio.run(client.request("GET", "https://unit.invalid/search"))


def prepare_douyin_recovery(platforms, monkeypatch, responses, login_type="phone"):
    monkeypatch.setattr(platforms.config, "LOGIN_TYPE", login_type)
    crawler = dy_crawler(platforms, responses)
    crawler.context_page, crawler.browser_context = Mock(), Mock()
    crawler.index_url = "https://www.douyin.com"
    crawler.cookie_urls = [crawler.index_url]
    crawler.dy_client.update_cookies = AsyncMock()
    manual = AsyncMock()
    monkeypatch.setattr(platforms.dy, "wait_for_manual_relogin", manual)
    return crawler, manual


def test_douyin_relogin_retries_search_after_refreshing_cookies(platforms, monkeypatch):
    crawler, manual = prepare_douyin_recovery(platforms, monkeypatch, [
        platforms.dy.LoginRequiredError("2483"),
        {"data": [{"aweme_info": {"aweme_id": "v1"}}], "has_more": 0},
    ])
    asyncio.run(crawler.search())
    manual.assert_awaited_once()
    crawler.dy_client.update_cookies.assert_awaited_once_with(crawler.browser_context, urls=crawler.cookie_urls)
    assert crawler.dy_client.search_info_by_keyword.await_count == 2
    assert crawler.search_results["keyword"]["success"] is True


def test_douyin_rejected_relogin_stops_remaining_keywords(platforms, monkeypatch):
    monkeypatch.setattr(platforms.config, "KEYWORDS", "one,two,three")
    crawler, manual = prepare_douyin_recovery(platforms, monkeypatch, [platforms.dy.LoginRequiredError("2483")] * 2)
    asyncio.run(crawler.search())
    manual.assert_awaited_once()
    assert crawler.dy_client.search_info_by_keyword.await_count == 2
    assert len(crawler.search_results) == 3
    assert all(item["status"] == "failed" for item in crawler.search_results.values())


@pytest.mark.parametrize("browser_closed", [False, True])
def test_douyin_login_timeout_stops_remaining_keywords(platforms, monkeypatch, browser_closed):
    from playwright.async_api import Error as PlaywrightError
    monkeypatch.setattr(platforms.config, "KEYWORDS", "one,two")
    crawler, manual = prepare_douyin_recovery(platforms, monkeypatch, [platforms.dy.LoginRequiredError("2483")])
    manual.side_effect = PlaywrightError("登录窗口已关闭") if browser_closed else RuntimeError("抖音重新登录超时")
    asyncio.run(crawler.search())
    assert crawler.dy_client.search_info_by_keyword.await_count == 1
    assert len(crawler.search_results) == 2
    assert ("窗口已关闭" if browser_closed else "超时") in crawler.search_results["one"]["error"]


def test_douyin_cookie_mode_does_not_open_manual_relogin(platforms, monkeypatch):
    crawler, manual = prepare_douyin_recovery(platforms, monkeypatch, [platforms.dy.LoginRequiredError("2483")], "cookie")
    asyncio.run(crawler.search())
    manual.assert_not_awaited()
    assert crawler.dy_client.search_info_by_keyword.await_count == 1


def test_manual_relogin_waits_for_real_session_change(monkeypatch):
    from tools import manual_login
    old = [{"name": "sessionid", "domain": ".douyin.com", "value": "old"}]
    new = [{"name": "sessionid", "domain": ".douyin.com", "value": "new"}]
    context = Mock(cookies=AsyncMock(side_effect=[old, old, [], new]))
    page = Mock(goto=AsyncMock())
    page.is_closed.return_value = False
    sleep = AsyncMock()
    monkeypatch.setattr(manual_login.asyncio, "sleep", sleep)
    asyncio.run(manual_login.wait_for_manual_relogin(page, context, "https://www.douyin.com", {"sessionid"}, "抖音"))
    assert context.cookies.await_count == 4
    assert sleep.await_count == 2


@pytest.mark.parametrize("closed,timeout,message", [(True, 600, "窗口已关闭"), (False, 0, "超时")])
def test_manual_relogin_has_clear_terminal_errors(closed, timeout, message):
    from tools.manual_login import wait_for_manual_relogin
    page = Mock(goto=AsyncMock())
    page.is_closed.return_value = closed
    context = Mock(cookies=AsyncMock(return_value=[]))
    with pytest.raises(RuntimeError, match=message):
        asyncio.run(wait_for_manual_relogin(page, context, "https://www.douyin.com", {"sessionid"}, "抖音", timeout=timeout))


@pytest.mark.parametrize("result", [1, "1", 50])
def test_kuaishou_search_uses_signed_rest_and_current_session(platforms, monkeypatch, result):
    module = importlib.import_module("media_platform.kuaishou.client")
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"result": result, "feeds": []})
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(module, "make_async_client", lambda **_: httpx.AsyncClient(transport=transport))
    signer = AsyncMock(return_value="test-signature")
    monkeypatch.setattr(module, "make_search_signature", signer)
    page = Mock()
    client = module.KuaiShouClient(headers={"Content-Type": "application/json"}, playwright_page=page, cookie_dict={})
    client.update_cookies = AsyncMock()
    client._refresh_proxy_if_expired = AsyncMock()
    if result == 50:
        with pytest.raises(module.SearchAccessError, match="50"):
            asyncio.run(client.search_info_by_keyword("测试主题", "1"))
    else:
        response = asyncio.run(client.search_info_by_keyword("测试主题", "1"))
        assert response["visionSearchPhoto"]["feeds"] == []
    client.update_cookies.assert_awaited_once_with(page.context, urls=client.cookie_urls)
    request = requests[0]
    assert request.url.path == "/rest/v/search/feed"
    assert request.url.params["caver"] == "2"
    assert request.url.params["__NS_hxfalcon"] == "test-signature"
    assert json.loads(request.content) == {"keyword": "测试主题", "pcursor": "1", "page": "search", "searchSessionId": ""}


def test_kuaishou_session_refusal_is_not_retried_for_every_keyword(platforms, monkeypatch):
    monkeypatch.setattr(platforms.config, "KEYWORDS", "one,two")
    crawler = ks_crawler(platforms, [platforms.ks.SearchAccessError("result=50")])
    asyncio.run(crawler.search())
    assert crawler.ks_client.search_info_by_keyword.await_count == 1
    assert len(crawler.search_results) == 2
    assert all(item["status"] == "failed" for item in crawler.search_results.values())
    platforms.sleep.assert_not_awaited()


def test_kuaishou_signature_wait_is_bounded(platforms):
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    from media_platform.kuaishou.help import make_search_signature
    page = Mock(wait_for_function=AsyncMock(side_effect=PlaywrightTimeoutError("not ready")), reload=AsyncMock())
    with pytest.raises(platforms.ks.SearchAccessError, match="网页会话尚未就绪"):
        asyncio.run(make_search_signature(page, "/rest/v/search/feed", {}))
    assert page.wait_for_function.await_count == 2
    page.reload.assert_awaited_once()


@pytest.mark.parametrize("signature", ["signature", None, ""])
def test_kuaishou_signer_checks_output(platforms, signature):
    from media_platform.kuaishou.help import make_search_signature
    page = Mock(wait_for_function=AsyncMock(), evaluate=AsyncMock(return_value=signature))
    if signature:
        assert asyncio.run(make_search_signature(page, "/rest/v/search/feed", {})) == signature
    else:
        with pytest.raises(platforms.ks.SearchAccessError, match="有效请求签名"):
            asyncio.run(make_search_signature(page, "/rest/v/search/feed", {}))


def test_kuaishou_capture_script_captures_and_removes_hook(platforms):
    import shutil
    import subprocess
    from media_platform.kuaishou.help import KS_SIGN_CAPTURE_SCRIPT
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to execute the browser capture script")
    script = "global.window = {};\n" + KS_SIGN_CAPTURE_SCRIPT + "\n" + """
    const realm = {$encode() {}, $getCatVersion() {}};
    realm.caver = 2;
    if (window.__ks_realm !== realm || Object.hasOwn(Object.prototype, 'caver')) process.exit(1);
    """
    subprocess.run([node, "-e", script], check=True, timeout=10, capture_output=True)


@pytest.mark.parametrize("recover", [True, False])
def test_kuaishou_comments_retry_transport_failure_once(platforms, recover, monkeypatch):
    crawler = ks_crawler(platforms, [])
    crawler.ks_client.get_video_all_comments = AsyncMock(side_effect=[httpx.ReadTimeout(""), [] if recover else httpx.ReadTimeout("")])
    monkeypatch.setattr(platforms.config, "CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES", 20)
    logged = Mock()
    monkeypatch.setattr(platforms.ks.utils.logger, "exception", logged)
    if recover:
        asyncio.run(crawler.get_comments("v1", asyncio.Semaphore(1)))
        logged.assert_not_called()
    else:
        with pytest.raises(httpx.ReadTimeout):
            asyncio.run(crawler.get_comments("v1", asyncio.Semaphore(1)))
        logged.assert_called_once()
    assert crawler.ks_client.get_video_all_comments.await_count == 2


def test_kuaishou_comment_business_errors_are_not_retried(platforms):
    crawler = ks_crawler(platforms, [])
    crawler.ks_client.get_video_all_comments = AsyncMock(side_effect=platforms.ks.DataFetchError("access denied"))
    with pytest.raises(platforms.ks.DataFetchError, match="access denied"):
        asyncio.run(crawler.get_comments("v1", asyncio.Semaphore(1)))
    assert crawler.ks_client.get_video_all_comments.await_count == 1


def test_kuaishou_comment_batch_finishes_other_videos_and_reports_failure(platforms, monkeypatch):
    crawler = ks_crawler(platforms, [])
    monkeypatch.setattr(platforms.config, "ENABLE_GET_COMMENTS", True)
    monkeypatch.setattr(platforms.config, "MAX_CONCURRENCY_NUM", 1)
    crawler.get_comments = AsyncMock(side_effect=[httpx.ReadTimeout(""), []])
    async def run():
        with pytest.raises(platforms.ks.DataFetchError, match="1/2.*v1: ReadTimeout"):
            await platforms.ks.KuaishouCrawler.batch_get_video_comments(crawler, ["v1", "v2"])
    asyncio.run(run())
    assert crawler.get_comments.await_count == 2


def test_kuaishou_comment_error_marks_saved_videos_partial(platforms):
    crawler = ks_crawler(platforms, [{"visionSearchPhoto": {"result": 1, "feeds": [{"photo": {"id": "v1"}}]}}])
    crawler.batch_get_video_comments.side_effect = platforms.ks.DataFetchError("v1: ReadTimeout")
    asyncio.run(crawler.search())
    result = crawler.search_results["keyword"]
    assert result["success"] is False and result["status"] == "partial"
    assert result["notes_count"] == 1
    assert "ReadTimeout" in result["error"]


def test_kuaishou_comment_diagnostics_exclude_response_content(platforms, monkeypatch):
    module = importlib.import_module("media_platform.kuaishou.client")
    client = module.KuaiShouClient(headers={}, playwright_page=Mock(), cookie_dict={})
    client._refresh_proxy_if_expired = AsyncMock()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"result": 50, "content": "private comment"}))
    monkeypatch.setattr(module, "make_async_client", lambda **_: httpx.AsyncClient(transport=transport))
    with pytest.raises(module.DataFetchError) as error:
        asyncio.run(client.get_video_comments("v1"))
    assert '"http_status": 200' in str(error.value)
    assert '"result": "50"' in str(error.value)
    assert "private comment" not in str(error.value)
