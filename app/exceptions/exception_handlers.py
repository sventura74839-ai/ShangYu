# app/exceptions/exception_handlers.py
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from loguru import logger


def register_exception_handlers(app: FastAPI) -> None:
    """
    注册全局异常处理器
    作用：捕获接口抛出的异常，统一转换成标准HTTP JSON响应，格式统一为 {"detail": "错误信息"}
    原理：给FastAPI app对象绑定异常类型 -> 处理函数的映射关系
    当接口执行过程抛出对应异常，框架会自动调用绑定的handler，不再走默认报错页面
    """

    # 捕获 LookupError 异常，映射为404 Not Found
    @app.exception_handler(LookupError)
    async def handle_missing_resource(_request: Request, exc: LookupError) -> JSONResponse:
        """
        资源不存在异常处理
        :param _request: 请求对象，本处理器未使用
        :param exc: 抛出的异常实例
        :return: 404状态码，返回detail错误消息
        """
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    # 捕获 ValueError 异常，映射为400 Bad Request 参数错误
    @app.exception_handler(ValueError)
    async def handle_invalid_input(_request: Request, exc: ValueError) -> JSONResponse:
        """
        入参校验错误处理
        :param _request: 请求对象
        :param exc: 抛出的ValueError实例
        :return: 400状态码
        """
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # 请求校验会包装原始异常；找回 ValueError 后，复用上面的400处理器。
    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """校验器抛出的ValueError统一返回400，其余校验错误沿用默认响应。"""
        for error in exc.errors():
            original_error = error.get("ctx", {}).get("error")
            if isinstance(original_error, ValueError):
                return await handle_invalid_input(request, original_error)
        return await request_validation_exception_handler(request, exc)

    # 捕获 RuntimeError 异常，映射为409 Conflict 状态冲突
    @app.exception_handler(RuntimeError)
    async def handle_state_conflict(_request: Request, exc: RuntimeError) -> JSONResponse:
        """
        业务状态冲突异常处理
        :param _request: 请求对象
        :param exc: RuntimeError异常实例
        :return: 409状态码
        """
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    # 兜底捕获所有未被上面匹配到的Exception异常，映射500服务端内部错误
    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        """
        全局兜底异常处理器，捕获所有其他未处理异常
        1. 使用logger.exception打印完整堆栈日志，便于排查问题
        2. 返回500，返回异常信息给前端
        :param _request: 请求对象
        :param exc: 原始异常对象
        :return: 500服务端错误响应
        """
        logger.exception(f"未处理的服务端异常: {exc}")
        return JSONResponse(status_code=500, content={"detail": str(exc)})
