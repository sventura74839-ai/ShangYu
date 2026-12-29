"""
app/api/research_router.py
研究任务顶层HTTP路由模块

职责：
对外暴露舆情任务的两个核心HTTP接口：
1. POST /api/research：【启动研究任务入口】前端传入query，创建任务，后台异步启动完整舆情流水线；接口立刻返回task_id，**不会阻塞等待任务执行完成**；
    > 注意：本接口仅仅是提交任务到后台；任务真正执行全部在research_task_manager后台协程；
    > 返回task_id之后，前端两件事：
    > ① 拿着task_id去建立SSE长连接：GET /api/events/stream?task_id=xxx，实时接收进度；
    > ② 后续可以用task_id调用 /api/research/results 拉取已经产出的角色报告md文本。

2. GET /api/research/results：【获取已经产出的角色结果】传入task_id，读取磁盘上insight/media已经生成好的report.md，返回文本给前端；
    > 这个是**轮询拉取结果的兜底接口**；SSE只推进度事件，不会把大篇md报告文本塞进SSE流（避免SSE报文巨大）；报告正文单独走这个http接口拉磁盘文件。

依赖：
ResearchServiceDep：顶层编排服务；
schema：ResearchRequest/ResearchResponse/ResearchResultsResponse 为pydantic入参出参模型。

"""
from fastapi import APIRouter
from app.dependencies import ResearchServiceDep
from app.schemas.research_schema import (
    ResearchRequest,
    ResearchResponse,
    ResearchResultsResponse
)

router = APIRouter(prefix="/api/research", tags=["研究路由"])


@router.post("", response_model=ResearchResponse, description="开始研究接口")
async def start_research_endpoint(payload: ResearchRequest, service: ResearchServiceDep):
    """POST /api/research 启动研究工作流
    入参：ResearchRequest，里面携带用户研究query；
    业务流程：
    1. 调用service.research(query)；内部创建task，调用orchestrator分发insight/media后台任务；
    2. 接口立刻返回task_id；任务在后台协程异步运行；HTTP请求不阻塞；

    前端调用之后标准流程：
    1. 拿到返回task_id；
    2. 建立SSE长连接 /api/events/stream?task_id=xxx 监听实时进度；
    3. SSE收到insight/media角色ROLE_RESULT之后，可以调用GET /api/research/results拉取md原文；
    4. 后续Host研判完成之后，手动调用报告模块接口生成综合报告。
    """
    return ResearchResponse(task_id=service.research(payload.query))


@router.get("/results", response_model=ResearchResultsResponse, description="获取研究结果接口")
async def get_research_result_endpoint(
        service: ResearchServiceDep,
        task_id: str
):
    """获取指定研究任务的各角色结果
    作用：兜底HTTP查询接口；读取磁盘已经落盘的insight/media report.md原始文本；
    注意：
    1. 不会等待任务完成；有什么文件就读什么文件；如果角色还没跑完、report.md还不存在，该role就不会出现在results字典；
    2. **这里只能拿到insight/media的角色原始章节报告；拿不到Host研判结果，拿不到最终综合报告；**
    3. 最终综合报告需要调用报告模块下载接口获取。
    """
    resolved_task_id, research_results = service.get_research_results(task_id)
    return ResearchResultsResponse(task_id=resolved_task_id, results=research_results)