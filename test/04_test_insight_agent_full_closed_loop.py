"""
InsightAgent 完整闭环测试
直接调用入口函数 invoke_insight_agent
全部节点交给LangGraph自动调度：
证据检索 → 重排 → 证据分配章节 → 章节预处理 → 游标循环生成章节 → 报告汇总 → 报告持久化落盘
"""
import asyncio
import uuid
from pathlib import Path
from loguru import logger

from engines.common.llm import LLMClient
from engines.insight_agent.agent import invoke_insight_agent


async def test_insight_agent_closed_loop():
    # 生成唯一run_id，防止目录冲突
    run_id = f"insight‑closed‑{uuid.uuid4().hex[:8]}"
    query = "高考舆情热点分析"
    role = "insight"

    output_dir = Path(f"./var/reports/{run_id}")
    output_dir.mkdir(parents=True, exist_ok=True)

    logger.info(f"🚀 启动InsightAgent闭环测试 run_id={run_id} query={query}")

    # 根据角色构造LLM客户端，和生产逻辑完全一致
    llm_client = LLMClient.from_role(role)

    # ===== 调用对外入口函数，完整闭环，所有节点由LangGraph内部调度 =====
    await invoke_insight_agent(
        run_id=run_id,
        query=query,
        role=role,
        llm_client=llm_client,
        output_dir=str(output_dir),
        progress_callback=None
    )

    logger.info(f"✅ Agent闭环执行完成，输出目录: {output_dir.resolve()}")
    print("\n==================== 闭环测试结束 ====================")
    print(f"报告文件生成位置：{output_dir.resolve()}")


if __name__ == "__main__":
    asyncio.run(test_insight_agent_closed_loop())