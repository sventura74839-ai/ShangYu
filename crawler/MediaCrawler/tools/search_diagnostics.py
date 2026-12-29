"""Small, content-free API diagnostics and per-keyword search results."""

import json
import re


def _safe_message(value):
    text = str(value)[:240]
    text = re.sub(r"https?://[^\s?]+\?[^\s]+", "[URL query omitted]", text)
    return re.sub(r"(?i)(token|cookie|session|password|authorization)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", text)


def response_summary(response=None, payload=None):
    """Allowlist metadata only; never dump headers, cookies, signed URLs or content lists."""
    summary = {}
    if response is not None:
        text = response.text.strip()
        summary.update(
            http_status=response.status_code,
            content_type=response.headers.get("content-type", ""),
            body_length=len(response.content),
            body_kind="empty" if not text else "blocked" if text == "blocked" else "html" if text.startswith("<") else "text/json",
        )
    if isinstance(payload, dict):
        summary["keys"] = list(payload)[:15]
        for key in ("status_code", "status_msg", "code", "message", "msg", "result", "error_msg"):
            if key in payload and isinstance(payload[key], (str, int, float, bool)):
                summary[key] = _safe_message(payload[key])
        if isinstance(payload.get("errors"), list):
            summary["graphql_errors"] = [
                _safe_message(item.get("message", "")) for item in payload["errors"][:2] if isinstance(item, dict)
            ]
        data = payload.get("data")
        photo = (data if isinstance(data, dict) else payload).get("visionSearchPhoto")
        if isinstance(photo, dict):
            summary["visionSearchPhoto"] = {
                key: _safe_message(photo[key]) for key in ("result", "description", "message", "msg", "error_msg")
                if key in photo and isinstance(photo[key], (str, int, float, bool))
            }
        if isinstance(data, list):
            summary["data_items"] = len(data)
    else:
        summary["json_type"] = type(payload).__name__
    return json.dumps(summary, ensure_ascii=False)


def new_keyword_result():
    return {"success": False, "status": "pending", "notes_count": 0, "comments_count": None, "error": None}


def finish_keyword(result, error=None):
    if error is not None:
        result["status"] = "partial" if result["notes_count"] else "failed"
        result["error"] = f"{type(error).__name__}: {error}"
    elif result["notes_count"]:
        result["status"] = "completed"
        result["success"] = True
    else:
        result["status"] = "empty"
        result["error"] = "搜索正常结束，但没有采集到符合条件的视频"
