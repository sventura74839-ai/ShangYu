from typing import Callable, Awaitable
from loguru import logger

from engines.common.events import (
    RoleErrorEvent,
    publish_role_error,
    publish_role_result,
    RoleResultEvent,
    publish_role_progress, RoleProgressEvent
)
from engines.common.llm import LLMClient
from engines.common.logger import router_log_by_role
from engines.common.research_graph_runtime import ProgressCallback, ProgressUpdate
from engines.contracts.agent_rules import ROLE_KEY
from engines.common.research_tasks import research_task_manager
from engines.common.reports import get_output_dir
from engines.media_agent.agent import invoke_media_agent
from engines.insight_agent.agent import invoke_insight_agent
# ---------------- AgentHandler 协议定义：所有Agent必须遵守该函数签名 ----------------
AgentHandler = Callable[
    [
        str, str, str, LLMClient, str, ProgressCallback | None,  # progress_callback 进度回调 回调参数可以传"一个返回 Awaitable 的函数"，也可以传 None（不传
    ],
    Awaitable[None]  # 异步函数 没有返回值
]

# 获取输出路径
def run_report_dir(task_id:str,role:ROLE_KEY) -> str:
    """
    为每个角色输出对应的文件夹
    :param task_id:
    :param role:
    :return:
    """
    return f"var/reports/{task_id}/{role}"

class ResearchAgentOrchestrator:

    def __init__(self):
        # 存储每个角色对应的Agent处理函数
        self._agent_handlers:dict[ROLE_KEY,AgentHandler] = {
            "insight": invoke_insight_agent,
            "media": invoke_media_agent
        }

    def dispatch_tasks(self,task_id:str,query:str)->None:
        """
        分发任务给对应的Agent处理
        :param task_id:
        :param query:
        :return:
        """
        print(f"2 [agent_orchestrator.py] 分发任务,{task_id},{query}")
        for role in self._agent_handlers:
            # 获取的外层包装的协程函数 -> 内部调用 -> 多智能体函数
            coro = self._execute_research_task(task_id, role, query)
            research_task_manager.submit_task(coro)


    async def _execute_research_task(self,task_id:str,role:ROLE_KEY,query:str):
        """
            这一层 _execute_research_task 的职责，就是干这 5 件事
	        日志上下文 with router_log_by_role(role)：每个 agent 协程运行时，绑定角色日志；
	        构造 LLMClient.from_role(role)：按角色拿到模型客户端；
	        生成 output_dir 输出路径；
	        try‑except 全局捕获单个 agent 的异常：一个 agent 崩掉，不能把整个 asyncio 事件循环搞炸，打日志；
        :param task_id:
        :param role:
        :param query:
        :return:
        """
        with router_log_by_role(role):

            # todo: 新添加内容
            # ---------- 任务刚启动，发送第一条进度事件 starting 0% ----------
            self._publish_progress(
                task_id,
                role,
                ProgressUpdate(status="starting", message="开始执行研究", progress_pct=0)
            )
            try:
                llm_client = LLMClient.from_role(role)
                output_dir = get_output_dir(task_id,role)
                # 调用对应的Agent处理函数
                print(f"3 [agent_orchestrator.py] 触发任务包装层,进行任务包装! ,{task_id},{query},{role},{output_dir}")
                await self._agent_handlers[role](task_id,
                                                 query,
                                                 role,
                                                 llm_client,
                                                 output_dir,
                                                 # todo: 新添加内容
                                                 # 拆分语法：lambda update: self._publish_progress(task_id, role, update)
                                                 #    lambda：python 匿名函数关键字；
                                                 #    update：是这个匿名函数的【形参变量名】！！
                                                 #    名字叫update，完全是自定义起名，你改成xxx、pu都可以，只是变量名；
                                                 #    但是！调用这个 lambda 的时候，会把一个ProgressUpdate对象赋值给这个形参update。
                                                 #    :冒号后面：是这个 lambda 函数的函数体；
                                                 #    python
                                                 #    self._publish_progress(task_id, role, update)
                                                 #    调用静态方法_publish_progress，传 3 个实参：
                                                 #    task_id：来自外层 orchestrator 当前局部变量（闭包捕获）
                                                 #    role：来自外层 orchestrator 当前局部变量（闭包捕获）
                                                 #    update：就是 lambda 收到的那个入参，也就是 runtime 传过来的 ProgressUpdate 对象
                                                 lambda update: self._publish_progress(task_id, role, update)
                                                 )
            except Exception as e:
                logger.exception("错误详细信息:\n")
                logger.error(f"{role} 研究智能体执行期间出现了异常: {str(e)}")
                # todo 新添加内容
                # 顶层捕获角色任务异常：发布ROLE_ERROR终态事件
                publish_role_error(
                    RoleErrorEvent(task_id=task_id, role=role, error=str(e))
                )
                return
            # todo 新添加内容
            publish_role_result(RoleResultEvent(task_id=task_id, role=role))

    # todo: 新添加内容
    @staticmethod
    def _publish_progress(
            task_id: str, role: ROLE_KEY, update: ProgressUpdate
    ) -> None:
        """发布指定研究角色的进度事件。
        【ROLE_PROGRESS事件唯一收敛出口】
        所有Agent Graph内部各个node上报的进度，全部回调到这里；
        入参：ProgressUpdate（来自research_graph_runtime运行时封装）
        动作：组装强类型RoleProgressEvent pydantic对象 → 调用publish_role_progress，投递事件总线。

        注意：ProgressUpdate里面只有status/message/progress_pct；**不存在section_key**；
        如果需要携带结构化章节，需要扩展ProgressUpdate结构，再同步扩展RoleProgressEvent模型；当前版本不做。
        """
        publish_role_progress(
            RoleProgressEvent(
                task_id=task_id,
                role=role,
                status=update.status,
                message=update.message,
                progress_pct=update.progress_pct
            )
        )
