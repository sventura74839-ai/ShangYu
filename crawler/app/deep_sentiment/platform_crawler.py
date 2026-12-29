#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
平台爬虫管理器 — 通过直接导入 MediaCrawler 模块执行多平台爬取。

配置通过修改 MediaCrawler 的 config 模块变量传递，替代原来的子进程模式。
"""

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Dict
from loguru import logger

from app.config import (
    DB_DIALECT,
    DEFAULT_MAX_NOTES, DEFAULT_LOGIN_TYPE, SUPPORTED_PLATFORMS,
    CRAWLER_HEADLESS, CRAWLER_ENABLE_CDP_MODE, CRAWLER_DISABLE_SSL_VERIFY,
)
from app.db.session import get_db_config
from app.task_logging import crawl_log_context, exception_summary

MEDIACRAWLER_PATH = Path(__file__).resolve().parent.parent.parent / "MediaCrawler"


class PlatformCrawler:
    """平台爬虫管理器 — 直接调用 MediaCrawler 模块"""

    def __init__(self):
        self.crawl_stats: Dict = {}
        logger.info("初始化平台爬虫管理器（直接调用模式）")

    def _init_common_config(
        self, keywords: List[str], max_notes: int, login_type: str,
    ) -> None:
        """注入 MediaCrawler 公共配置"""
        is_postgresql = (DB_DIALECT or "mysql").lower() in ("postgresql", "postgres")
        save_data_option = "postgresql" if is_postgresql else "db"
        db_params = get_db_config()

        prev_cwd = os.getcwd()   # 记住当前目录
        os.chdir(str(MEDIACRAWLER_PATH))  # 切到 MediaCrawler 目录
        sys.path.insert(0, str(MEDIACRAWLER_PATH))
        try:
            import config as mc_config
            mc_config.KEYWORDS = ",".join(keywords)
            mc_config.LOGIN_TYPE = login_type
            mc_config.CRAWLER_TYPE = "search"
            mc_config.CRAWLER_MAX_NOTES_COUNT = max_notes
            mc_config.HEADLESS = CRAWLER_HEADLESS
            mc_config.ENABLE_CDP_MODE = CRAWLER_ENABLE_CDP_MODE
            mc_config.DISABLE_SSL_VERIFY = CRAWLER_DISABLE_SSL_VERIFY
            mc_config.ENABLE_GET_COMMENTS = True
            mc_config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = 20
            mc_config.SAVE_DATA_OPTION = save_data_option

            from config import db_config as mc_db_config
            mc_db_config.MYSQL_DB_HOST = db_params["host"]
            mc_db_config.MYSQL_DB_PORT = int(db_params["port"])
            mc_db_config.MYSQL_DB_USER = db_params["user"]
            mc_db_config.MYSQL_DB_PWD = db_params["password"]
            mc_db_config.MYSQL_DB_NAME = db_params["db_name"]
            mc_db_config.mysql_db_config.update({
                "host": db_params["host"],
                "port": int(db_params["port"]),
                "user": db_params["user"],
                "password": db_params["password"],
                "db_name": db_params["db_name"],
            })
        finally:
            os.chdir(prev_cwd)  #  无论成功或异常，都切回原目录

    async def _run_crawler_async(
        self, platform: str, keywords: List[str],
        login_type: str, max_notes: int,
    ) -> Dict:
        with crawl_log_context(platform=platform):
            return await self._crawl_platform(platform, keywords, login_type, max_notes)

    async def _crawl_platform(
        self, platform: str, keywords: List[str], login_type: str, max_notes: int,
    ) -> Dict:
        """异步执行单个平台的爬取"""
        logger.info(
            f"开始爬取平台: {platform}, 关键词: {len(keywords)} 个, "
            f"登录方式: {login_type}"
        )

        start_time = datetime.now()

        prev_cwd = os.getcwd()
        os.chdir(str(MEDIACRAWLER_PATH))
        sys.path.insert(0, str(MEDIACRAWLER_PATH))

        try:
            import config as mc_config
            mc_config.PLATFORM = platform

            from main import CrawlerFactory
            crawler = CrawlerFactory.create_crawler(platform=platform)
            await crawler.start()

            end_time = datetime.now()
            duration = (end_time - start_time).total_seconds()

            crawl_stats = {
                "platform": platform,
                "keywords_count": len(keywords),
                "duration_seconds": duration,
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "success": True,
                "notes_count": None,
                "comments_count": None,
                "errors_count": 0,
            }

            keyword_results = getattr(crawler, "search_results", None)
            if isinstance(keyword_results, dict):
                completed = sum(bool(item.get("success")) for item in keyword_results.values())
                notes_count = sum(item.get("notes_count", 0) for item in keyword_results.values())
                errors = [f"{keyword}: {item.get('error')}" for keyword, item in keyword_results.items() if not item.get("success")]
                crawl_stats.update(
                    success=completed > 0, notes_count=notes_count,
                    keyword_results=keyword_results,
                    errors_count=sum(item.get("status") in ("failed", "partial") for item in keyword_results.values()),
                    status="completed" if completed == len(keywords) else "partial" if completed or notes_count else "failed",
                )
                if errors or not completed:
                    crawl_stats["error"] = "；".join(errors) or "没有成功采集到视频的关键词"

            self.crawl_stats[platform] = crawl_stats
            logger.info(f"{platform} 流程结束 success={crawl_stats['success']}，耗时: {duration:.1f}秒")
            return crawl_stats

        except SystemExit as exc:
            # 第三方平台的 sys.exit(0) 也必须作为失败返回，不能结束整个采集任务。
            error = f"{platform} 采集提前退出 (exitcode={exc.code})，请检查登录状态"
            logger.exception(error)
            return {"success": False, "error": error, "platform": platform}
        except Exception as e:
            error = exception_summary(e)
            logger.exception(f"{platform} 爬取异常: {error}")
            return {"success": False, "error": error, "platform": platform}
        finally:
            os.chdir(prev_cwd)

    def run_crawler(
        self, platform: str, keywords: List[str],
        login_type: str = None, max_notes: int = None,
    ) -> Dict:
        """运行单个平台的爬虫（同步入口）"""
        if platform not in SUPPORTED_PLATFORMS:
            raise ValueError(f"不支持的平台: {platform}")
        if not keywords:
            raise ValueError("关键词列表不能为空")

        if login_type is None:
            login_type = DEFAULT_LOGIN_TYPE
        if max_notes is None:
            max_notes = DEFAULT_MAX_NOTES

        self._init_common_config(keywords, max_notes, login_type)
        return asyncio.run(
            self._run_crawler_async(platform, keywords, login_type, max_notes)
        )

    async def run_multi_platform_crawl_by_keywords(
        self, keywords: List[str], platforms: List[str],
        login_type: str = None, max_notes_per_keyword: int = None,
    ) -> Dict:
        """基于关键词的多平台爬取"""
        if login_type is None:
            login_type = DEFAULT_LOGIN_TYPE
        if max_notes_per_keyword is None:
            max_notes_per_keyword = DEFAULT_MAX_NOTES

        logger.info(
            f"开始全平台关键词爬取: {len(keywords)} 个关键词 × {len(platforms)} 个平台 "
            f"= {len(keywords) * len(platforms)} 个任务"
        )

        total_stats = {
            "total_keywords": len(keywords),
            "total_platforms": len(platforms),
            "total_tasks": len(keywords) * len(platforms),
            "successful_tasks": 0,
            "failed_tasks": 0,
            "total_notes": 0,
            "total_comments": 0,
            "keyword_results": {},
            "platform_summary": {},
        }

        for platform in platforms:
            total_stats["platform_summary"][platform] = {
                "successful_keywords": 0, "failed_keywords": 0,
                "total_notes": None, "total_comments": None,
            }

        self._init_common_config(keywords, max_notes_per_keyword, login_type)

        for platform in platforms:
            logger.info(f"在 {platform} 平台爬取所有关键词")

            try:
                result = await self._run_crawler_async(
                    platform, keywords, login_type, max_notes_per_keyword,
                )

                # 新版抖音/快手按关键词给结果；其他平台兼容原来的整个平台结果。
                per_keyword = result.get("keyword_results")
                summary = total_stats["platform_summary"][platform]
                for keyword in keywords:
                    item = ({**per_keyword.get(keyword, {"success": False, "error": "关键词未执行"}), "platform": platform}
                            if isinstance(per_keyword, dict) else result)
                    total_stats["keyword_results"].setdefault(keyword, {})[platform] = item
                    if item.get("success"):
                        total_stats["successful_tasks"] += 1
                        summary["successful_keywords"] += 1
                    else:
                        total_stats["failed_tasks"] += 1
                        summary["failed_keywords"] += 1
                for result_key, total_key in (("notes_count", "total_notes"), ("comments_count", "total_comments")):
                    count = result.get(result_key)
                    summary[total_key] = count
                    previous = total_stats[total_key]
                    total_stats[total_key] = previous + count if previous is not None and count is not None else None
                if summary["failed_keywords"]:
                    logger.warning(f"  {platform}: {summary['successful_keywords']}/{len(keywords)} 个关键词采集成功；{result.get('error', '')}")
                else:
                    logger.info(f"  {platform} 爬取成功")

            except Exception as e:
                total_stats["failed_tasks"] += len(keywords)
                total_stats["platform_summary"][platform]["failed_keywords"] = len(keywords)
                error_result = {"success": False, "error": exception_summary(e)}
                total_stats["total_notes"] = None
                total_stats["total_comments"] = None
                for keyword in keywords:
                    total_stats["keyword_results"].setdefault(keyword, {})[platform] = error_result
                logger.error(f"  {platform} 异常: {e}")

        success_rate = (
            total_stats['successful_tasks'] / total_stats['total_tasks'] * 100
            if total_stats['total_tasks'] else 0
        )
        logger.info(
            f"全平台爬取完成: {total_stats['successful_tasks']}/{total_stats['total_tasks']} "
            f"成功 ({success_rate:.1f}%)"
        )

        return total_stats

    def get_crawl_statistics(self) -> Dict:
        """获取爬取统计信息"""
        return {
            "platforms_crawled": list(self.crawl_stats.keys()),
            "total_platforms": len(self.crawl_stats),
            "detailed_stats": self.crawl_stats,
        }
