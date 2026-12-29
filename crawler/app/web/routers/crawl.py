# -*- coding: utf-8 -*-
"""爬虫操作路由 — 数据库初始化、任务启动/停止/查询"""

import time as _time
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Response
from loguru import logger

from app.config import (
    SUPPORTED_PLATFORMS, DEFAULT_MAX_KEYWORDS, DEFAULT_MAX_NOTES, DEFAULT_LOGIN_TYPE,
)
from app.db.session import create_db_engine, get_db_config, save_db_config, dispose_engine
from app.web.schemas import (
    TaskType,
    DbConfigResponse,
    DbInitRequest,
    DbInitResponse,
    CrawlStartRequest,
    TaskCreatedResponse,
    TaskListResponse,
)
from app.web.services.task_manager import TaskManager

router = APIRouter(prefix="/api", tags=["crawl"])
_task_manager: TaskManager = None  # 由 main.py 在启动时注入


def init_task_manager():
    global _task_manager
    if _task_manager is None:
        _task_manager = TaskManager()
    return _task_manager


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ====================== 数据库初始化 ======================

@router.get("/db-config", response_model=DbConfigResponse)
def get_database_config(response: Response):
    params = get_db_config()
    response.headers["Cache-Control"] = "no-store"
    return DbConfigResponse(
        host=params["host"], port=params["port"], user=params["user"],
        db_name=params["db_name"], charset=params["charset"],
        password=params["password"],
        password_configured=bool(params["password"]),
    )


@router.post("/init-db", response_model=DbInitResponse)
async def init_database(req: DbInitRequest):
    start = _time.time()
    password = req.password
    if password is None:
        current = get_db_config()
        if any(getattr(req, field) != current[field] for field in ("host", "port", "user")):
            raise HTTPException(
                status_code=400,
                detail="主机、端口或用户名已更改，请重新输入数据库密码。",
            )
        password = current["password"]

    engine = create_db_engine(
        host=req.host, port=req.port, user=req.user,
        password=password, db_name=req.db_name, charset=req.charset,
    )

    tables_created = []

    try:
        from app.db.models import Base as CrawlerBase
        from database.models import Base as MediaCrawlerBase
        async with engine.begin() as conn:
            await conn.run_sync(CrawlerBase.metadata.create_all)
            await conn.run_sync(MediaCrawlerBase.metadata.create_all)
        tables_created = sorted(set(CrawlerBase.metadata.tables) | set(MediaCrawlerBase.metadata.tables))
        await dispose_engine()
        save_db_config(
            host=req.host, port=req.port, user=req.user,
            password=password, db_name=req.db_name, charset=req.charset,
        )
        logger.info("[init-db] 数据库表检查完成，连接配置已保存")
    except Exception as e:
        elapsed = round(_time.time() - start, 2)
        return DbInitResponse(
            success=False,
            message="数据库初始化或配置保存失败，原配置未被新连接参数覆盖",
            tables_created=tables_created,
            elapsed_seconds=elapsed,
            error=str(e),
        )
    finally:
        await engine.dispose()

    elapsed = round(_time.time() - start, 2)

    return DbInitResponse(
        success=True,
        message=f"数据库配置已保存，已检查并初始化 {len(tables_created)} 张表",
        tables_created=tables_created,
        elapsed_seconds=elapsed,
    )


# ====================== 爬虫任务启动 ======================

def _resolve_request(req: CrawlStartRequest) -> dict:
    """解析请求参数，应用默认值。"""
    platforms = req.platforms if req.platforms else None
    if platforms is None:
        platforms = SUPPORTED_PLATFORMS

    return {
        "target_date": req.target_date or date.today().isoformat(),
        "platforms": platforms,
        "sources": req.sources,
        "max_keywords": req.max_keywords or DEFAULT_MAX_KEYWORDS,
        "max_notes": req.max_notes or DEFAULT_MAX_NOTES,
        "login_type": req.login_type or DEFAULT_LOGIN_TYPE,
    }


@router.post("/crawl/broad_topic", response_model=TaskCreatedResponse)
async def start_broad_topic(req: CrawlStartRequest = CrawlStartRequest()):
    config = _resolve_request(req)
    config.pop("platforms", None)
    config.pop("login_type", None)
    config.pop("max_notes", None)

    try:
        task_id = _task_manager.start_task(TaskType.broad_topic, config)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    return TaskCreatedResponse(
        task_id=task_id, status="pending", type=TaskType.broad_topic, created_at=_now_iso()
    )


@router.post("/crawl/deep_sentiment", response_model=TaskCreatedResponse)
async def start_deep_sentiment(req: CrawlStartRequest = CrawlStartRequest()):

    config = _resolve_request(req)
    config.pop("sources", None)

    try:
        task_id = _task_manager.start_task(TaskType.deep_sentiment, config)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    return TaskCreatedResponse(
        task_id=task_id, status="pending", type=TaskType.deep_sentiment, created_at=_now_iso()
    )


@router.post("/crawl/pipeline", response_model=TaskCreatedResponse)
async def start_pipeline(req: Optional[CrawlStartRequest] = None):
    if req is None:
        req = CrawlStartRequest()
    config = _resolve_request(req)

    try:
        task_id = _task_manager.start_task(TaskType.pipeline, config)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))

    return TaskCreatedResponse(
        task_id=task_id, status="pending", type=TaskType.pipeline, created_at=_now_iso()
    )


# ====================== 任务查询与停止 ======================

@router.get("/crawl/tasks", response_model=TaskListResponse)
async def list_tasks(limit: int = 20):
    return _task_manager.list_tasks(limit)


@router.get("/crawl/tasks/{task_id}")
async def get_task(task_id: str):
    task = _task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.post("/crawl/tasks/{task_id}/stop")
async def stop_task(task_id: str):
    ok = _task_manager.stop_task(task_id)
    if not ok:
        raise HTTPException(status_code=400, detail="无法停止该任务（可能已结束或不存在）")
    return {"success": True, "message": "已发送停止信号"}
