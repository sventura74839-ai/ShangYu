from typing import Any
from engines.contracts.settings import get_settings, reload_settings, ENV_FILE
from dotenv import set_key
import os

# 白名单：允许通过接口读写修改的 .env 配置key
# 注意：必须和 Settings 类中字段保持一致，不在列表中的key禁止修改
ALLOWED_CONFIG_KEYS = [
    "DB_HOST", "DB_PORT", "DB_USER", "DB_NAME",
    "INSIGHT_ENGINE_API_KEY", "INSIGHT_ENGINE_BASE_URL", "INSIGHT_ENGINE_MODEL_NAME", "INSIGHT_ENGINE_MODEL_PROVIDER",
    "MEDIA_ENGINE_API_KEY", "MEDIA_ENGINE_BASE_URL", "MEDIA_ENGINE_MODEL_NAME", "MEDIA_ENGINE_MODEL_PROVIDER",
    "REPORT_ENGINE_API_KEY", "REPORT_ENGINE_BASE_URL", "REPORT_ENGINE_MODEL_NAME", "REPORT_ENGINE_MODEL_PROVIDER",
    "HOST_API_KEY", "HOST_BASE_URL", "HOST_MODEL_NAME", "HOST_MODEL_PROVIDER",
    "SEARCH_SWITCH", "TAVILY_API_KEY", "TAVILY_BASE_URL",
    "ANSPIRE_API_KEY", "ANSPIRE_BASE_URL"
]


def _mark_secret(value: str) -> str:
    """
    密钥脱敏工具函数
    对API_KEY类敏感字段做掩码，只展示末尾4位，其余用****替代
    :param value:原始密钥字符串
    :return:脱敏后的字符串
    """
    if not value:
        return ""
    return f"****{value[-4:]}"


class ConfigService:
    """
    配置服务：负责读取、更新系统.env配置
    1. 读取配置：从pydantic‑settings的Settings读取，敏感API_KEY脱敏返回
    2. 更新配置：白名单校验，写入.env文件、更新进程环境变量、清空缓存重新加载配置
    """

    def get_config_info(self) -> dict[str, Any]:
        """
        获取前端展示用配置信息
        遍历白名单key，读取settings配置，API_KEY做脱敏处理
        :return: 配置字典，敏感密钥已经掩码
        """
        config_info: dict[str, Any] = {}
        # 获取全局缓存的Settings实例
        settings = get_settings()

        for key in ALLOWED_CONFIG_KEYS:
            # 从settings对象获取对应配置值，不存在返回None
            raw_value: str = getattr(settings, key, None)
            # None转为空字符串，避免返回None给前端
            value = "" if raw_value is None else str(raw_value)

            # 如果是API_KEY结尾的密钥字段，执行脱敏
            if key.endswith("_API_KEY"):
                value = _mark_secret(value)

            config_info[key] = value
        return config_info

    def update_config_info(self, config_info: dict[str, Any]):
        """
        更新系统配置
        流程：
        1. 校验传入的key全部在白名单ALLOWED_CONFIG_KEYS内，不允许未知key
        2. 写入 .env 文件持久化
        3. 更新当前进程 os.environ 环境变量
        4. 清空lru_cache缓存，重新加载Settings配置
        :param config_info: 需要更新的配置字典 {key:value}
        :return: 重新加载后的Settings对象
        :raises ValueError: 如果传入不在白名单的key
        """
        # 1.白名单校验：找出不在允许列表的key
        unknown_keys = [key for key in config_info if key not in ALLOWED_CONFIG_KEYS]
        if unknown_keys:
            raise ValueError(f"不支持不允许的配置: {'、'.join(unknown_keys)}")

        # 2.循环更新每一项配置
        for key, value in config_info.items():
            # 写入.env文件持久保存，quote_mode="never" 不自动加引号 ''  否则 .env  KEY = 'value'
            set_key(ENV_FILE, key, value, quote_mode="never")
            # 更新当前进程内存中的环境变量
            os.environ[key] = value
        # 3.清空get_settings的lru_cache缓存，重新实例化Settings
        # ⚠️注意：只清空缓存；如果业务代码已经持有旧settings变量，依旧是旧对象！
        reload_settings()
