import asyncio
from app.services.research.research_service import ResearchService

# 模拟web接口调用
def demo_web_api():
    svc = ResearchService()
    task_id = svc.research("分析2026年AI行业趋势")
    print(f"已启动研究任务，返回task_id: {task_id}")
    print("==== HTTP接口立刻返回，Agent在后台事件循环继续执行 ====")
    print("前端拿着task_id轮询查询任务状态、读取报告目录产物")
    return task_id


async def main():
    demo_web_api()
    # 模拟服务持续运行，等待后台agent执行；实际web服务由uvicorn等维持事件循环
    await asyncio.sleep(10)
    # 程序关闭时，任务管理器取消全部后台任务
    await research_task_manager.cancel_tasks()


if __name__ == "__main__":
    from engines.common.research_tasks import research_task_manager
    asyncio.run(main())