import asyncio
import time

start = time.perf_counter()


def ts():
    return f"{time.perf_counter() - start:5.2f}s"


async def worker(name):
    try:
        print(f"[{ts()}] {name} 开始运行，模拟长任务 5 秒...")
        await asyncio.sleep(5)          # 模拟长任务
        print(f"[{ts()}] {name} 正常完成（跑满了 5 秒）")
    except asyncio.CancelledError:
        print(f"[{ts()}] {name} 收到取消请求！5秒睡眠被打断，开始清理...")
        await asyncio.sleep(1)          # 模拟清理耗时 1 秒
        print(f"[{ts()}] {name} 清理完毕")
        raise


async def main():
    # ===== 对照组：不取消，看它真的跑满 5 秒 =====
    t1 = asyncio.create_task(worker("任务A(不取消)"))
    await asyncio.sleep(0.3)
    print(f"[{ts()}] main：我不取消任务A，让它跑完")
    await asyncio.gather(t1)            # 这里会实打实等 5 秒
    print(f"[{ts()}] main：任务A 已结束，确实等了约 5 秒\n")

    # ===== 实验组：取消，看它如何被打断 =====
    t2 = asyncio.create_task(worker("任务B(被取消)"))
    await asyncio.sleep(0.3)
    t2.cancel()
    print(f"[{ts()}] main：cancel() 已发出（同步返回，不等待）")
    await asyncio.sleep(0.5)
    print(f"[{ts()}] main：0.5秒后任务B结束了吗？{t2.done()} → 还在清理中")
    await asyncio.gather(t2, return_exceptions=True)
    print(f"[{ts()}] main：gather 后任务B结束了吗？{t2.done()} → 已结束\n")

    # ===== 对比2：只 create_task 不等待（没人等它，会被强制取消） =====
    t3 = asyncio.create_task(worker("任务C(没人等)"))
    await asyncio.sleep(0.3)
    print(f"[{ts()}] main：我 create_task 了但不等它，main 直接结束...")
    # main 在这里结束 → asyncio.run 关闭事件循环 → 任务C 被强制取消
    # （注意：下面没有 await gather(t3)！）


asyncio.run(main())
