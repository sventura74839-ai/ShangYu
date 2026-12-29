"""
app/services/research_service.py
顶层研究任务编排服务；是整个舆情业务的最上层业务入口

两大对外方法：
1. research(query)：创建任务记录，生成task_id，调用OrchestratorAgent.dispatch_task，提交insight/media两个角色后台任务；返回task_id；
    > 职责边界：**只做任务创建+分发Agent任务；本服务不执行任何Agent业务逻辑；真正执行交给OrchestratorAgent。**
2. get_research_results(task_id)：根据task_id，遍历insight/media角色目录，读取磁盘report.md文件；返回各个角色报告文本字典；
    > 只读磁盘产物，不触发任何业务计算；属于结果查询兜底。

依赖组件：
1. research_task_manager：全局后台任务管理器；负责创建研究任务对象、维护task内存记录、提交后台协程；
2. OrchestratorAgent：Agent调度器；接收query+task_id，分发insight/media两个Agent后台任务；
3. get_output_dir：工具函数，获取各个角色输出磁盘目录，用于读取报告md文件；
4. RESEARCH_ROLE_KEYS：常量，研究角色列表 ["insight","media"]

完整调用链（任务启动）：
前端POST /api/research
    → ResearchService.research(query)
        → research_task_manager.create_research_task(query) 生成唯一task_id，创建任务内存记录
        → self._orchestrator.dispatch_task(query, research_task.task_id)
            → orchestrator 向research_task_manager.submit_task 提交insight、media两份后台协程任务
                → 后台协程执行execute_research_task
                    → 注入进度回调lambda闭包
                    → Agent Graph各个Node运行，产出ROLE_PROGRESS进度事件
                    → Agent执行完成产出SECTION_READY事件
                        → HostListener消费SECTION_READY，启动Host主持人研判
"""
from pathlib import Path

from engines.common.reports import get_output_dir
from engines.contracts.agent_rules import ROLE_KEY
from engines.orchestration.agent_orchestrator import ResearchAgentOrchestrator as OrchestratorAgent
from engines.common.research_tasks import research_task_manager

RESEARCH_ROLE_KEYS: tuple[ROLE_KEY, ...] = ("insight", "media")

class ResearchService:
    def __init__(self):
        """初始化研究任务编排器
        内部实例化OrchestratorAgent（Agent调度器）；
        注意：这里**不会启动HostListener、不会注册事件订阅**；Host的注册启动全部在AppLifecycleManager.register()生命周期；
        """
        self._orchestrator = OrchestratorAgent()

    def research(self, query: str) -> str:
        """执行研究任务【任务启动主入口】
        :param query: 用户输入的舆情研究问题
        :return: task_id 全局唯一任务标识；前端拿着task_id做三件事：建立SSE、拉取中间结果、触发生成报告。

        业务步骤：
        1. task_manager创建一条研究任务内存记录，分配task_id；
        2. 调用orchestrator.dispatch_task，把insight、media两个角色任务提交后台协程池；
        3. 立刻返回task_id；全部业务执行在后台异步协程；HTTP接口不会阻塞。
        调用完dispatch_task之后：
        - insight/media Agent开始后台跑；产出ROLE_PROGRESS进度事件，SSE推送给前端；
        - Agent每完成一个章节publish SECTION_READY事件；HostListener收到事件，才会开始Host章节研判；
        - Host研判**不会在这里直接启动**，是事件被动驱动。
        - 综合报告**不会自动生成**；Host全部闭环之后，前端需要手动调用报告模块接口。
        """
        research_task = research_task_manager.create_research_task(query)
        self._orchestrator.dispatch_tasks(research_task.task_id,query)
        return research_task.task_id

    def get_research_results(self, task_id: str) -> tuple[str, dict[str, str]]:
        """读取指定研究任务的各角色报告内容【结果查询兜底接口业务实现】
        :param task_id: 传入的任务id
        :return: (resolved_task_id, results字典)
            results key=role(insight/media)，value=对应report.md的完整文本；
            如果某个角色report.md文件还不存在（任务没跑完），该role不会放进返回字典。

        业务逻辑：
        1. task_manager校验task_id任务是否存在；不存在抛LookupError；
        2. 遍历RESEARCH_ROLE_KEYS(insight、media)；拼接角色输出目录下report.md路径；
        3. 如果磁盘文件存在，就读取文本放进results；文件不存在跳过；
        4. 返回（解析后的task_id，结果字典）
        """
        # 1. 获取指定的研究任务，校验任务是否存在
        research_task = research_task_manager.get_research_task(task_id)
        if research_task is None:
            raise LookupError(f"研究任务不存在: {task_id}")
        # 2. 遍历各个研究角色，读取已生成的 Markdown 报告文件内容
        research_results: dict[str, str] = {}
        for role in RESEARCH_ROLE_KEYS:
            report_file = Path(get_output_dir(task_id, role)) / "report.md"
            if not report_file.exists():
                continue
            research_results[role] = report_file.read_text(
                encoding="utf-8", errors="ignore"
            )
        # 3. 返回任务 ID 及包含所有已就绪角色报告的字典
        return research_task.task_id, research_results