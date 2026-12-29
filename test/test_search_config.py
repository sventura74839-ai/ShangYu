"""验证Tavily配置的读取、脱敏、保存和客户端使用；仅使用测试密钥及模拟请求。"""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from dotenv import dotenv_values

from app.services.config.config_service import ConfigService
from engines.contracts.settings import Settings
from engines.media_agent.web_search.factory import WebSearchClient


class TavilyConfigTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env_file = self.directory / ".env"
        self.env_file.write_text(
            "SEARCH_SWITCH=TavilyAPI\n"
            "TAVILY_API_KEY=tvly-test-original-ABCD\n"
            "TAVILY_BASE_URL=https://api.tavily.com/search\n",
            encoding="utf-8",
        )
        self.enterContext(patch.dict(os.environ, {
            "SEARCH_SWITCH": "TavilyAPI",
            "TAVILY_API_KEY": "tvly-test-original-ABCD",
            "TAVILY_BASE_URL": "https://api.tavily.com/search",
        }))
        self.reload_settings()
        self.enterContext(patch("app.services.config.config_service.ENV_FILE", str(self.env_file)))
        for target in (
            "app.services.config.config_service.get_settings",
            "engines.media_agent.web_search.factory.get_settings",
            "engines.media_agent.web_search.providers.tavily_client.get_settings",
        ):
            self.enterContext(patch(target, side_effect=lambda: self.settings))
        self.reload_mock = self.enterContext(patch(
            "app.services.config.config_service.reload_settings",
            side_effect=self.reload_settings,
        ))
        self.service = ConfigService()

    def reload_settings(self):
        # 显式指定临时文件，不读取或修改项目实际的.env。
        self.settings = Settings(_env_file=self.env_file)
        return self.settings

    def test_read_save_reload_and_search_use_the_same_tavily_config(self):
        original = self.service.get_config_info()
        self.assertEqual(original["SEARCH_SWITCH"], "TavilyAPI")
        self.assertEqual(original["TAVILY_API_KEY"], "****ABCD")
        self.assertEqual(original["TAVILY_BASE_URL"], "https://api.tavily.com/search")

        updates = {
            "TAVILY_API_KEY": "tvly-test-updated-WXYZ",
            "TAVILY_BASE_URL": "https://tavily-proxy.example/search",
        }
        self.service.update_config_info(updates)
        saved = dotenv_values(self.env_file)
        for key, value in updates.items():
            self.assertEqual(saved[key], value)
            self.assertEqual(os.environ[key], value)
            self.assertEqual(getattr(self.settings, key), value)
        self.reload_mock.assert_called_once()
        current = self.service.get_config_info()
        self.assertEqual(current["TAVILY_API_KEY"], "****WXYZ")
        self.assertEqual(current["TAVILY_BASE_URL"], updates["TAVILY_BASE_URL"])

        with patch("engines.media_agent.web_search.factory.AnspireSearchClient") as anspire:
            client = WebSearchClient()
            anspire.assert_not_called()
        send_request = AsyncMock(return_value={"results": [{
            "title": "测试网页",
            "url": "https://example.com/article",
            "content": "测试搜索结果",
            "score": 0.9,
        }]})
        with patch.object(client._client, "send_request", send_request):
            result = asyncio.run(client.comprehensive_search("测试主题"))
        self.assertEqual(result.webpages[0].content, "测试搜索结果")
        request = send_request.await_args.kwargs
        self.assertEqual(request["method"], "POST")
        self.assertEqual(request["url"], updates["TAVILY_BASE_URL"])
        self.assertEqual(
            request["kwargs"]["headers"]["Authorization"],
            f"Bearer {updates['TAVILY_API_KEY']}",
        )

    def test_unknown_search_field_is_rejected_before_writing(self):
        before = self.env_file.read_bytes()
        with self.assertRaises(ValueError):
            self.service.update_config_info({"TAVILY_UNKNOWN_OPTION": "test"})
        self.assertEqual(self.env_file.read_bytes(), before)
        self.reload_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
