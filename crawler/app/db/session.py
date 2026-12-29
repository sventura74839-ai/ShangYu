"""
统一数据库会话管理 — 全进程共享单一异步连接池。

数据库配置以 crawler/.env 为准；网页保存和采集任务使用同一个配置来源。
"""

import asyncio
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock
from urllib.parse import quote_plus

from dotenv import dotenv_values, set_key
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from loguru import logger

from app.config import (
    PROJECT_ROOT, DB_DIALECT, DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_CHARSET,
)

_async_session_factory: async_sessionmaker | None = None
_active_db_config: dict | None = None
_engine_lock = asyncio.Lock()
_config_lock = RLock()
_ENV_FILE = PROJECT_ROOT / ".env"
_DB_ENV_KEYS = {
    "host": "DB_HOST", "port": "DB_PORT", "user": "DB_USER",
    "password": "DB_PASSWORD", "db_name": "DB_NAME", "charset": "DB_CHARSET",
}
_DB_DEFAULTS = {
    "host": DB_HOST, "port": DB_PORT, "user": DB_USER,
    "password": DB_PASSWORD, "db_name": DB_NAME, "charset": DB_CHARSET,
}


def _build_url(user: str, password: str, host: str, port: int, db_name: str, charset: str) -> str:
    return f"{DB_DIALECT}+aiomysql://{user}:{quote_plus(password)}@{host}:{port}/{db_name}?charset={charset}"


def save_db_config(
        host: str, port: int, user: str, password: str, db_name: str, charset: str,
) -> None:
    """验证成功后原子更新 .env，仅修改数据库字段，保留其他配置和注释。"""
    params = {
        "host": host, "port": port, "user": user,
        "password": password, "db_name": db_name, "charset": charset,
    }
    with _config_lock:
        _ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        original = _ENV_FILE.read_text(encoding="utf-8-sig") if _ENV_FILE.exists() else ""
        descriptor, temporary_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=_ENV_FILE.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
                stream.write(original)
            for field, key in _DB_ENV_KEYS.items():
                set_key(temporary, key, str(params[field]), quote_mode="always")
            os.replace(temporary, _ENV_FILE)
        finally:
            temporary.unlink(missing_ok=True)
        for field, key in _DB_ENV_KEYS.items():
            os.environ[key] = str(params[field])
    logger.info("数据库配置已保存到 crawler/.env")


def get_db_config() -> dict:
    """每次读取 .env 的当前值，手动编辑文件后刷新页面即可看到新配置。"""
    with _config_lock:
        values = dotenv_values(_ENV_FILE, encoding="utf-8-sig", interpolate=False)
    params = {
        field: values[key] if values.get(key) is not None else _DB_DEFAULTS[field]
        for field, key in _DB_ENV_KEYS.items()
    }
    params["port"] = int(params["port"])
    return params


def create_db_engine(
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        db_name: str | None = None,
        charset: str | None = None,
) -> AsyncEngine:
    """创建异步数据库引擎；显式参数优先，否则使用 .env 当前配置。"""
    params = get_db_config()
    url = _build_url(
        user if user is not None else params["user"],
        password if password is not None else params["password"],
        host if host is not None else params["host"],
        port if port is not None else params["port"],
        db_name if db_name is not None else params["db_name"],
        charset if charset is not None else params["charset"],
    )
    return create_async_engine(url, pool_pre_ping=True, pool_recycle=1800)


async def _get_factory() -> async_sessionmaker:
    global _async_session_factory, _active_db_config
    async with _engine_lock:
        params = get_db_config()
        if _async_session_factory is None or _active_db_config != params:
            await _dispose_current_engine()
            engine = create_db_engine(**params)
            _async_session_factory = async_sessionmaker(engine, expire_on_commit=False)
            _active_db_config = dict(params)
            logger.info(f"异步数据库引擎已初始化: {params['db_name']}")
        return _async_session_factory


@asynccontextmanager
async def get_session() -> AsyncSession:
    factory = await _get_factory()
    async with factory() as session:
        yield session


async def _dispose_current_engine():
    global _async_session_factory, _active_db_config
    if _async_session_factory is not None:
        await _async_session_factory.kw["bind"].dispose()
        _async_session_factory = None
        _active_db_config = None
        logger.info("数据库引擎已关闭")


async def dispose_engine():
    async with _engine_lock:
        await _dispose_current_engine()
