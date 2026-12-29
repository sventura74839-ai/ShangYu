"""Tavily 搜索适配器，将网页结果转换为现有公域检索契约。"""

from math import isfinite
from typing import Any

from engines.common.retries import with_retry
from engines.contracts.settings import get_settings
from engines.media_agent.web_search.base import BaseSearchClient
from engines.media_agent.web_search.search_results import (
    SearchProviderResponse,
    WebpageResult,
)


AUTHORITATIVE_DOMAINS = [
    "gov.cn", "news.cn", "xinhuanet.com", "people.com.cn",
    "news.cctv.com", "chinanews.com.cn",
]
SOCIAL_DOMAINS = ["weibo.com", "zhihu.com", "toutiao.com"]


class TavilySearchClient(BaseSearchClient):
    """通过 Tavily Search API 实现综合、溯源和实时检索。"""

    def __init__(self) -> None:
        super().__init__()
        settings = get_settings()
        api_key = (settings.TAVILY_API_KEY or "").strip()
        self.base_url = (settings.TAVILY_BASE_URL or "").strip()
        if not api_key:
            raise ValueError("使用 TavilyAPI 时，请先在 .env 配置 TAVILY_API_KEY")
        if not self.base_url:
            raise ValueError("使用 TavilyAPI 时，请先在 .env 配置 TAVILY_BASE_URL")
        self.headers = self.build_request_headers(api_key)

    async def comprehensive_search(self, query: str) -> SearchProviderResponse:
        """综合检索：不限站点和时间。"""
        return await self._execute_search(query, max_results=15)

    async def source_search(self, query: str) -> SearchProviderResponse:
        """溯源检索：限定政府、中央媒体站点。"""
        return await self._execute_search(
            query, max_results=10, include_domains=AUTHORITATIVE_DOMAINS,
        )

    async def realtime_search(self, query: str) -> SearchProviderResponse:
        """实时检索：限定近一周微博、知乎和今日头条内容。"""
        return await self._execute_search(
            query, max_results=5, include_domains=SOCIAL_DOMAINS,
            time_range="week",
        )

    @with_retry
    async def _execute_search(
        self,
        query: str,
        max_results: int,
        include_domains: list[str] | None = None,
        time_range: str | None = None,
    ) -> SearchProviderResponse:
        payload: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "topic": "general",
            "search_depth": "basic",
            "auto_parameters": False,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_published_date": True,
        }
        if include_domains:
            payload["include_domains"] = include_domains
        if time_range:
            payload["time_range"] = time_range
            # 无法确定日期的网页不能充当“近一周”证据。
            payload["filter_by_published_date"] = True

        response = await self.send_request(
            method="POST",
            url=self.base_url,
            kwargs={"headers": self.headers, "json": payload},
        )
        return self._process_response(response, query)

    @staticmethod
    def _process_response(
        response: dict[str, Any], query: str,
    ) -> SearchProviderResponse:
        webpages: list[WebpageResult] = []
        for item in response.get("results") or []:
            url = item.get("url") or ""
            content = item.get("content") or item.get("raw_content") or ""
            if not url or not content:
                continue
            try:
                score = float(item.get("score") or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            if not isfinite(score):
                score = 0.0
            webpages.append(WebpageResult(
                title=item.get("title") or "",
                url=url,
                content=content,
                date=item.get("published_date") or item.get("date") or "",
                score=score,
            ))
        return SearchProviderResponse(query=query, webpages=webpages)
