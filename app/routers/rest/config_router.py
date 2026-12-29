from typing import Any

from  fastapi import APIRouter
from app.schemas.config_schema import ConfigResponse,ConfigUpdateRequest
from app.dependencies import ConfigServiceDep

router = APIRouter(prefix="/api/config",tags=['配置应用路由'])

@router.get("",response_model=ConfigResponse)
def get_config_endpoint(service: ConfigServiceDep):
    """
    获取配置信息
    """
    config_info_dict:dict[str,Any] = service.get_config_info()
    return ConfigResponse(config=config_info_dict)

@router.post("")
def update_config_endpoint(
        request: ConfigUpdateRequest,
        service: ConfigServiceDep

):
    """
    更新配置信息
    :param request:
    :param service:
    :return:
    """
    service.update_config_info(request.root)
    return {"status":"ok"}
