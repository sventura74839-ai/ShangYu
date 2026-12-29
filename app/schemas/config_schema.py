from pydantic import RootModel, BaseModel, field_validator,Field
from typing import Any


# RootModel：根模型，专门用于**整个模型的实例就是一个容器（字典/列表）本身**，不是对象属性
# BaseModel：普通模型，模型实例是对象，通过 .属性名 访问字段，字段是类里面定义的成员
class ConfigUpdateRequest(RootModel[dict[str, Any]]):
    """
    配置更新请求体模型
    继承 RootModel[dict[str, Any]]：
    表示：这个模型**整个请求体本身就是一个字典**，不是一个包含key/value属性的对象
    例如接收json: {"name":"xxx","age":18}
    解析后：req.root 就是这个字典 {"name":"xxx","age":18}
    对比 BaseModel：
    如果用BaseModel，需要在类内定义字段，比如：
    class ConfigUpdateRequest(BaseModel):
        name: str
        age: int
    只能接收固定字段，无法接收动态未知key的字典。
    RootModel适合：**动态键值对、任意key的字典**场景，比如配置更新，传入的key不固定。
    """
    @field_validator("root")
    @classmethod
    def not_empty(cls, value: dict[str, Any]) -> dict[str, Any]:
        """
        @field_validator：Pydantic V2 的字段校验装饰器
        作用：对指定字段做自定义校验逻辑，在数据解析、模型实例化的时候自动执行。
        这里校验的字段是 "root" —— RootModel的根数据就叫 root。
        参数说明：
        - "root": 指定要校验的字段名，RootModel固定根字段名就是root
        - @classmethod：校验器必须是类方法，pydantic内部调用
        - value：传入待校验的原始数据（这里就是解析出来的字典）

        校验逻辑：
        如果传入的字典是空字典 {}，抛出 ValueError，拒绝请求。
        校验通过则原样返回value，pydantic会把返回值作为最终字段的值。
        """
        if not value:
            raise ValueError("请求体不能为空!")
        return value


class ConfigResponse(BaseModel):
    config:dict[str,Any] = Field(default_factory=dict,description="读取的配置信息")