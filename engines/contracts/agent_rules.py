# 定义不同Agent的规则和五个思考维度
from dataclasses import dataclass
from typing import Literal

ROLE_KEY =Literal["insight","media","host","report"]

# 每一个业务角色（insight/media/host/report），绑定一组固定元数据。
# 现在只有confix_prefix（配置前缀，用来读取环境变量 / 配置文件，例如INSIGHT_ENGINE_XXX），
# 未来可以直接扩展字段
@dataclass(slots=True)
class RoleInfo:
    confix_prefix:str     # 角色的配置前缀
    agent_name:str        # 此处新添加,添加智能体名称,方便打印日志


ROLE_INFOS:dict[ROLE_KEY,RoleInfo]={
    "insight": RoleInfo(confix_prefix="INSIGHT_ENGINE",agent_name="私域检索智能体专家"),
    "media": RoleInfo(confix_prefix="MEDIA_ENGINE",agent_name="公域检索智能体专家"),
    "host": RoleInfo(confix_prefix="HOST",agent_name="研判智能体专家"),
    "report": RoleInfo(confix_prefix="REPORT_ENGINE",agent_name="报告引擎")
}


def role_display_name(role_key: ROLE_KEY) -> str:
    """返回角色的中文展示名。"""
    return ROLE_INFOS[role_key].agent_name
