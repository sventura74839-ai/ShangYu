"""Verify HTTP error handling without starting research or writing configuration."""

import asyncio
import unittest
from typing import Any

import httpx
from fastapi import FastAPI

from app.exceptions.exception_handlers import register_exception_handlers
from app.schemas.config_schema import ConfigUpdateRequest
from app.schemas.research_schema import ResearchRequest


class MixedValidationRequest(ResearchRequest):
    count: int


def create_error_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    app.state.handled_requests = 0

    @app.post("/research")
    async def research(payload: ResearchRequest):
        app.state.handled_requests += 1
        return {"query": payload.query}

    @app.post("/config")
    async def config(payload: ConfigUpdateRequest):
        app.state.handled_requests += 1
        return payload.root

    @app.post("/mixed")
    async def mixed(payload: MixedValidationRequest):
        app.state.handled_requests += 1
        return payload.model_dump()

    @app.get("/errors/{error_type}")
    async def fail(error_type: str):
        errors = {
            "value": ValueError("不支持的报告文件类型"),
            "lookup": LookupError("报告生成记录不存在"),
            "runtime": RuntimeError("报告尚未完成"),
            "unexpected": TypeError("意外的业务错误"),
        }
        raise errors[error_type]

    return app


def request(app: FastAPI, method: str, path: str, **kwargs: Any) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(send())


class ExceptionHandlerTests(unittest.TestCase):
    def setUp(self):
        self.app = create_error_app()

    def test_research_validator_value_error_returns_400(self):
        for query in ("", "   \t\n"):
            with self.subTest(query=query):
                response = request(self.app, "POST", "/research", json={"query": query})

                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"detail": "研究主题不能为空"})
                self.assertEqual(self.app.state.handled_requests, 0)

    def test_config_validator_value_error_returns_400(self):
        response = request(self.app, "POST", "/config", json={})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "请求体不能为空!"})
        self.assertEqual(self.app.state.handled_requests, 0)

    def test_other_request_validation_errors_keep_422(self):
        cases = (({}, "missing"), ({"query": 123}, "string_type"))
        for payload, error_type in cases:
            with self.subTest(payload=payload):
                response = request(self.app, "POST", "/research", json=payload)

                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"][0]["type"], error_type)
                self.assertEqual(self.app.state.handled_requests, 0)

    def test_malformed_json_keeps_422(self):
        response = request(
            self.app,
            "POST",
            "/research",
            content='{"query":',
            headers={"Content-Type": "application/json"},
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"][0]["type"], "json_invalid")
        self.assertEqual(self.app.state.handled_requests, 0)

    def test_valid_research_request_still_runs_and_strips_query(self):
        response = request(self.app, "POST", "/research", json={"query": "  舆情分析  "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"query": "舆情分析"})
        self.assertEqual(self.app.state.handled_requests, 1)

    def test_value_error_takes_precedence_in_mixed_validation_errors(self):
        response = request(self.app, "POST", "/mixed", json={"query": ""})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "研究主题不能为空"})
        self.assertEqual(self.app.state.handled_requests, 0)

    def test_business_error_responses_are_preserved(self):
        cases = (
            ("value", 400, "不支持的报告文件类型"),
            ("lookup", 404, "报告生成记录不存在"),
            ("runtime", 409, "报告尚未完成"),
            ("unexpected", 500, "意外的业务错误"),
        )
        for error_type, status_code, detail in cases:
            with self.subTest(error_type=error_type):
                response = request(self.app, "GET", f"/errors/{error_type}")

                self.assertEqual(response.status_code, status_code)
                self.assertEqual(response.json(), {"detail": detail})


if __name__ == "__main__":
    unittest.main()
