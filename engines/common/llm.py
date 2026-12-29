from __future__ import annotations
from dataclasses import dataclass
from typing import Any,TypeVar

from langchain.chat_models import init_chat_model
from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage
from pydantic import BaseModel

from engines.common.retries import with_retry
from engines.contracts.agent_rules import ROLE_KEY, ROLE_INFOS , RoleInfo


from engines.contracts.settings import get_settings

# 定义模型返回的数据的泛型
T = TypeVar("T", bound=BaseModel)  # BaseModel类型

@dataclass(slots=True,frozen=True)
class LLMClient:
    """
    模型客户端
    """
    model_name:str
    model_provider_name:str
    api_key:str
    base_url:str

    @classmethod
    def from_role(cls,role:ROLE_KEY) -> LLMClient:
        """
        根据AGENT角色,获取对应的LLM客户端参数
        :param role: 角色名
        :return: 当前客户端参数对象
        """
        # 1. 获取角色的信息对象
        role_info:RoleInfo = ROLE_INFOS.get(role)
        # 2. 获取前缀信息
        config_prefix:str  = role_info.confix_prefix
        # 3. 获取配置对象
        settings = get_settings()
        return cls(
            model_name=getattr(settings,f"{config_prefix}_MODEL_NAME"),
            model_provider_name=getattr(settings,f"{config_prefix}_MODEL_PROVIDER"),
            api_key=getattr(settings,f"{config_prefix}_API_KEY"),
            base_url=getattr(settings,f"{config_prefix}_BASE_URL")
        )

    def _build_chat_model(self, is_structured: bool):
        """
        利用langchain,构建模型对象
        :param is_structured:
        :return:
        """
        model_name = self.model_name.lower()
        kwargs: dict[str, Any] = {}
        """
        Kimi‑k2.6 /k2.5 默认开启思考模式，模型会先输出一段 reasoning_content（思考推理文本），再输出真正的回答内容Kimi ...。
        当你使用 response_format=json_schema 结构化输出时：
        模型会把思考过程混入输出，导致返回的 JSON 被破坏、解析失败；
        关闭思考 thinking.type:disabled，模型就不会输出推理片段，只输出干净 JSON，适配结构化解析。
        """
        if is_structured and ("kimi" in model_name or "moonshot" in model_name):
            # 禁用思考模式
            kwargs['extra_body'] = {
                "thinking": {
                    "type": "disabled"
                }
            }

        return init_chat_model(
            model_provider=self.model_provider_name,
            model=self.model_name,
            api_key=self.api_key,
            base_url=self.base_url,
            **kwargs
        )

    def _build_input(self, system_prompt: str, user_prompt: str) -> list[BaseMessage]:
        """
        构建提示词函数
        :param system_prompt:
        :param user_prompt:
        :return:
        """

        return [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]

    @with_retry
    async def generate_text(self,
                            system_prompt: str,
                            user_prompt: str) -> str:
        """
        返回LLM的文本消息内容
        :param system_prompt:
        :param user_prompt:
        :return:
        """
        # 1. 实例化llm_client
        llm_client = self._build_chat_model(is_structured=False)
        # 2. 调用ainvoke()/astream()
        final_chunks = []
        async for chunk in llm_client.astream(self._build_input(system_prompt, user_prompt)):
            if text := chunk.text:
                final_chunks.append(text)
        # 3. 返回
        return "".join(final_chunks)

    @with_retry
    async def generate_object(self,
                              system_prompt: str,
                              user_prompt: str,
                              object_model: type[T]
                              ) -> T:
        """
        返回Pydantic处理后的结构化对象
        :param system_prompt:
        :param user_prompt:
        :param object_model:
        :return:
        """

        # 1. 实例化llm_client
        llm_client = self._build_chat_model(is_structured=True)

        # 2. 调用结构化设置方法和执行
        """
        1. method="json_schema"（你现在用的）
        模型服务端硬约束，官方原生能力LangChain ...
        把你的 Pydantic 结构直接发给模型 API，服务器强制要求必须按这个格式返回。
        ✅约束最强，嵌套复杂结构很稳。
        ❌不是所有模型支持，Kimi‑k2.5/2.6 支持，k2.7‑code/k3 不支持。
        坑：Kimi 开启思考模式会污染 JSON，必须关掉 thinking。
        
        2. method="function_calling"（万能兜底）
        假装调用工具，借工具调用能力输出结构LangChain
        LangChain 偷偷造一个假工具，告诉模型：“调用这个工具，参数填成你要的结果”。
        ✅兼容性最好，只要模型支持工具调用就能跑。
        ❌约束弱于 json_schema，部分模型容易出异常。
        模型不支持 json_schema 的时候，就用这个。
        
        3. method="json_mode"（最弱）
        只保证输出是 JSON 字符串，不规定字段LangChain ...
        只告诉模型：返回 JSON。字段、类型全靠你写提示词说服模型。
        ✅几乎所有模型都支持。
        ❌没有 schema 校验，模型可以乱返回字段，容易解析失败。
        只适合超简单场景，复杂业务别用。
        """
        structured_output = llm_client.with_structured_output(object_model,
                                                              method="function_calling")  # 100%输出结构化对象   面试：如何保证llm输出结构化对象？
        llm_result = await structured_output.ainvoke(self._build_input(system_prompt, user_prompt))
        if llm_result is None:
            raise ValueError(f"{self.model_name}模型调用失败，返回None")
        # 3. 返回
        return llm_result


# ===========================================测试=============================
# 自定义Pydantic返回模型，HOST agent场景：主机信息分析结果
class HostAnalyzeResult(BaseModel):
    host_name: str
    os_type: str
    cpu_core: int
    memory_gb: float
    risk_level: str  # low / medium / high
    suggest_actions: list[str]


async def test_host_agent_llm():
    # 使用HOST角色构建LLMClient
    client = LLMClient.from_role(role="host")

    print(f"✅加载HOST角色模型: {client.model_name}")

    # 1. 测试普通文本生成
    print("\n===== 测试 generate_text 文本输出 =====")
    text_resp = await client.generate_text(
        system_prompt="你是主机运维助手，简短回答问题",
        user_prompt="简单描述Linux系统特点"
    )
    print(f"文本返回:\n{text_resp}")

    # 2. 测试结构化对象输出 generate_object
    print("\n===== 测试 generate_object 结构化输出 =====")
    obj_resp: HostAnalyzeResult = await client.generate_object(
        system_prompt="你是主机安全分析专家，按照给定结构输出主机分析结果",
        user_prompt="分析一台Linux服务器：8核CPU，16G内存，存在弱密码风险",
        object_model=HostAnalyzeResult
    )

    print("✅结构化对象返回：")
    print(f"主机名: {obj_resp.host_name}")
    print(f"系统: {obj_resp.os_type}")
    print(f"CPU核心: {obj_resp.cpu_core}")
    print(f"内存GB: {obj_resp.memory_gb}")
    print(f"风险等级: {obj_resp.risk_level}")
    print(f"建议操作: {obj_resp.suggest_actions}")
    # 可以直接转字典
    print(f"\n完整dict: {obj_resp.model_dump()}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(test_host_agent_llm())
# ====================== 测试代码 END ======================
