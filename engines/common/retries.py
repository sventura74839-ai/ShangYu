import asyncio
from functools import wraps

from loguru import logger


class RetryConfig:
    """重试配置类，统一管理重试策略参数"""
    max_retries: int = 3  # 最大重试次数，总共会执行 max_retries+1 次调用(首次+重试)
    init_delay: float = 1.0  # 第一次重试等待初始秒数
    max_delay: float = 60.0  # 重试间隔最大上限，防止无限等待
    backoff_factor: float = 2.0  # 指数退避因子：间隔 = 初始延时 * 因子^重试次数

    def _get_delay(self, attempt: int) -> float:
        """
        根据当前重试次数计算指数退避延迟
        attempt：当前失败的第几次(从0开始)
        公式：init_delay * (backoff_factor ** attempt)，不超过max_delay上限
        """
        return min(self.init_delay * (self.backoff_factor ** attempt), self.max_delay)

    def _is_no_retrable(self, exc: Exception) -> bool:
        """
        判断异常是否**不允许重试**
        返回True：不能重试，直接抛出异常
        返回False：可以重试
        规则：
        - 4xx 客户端错误(400~499)，除了429限流，全部不重试
        - 5xx服务端错误、网络异常、429限流 → 允许重试
        """
        # 优先取异常自带status_code；如果没有，尝试从response对象拿状态码
        status_code = getattr(exc, 'status_code', None)
        if status_code is None:
            resp = getattr(exc, 'response', None)
            status_code = getattr(resp, 'status_code', None)
        # 400~499，且不等于429 → 不可重试
        return isinstance(status_code, int) and 400 <= status_code < 500 and status_code != 429

    def get_retry_delay(self,
                        fun_name: str,
                        attempt: int,
                        exc: Exception) -> float | None:
        """
        核心方法：判断是否需要重试，返回等待秒数；返回None代表不再重试
        :param fun_name: 函数名，用于日志打印
        :param attempt: 当前失败的尝试序号，从0开始
        :param exc: 捕获到的异常
        :return: 等待秒数 / None(不重试)
        """
        # ========== 【BUG1】这里写的是 self._is_no_retrable，没有调用括号()，永远是方法对象，条件恒为True ==========
        # 原代码：if self._is_no_retrable or attempt >= self.max_retries:
        if self._is_no_retrable(exc) or attempt >= self.max_retries:
            return None

        # 计算本次重试等待时间
        delay = self._get_delay(attempt)

        current_try = attempt + 1
        next_try = current_try + 1
        logger.warning(f"函数 {fun_name} 第 {current_try} 次尝试失败: {exc}")
        logger.info(f"将在 {delay:.1f} 秒后进行第 {next_try} 次尝试...")

        return delay


# 全局重试配置单例
retry_config = RetryConfig()


def with_retry(func):
    """
    异步重试装饰器，只支持async协程函数
    使用示例：
        @with_retry
        async def llm_call():
            ...
    """
    # 校验：必须是异步函数
    if not asyncio.iscoroutinefunction(func):
        raise TypeError(
            "重试装饰器只能装饰 async 函数,"
            f"得到的是同步函数 {func.__name__}"
        )

    @wraps(func)
    async def wrapper(*args, **kwargs):
        """包装器，循环执行重试逻辑"""
        # 循环：最大重试次数+1，代表：首次调用 + max_retries次重试
        for attempt in range(retry_config.max_retries + 1):
            try:
                # 执行目标函数
                return await func(*args, **kwargs)
            except Exception as exc:
                # 获取重试延迟，None=不再重试
                delay = retry_config.get_retry_delay(func.__name__, attempt, exc)
                if delay is None:
                    # 不能重试，抛出原始异常，而不是ValueError
                    raise exc
                # 等待延时后进入下一轮循环重试
                await asyncio.sleep(delay)
    # 正确：返回wrapper函数本身，不要加括号
    return wrapper


# ------------------- 简单使用示例 -------------------
if __name__ == "__main__":
    @with_retry
    async def test_llm():
        print("调用llm")
        raise Exception("模拟调用失败")

    asyncio.run(test_llm())