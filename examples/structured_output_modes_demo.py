"""用相同任务对比三种结构化输出模式。

从项目根目录运行，末尾指定一种模式；省略时使用 function_calling：
    .venv/Scripts/python.exe -X utf8 -m examples.structured_output_modes_demo function_calling

实际运行会使用项目的 Host 模型配置，向模型接口发送一次生成请求。
不同模型、接口支持的模式不同，本示例不会自动切换模式。
"""

import asyncio
import json
import sys
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from engines.common.llm import LLMClient


class SentimentResult(BaseModel):
    """一条评论的情感分析结果。"""

    sentiment: Literal["正面", "中性", "负面"] = Field(description="评论的情感倾向")
    reason: str = Field(description="判断依据")


COMMENT = "这款产品用起来很顺手，我很满意。"


def common_messages():
    return [
        SystemMessage(content="你是一名舆情分析助手，请判断用户评论的情感倾向并说明依据。"),
        HumanMessage(content=COMMENT),
    ]


async def demo_json_schema(model) -> SentimentResult:
    """原生结构化输出：通过专门的接口配置传递字段规则。"""
    structured_model = model.with_structured_output(
        SentimentResult,
        method="json_schema",
        strict=True,  # 需要模型接口支持该模式及严格约束。
    )
    return await structured_model.ainvoke(common_messages())


async def demo_function_calling(model) -> SentimentResult:
    """把结果模板转成工具定义，从工具调用参数中取得分析结果。"""
    structured_model = model.with_structured_output(
        SentimentResult,
        method="function_calling",
    )
    return await structured_model.ainvoke(common_messages())


async def demo_json_mode(model) -> SentimentResult:
    """请求合法 JSON；目标字段规则另行写进提示词。"""
    structured_model = model.with_structured_output(
        SentimentResult,
        method="json_mode",
    )
    schema_text = json.dumps(SentimentResult.model_json_schema(), ensure_ascii=False)
    messages = [
        SystemMessage(content=(
            "你是一名舆情分析助手。判断评论的情感倾向，并只返回一个合法 JSON 对象。"
            "不要使用 Markdown 代码块，不要输出额外说明。"
            f"JSON 必须符合以下字段规则：{schema_text}"
        )),
        HumanMessage(content=COMMENT),
    ]
    return await structured_model.ainvoke(messages)


async def main(mode: str = "function_calling") -> None:
    demos = {
        "json_schema": demo_json_schema,
        "function_calling": demo_function_calling,
        "json_mode": demo_json_mode,
    }
    if mode not in demos:
        raise ValueError(f"不支持的模式：{mode}，可选值：{', '.join(demos)}")

    # 复用项目现有配置，不在示例里填写密钥。
    client = LLMClient.from_role("host")
    # 为了观察底层模式，教学示例直接使用这个内部构建方法。
    model = client._build_chat_model(is_structured=True)
    result = await demos[mode](model)

    print("使用的模式：", mode)
    print("返回对象类型：", type(result).__name__)
    print("情感倾向：", result.sentiment)
    print("判断依据：", result.reason)
    print("转成字典：", result.model_dump())


if __name__ == "__main__":
    selected_mode = sys.argv[1] if len(sys.argv) > 1 else "function_calling"
    asyncio.run(main(selected_mode))
