from engines.common.llm import LLMClient
from engines.common.research_graph_runtime import (
    ProgressCallback,
    ResearchRunContext,
    handle_research_graph,
)
from engines.insight_agent.graph import build_graph


async def invoke_insight_agent(
        run_id: str, # 唯一标识 task_id
        query:str , # 查询的问题
        role: str , # 角色
        llm_client: LLMClient, # 模型客户端对象
        output_dir:str, # 输出目录
        progress_callback: ProgressCallback | None = None # 进度回调，可不传
):
    """
    调用私域代理查询数据
    :param run_id:
    :param query:
    :param role:
    :param llm_client:
    :param output_dir:
    :param progress_callback:
    :return:
    """
    context = ResearchRunContext(
        task_id=run_id,
        role=role,
        llm_client=llm_client,
        output_dir=output_dir,
        progress_callback=progress_callback,
    )
    await handle_research_graph(
        context,
        build_graph(context),
        query,
    )
