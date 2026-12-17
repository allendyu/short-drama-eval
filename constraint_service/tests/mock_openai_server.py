"""最小 OpenAI 兼容 mock 服务，用于开发/测试（不需要真实 API Key）。

运行：
    python constraint_service/tests/mock_openai_server.py --port 8765
然后把 OPENAI_BASE_URL 指向 http://127.0.0.1:8765/v1。

通过请求里的 model 名切换场景：
- mock-ok：始终返回合法约束模型
- mock-repair：第一次 evidence 故意不在原文，修复后返回合法模型
- mock-invalid-json：第一次返回非 JSON，修复后返回合法模型
- mock-invalid-schema：第一次返回缺字段 JSON，修复后返回合法模型
- mock-bad：始终返回不合法模型
- mock-format-fallback：带 response_format 时返回 400，用于测试自动降级
"""
from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TEST_PROMPT = "镜头1（0-4秒）：女主站在门口说：“我回来了。” 要求无字幕，黑白风格。"


def valid_model() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "summary": "女主在门口说出指定台词，无字幕，黑白画面。",
        "content_type": "short_drama",
        "crowd_allowed": False,
        "shots": [
            {
                "index": 1,
                "time_range": "0-4秒",
                "start": 0,
                "end": 4,
                "description": "女主站在门口",
                "evidence": "镜头1（0-4秒）：女主站在门口",
            }
        ],
        "constraints": [
            {
                "id": "C01",
                "kind": "must",
                "type": "character",
                "statement": "画面中出现女主",
                "evidence": "女主站在门口",
                "severity": "major",
                "detector": "face",
                "auto_checkable": True,
                "params": {"name": "女主"},
                "verification_hint": "确认女主作为主要角色出现；未出现则违规。",
            },
            {
                "id": "C02",
                "kind": "dialogue",
                "type": "line",
                "statement": "女主说出“我回来了。”",
                "evidence": "女主站在门口说：“我回来了。”",
                "severity": "critical",
                "detector": "asr",
                "auto_checkable": True,
                "params": {"shot": 1, "speaker": "女主", "text": "我回来了。"},
                "verification_hint": "台词缺失、顺序错或被改成其他内容即违规。",
            },
            {
                "id": "C03",
                "kind": "forbid",
                "type": "subtitle",
                "statement": "画面不得出现字幕",
                "evidence": "要求无字幕",
                "severity": "critical",
                "detector": "ocr",
                "auto_checkable": True,
                "params": {},
                "verification_hint": "底部出现可读字幕即违规。",
            },
            {
                "id": "C04",
                "kind": "style",
                "type": "black_and_white",
                "statement": "画面为黑白风格",
                "evidence": "黑白风格",
                "severity": "critical",
                "detector": "style_bw",
                "auto_checkable": True,
                "params": {"value": True},
                "verification_hint": "人物或画面出现明显彩色即违规。",
            },
        ],
        "ambiguities": [],
        "confidence": 0.9,
    }


class MockHandler(BaseHTTPRequestHandler):
    server_version = "MockOpenAI/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        pass

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            self._send_json(404, {"error": {"message": "not found"}})
            return
        n = int(self.headers.get("Content-Length", "0") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            self._send_json(400, {"error": {"message": "invalid json"}})
            return

        model = str(body.get("model") or "mock-ok")
        messages = body.get("messages") or []
        repair = any(
            m.get("role") == "user" and "上一次输出没有通过校验" in str(m.get("content") or "")
            for m in messages
        )
        valid = valid_model()

        if model == "mock-format-fallback" and "response_format" in body:
            self._send_json(400, {"error": {"message": "response_format is not supported", "type": "invalid_request_error"}})
            return

        if model == "mock-bad":
            content = json.dumps({"foo": "bar"}, ensure_ascii=False)
        elif model == "mock-invalid-json":
            content = json.dumps(valid, ensure_ascii=False) if repair else "抱歉，我无法输出 JSON。"
        elif model == "mock-invalid-schema":
            content = json.dumps(valid, ensure_ascii=False) if repair else json.dumps({"foo": "bar"}, ensure_ascii=False)
        elif model == "mock-repair":
            bad = valid_model()
            bad["constraints"][0]["evidence"] = "提示词里根本不存在的句子"
            content = json.dumps(valid, ensure_ascii=False) if repair else json.dumps(bad, ensure_ascii=False)
        else:
            content = json.dumps(valid, ensure_ascii=False)

        response = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        }
        self._send_json(200, response)


def make_server(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), MockHandler)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    srv = make_server(args.host, args.port)
    print(f"mock OpenAI server: http://{args.host}:{srv.server_address[1]}/v1", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
