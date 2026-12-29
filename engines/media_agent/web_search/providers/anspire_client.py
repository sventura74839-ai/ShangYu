# engines/media_agent/web_search/providers/anspire_client.py
"""
web_search/providers/anspire_client.py
【web_search第三优先级；依赖 base.py、search_results.py】
职责：
1. 继承BaseSearchClient抽象基类，实现三套搜索方法；
2. 读取配置：ANSPIRE_API_KEY、ANSPIRE_BASE_URL；
3. 基础设施配置全部收敛于此：权威站点白名单、社交站点白名单、实时搜索7天窗口、top_k；
4. 带重试的http请求；将Anspire原始JSON → WebpageResult / SearchProviderResponse。

重要设计：
LLM规划节点**完全不感知域名、时间窗口、top_k**，LLM只输出SearchTool枚举；
运维修改站点白名单只改本文件，不需要修改Prompt、不需要修改业务节点。
上层业务禁止直接导入本文件。
"""
import datetime
from typing import Any

from engines.common.retries import with_retry
from engines.contracts.settings import get_settings
from engines.media_agent.web_search.base import BaseSearchClient
from engines.media_agent.web_search.search_results import (
    SearchProviderResponse,
    WebpageResult,
)

# ======================【基础设施配置全部收敛此处】======================
# 溯源搜索 source_search：政府、央媒权威站点白名单
AUTHORITATIVE_SOURCES = (
    "www.gov.cn,news.cn,xinhuanet.com,people.com.cn,"
    "news.cctv.com,chinanews.com.cn"
)
# 实时搜索 realtime_search：社交平台站点白名单
SOCIAL_SOURCES = "weibo.com,zhihu.com,toutiao.com"
# 实时搜索固定时间窗口：近7天
REALTIME_WEEKS = 1
# 三套策略默认返回条数top_k
TOP_K_COMPREHENSIVE = 15
TOP_K_SOURCE = 10
TOP_K_REALTIME = 5
# ======================================================================


class AnspireSearchClient(BaseSearchClient):
    """Anspire网页搜索Provider适配器；继承抽象基类BaseSearchClient"""

    def __init__(self) -> None:
        super().__init__()
        settings = get_settings()
        self.api_key = settings.ANSPIRE_API_KEY
        self.base_url = settings.ANSPIRE_BASE_URL
        self.headers = self.build_request_headers(self.api_key)

    async def comprehensive_search(self, query: str) -> SearchProviderResponse:
        """综合检索：不限站点不限时间；top_k=15"""
        return await self._execute_search(query=query, top_k=TOP_K_COMPREHENSIVE)

    async def source_search(self, query: str) -> SearchProviderResponse:
        """溯源检索：限定政府与中央权威媒体站点；top_k=10"""
        return await self._execute_search(
            query=query,
            top_k=TOP_K_SOURCE,
            insite=AUTHORITATIVE_SOURCES
        )

    async def realtime_search(self, query: str) -> SearchProviderResponse:
        """实时检索：限定社交站点，近一周时间窗口；top_k=5"""
        to_time = datetime.datetime.now()
        from_time = to_time - datetime.timedelta(weeks=REALTIME_WEEKS)
        return await self._execute_search(
            query=query,
            top_k=TOP_K_REALTIME,
            insite=SOCIAL_SOURCES,
            from_time=from_time.strftime("%Y-%m-%d %H:%M:%S"),
            to_time=to_time.strftime("%Y-%m-%d %H:%M:%S"),
        )

    @with_retry
    async def _execute_search(
            self,
            query: str,
            top_k: int,
            insite: str = "",
            from_time: str = "",
            to_time: str = "",
    ) -> SearchProviderResponse:
        """
        内部统一请求入口；组装全部查询参数，发起GET请求；
        @with_retry：网络异常/5xx自动重试；业务4xx直接抛出，不重试。
        """
        params = {
            "query": query,
            "top_k": top_k,
            "Insite": insite,
            "FromTime": from_time,
            "ToTime": to_time,
        }
        resp_dict = await self.send_request(
            method="GET",
            url=self.base_url,
            kwargs={
                "headers": self.headers,
                "params": params
            }
        )
        return self._process_response(resp_dict, query)

    @staticmethod
    def _process_response(response_dict: dict[str, Any], query: str) -> SearchProviderResponse:
        """
        将Anspire原始返回JSON字典映射为内部领域模型SearchProviderResponse / WebpageResult
        仅Provider内部执行；WebpageResult不会向上业务节点透出。
        """
        raw_results = response_dict.get("results", [])
        webpage_list: list[WebpageResult] = []
        for item in raw_results:
            webpage_list.append(
                WebpageResult(
                    title=item.get("title", ""),
                    url=item.get("url", ""),
                    content=item.get("content", ""),
                    date=item.get("date", ""),
                    score=float(item.get("score", 0.0)),
                )
            )
        return SearchProviderResponse(query=query, webpages=webpage_list)


# 本地调试入口，可单独运行测试Anspire三种搜索
if __name__ == "__main__":
    import asyncio

    async def demo() -> None:
        client = AnspireSearchClient()
        q = "高考舆情"
        res_comprehensive = await client.comprehensive_search(q)
        print(f"综合搜索返回条数:{len(res_comprehensive.webpages)}")
        res_source = await client.source_search(q)
        print(f"溯源搜索返回条数:{len(res_source.webpages)}")
        res_realtime = await client.realtime_search(q)
        print(f"实时搜索返回条数:{len(res_realtime.webpages)}")

    asyncio.run(demo())