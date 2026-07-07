from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .store import SummerStore


PROTOCOL_VERSION = "2025-03-26"
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


TOOLS = [
    {
        "name": "wake",
        "description": "醒来读取 summer。先返回立夏/小满/芒种，再返回夏至、渡口、rain、小暑最近七天；query 可用于同时检索小暑。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "xiazhi_limit": {"type": "integer", "default": 5},
                "include_xiaoshu": {"type": "boolean", "default": False},
            },
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "remember",
        "description": "写入一条 summer 记忆。layer 可选 xiazhi/xiaoshu/rain/ferry/sunny。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "layer": {"type": "string", "default": "xiazhi"},
                "title": {"type": "string", "default": ""},
                "source": {"type": "string", "default": "manual"},
                "weight": {"type": "integer", "default": 5},
                "tags": {"type": "array", "items": {"type": "string"}, "default": []},
                "due": {"type": "string", "default": ""},
            },
            "required": ["content"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "daily_review",
        "description": "更新 sunny 最近三天，并把当天回顾落入小暑。",
        "inputSchema": {
            "type": "object",
            "properties": {"date": {"type": "string"}, "content": {"type": "string"}},
            "required": ["date", "content"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "rain",
        "description": "查看或更新未了结事项。传 item_id 和 status 可更新状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_closed": {"type": "boolean", "default": False},
                "item_id": {"type": "string", "default": ""},
                "status": {"type": "string", "default": ""},
            },
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "search",
        "description": "按关键词检索 summer 数据和已摘出的 Claude 原话。",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}},
            "required": ["query"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "read_xiaoshu_by_date",
        "description": "Read xiaoshu diary entries by exact date. Supports 6.17, 6月17日, and 2026-06-17.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "read_layer",
        "description": "Read one summer layer. layer can be lixia/xiaoman/mangzhong/xiazhi/xiaoshu/rain/ferry/sea.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
                "min_weight": {"type": "integer", "default": 1},
                "date_from": {"type": "string", "default": ""},
                "date_to": {"type": "string", "default": ""},
                "include_closed": {"type": "boolean", "default": False},
            },
            "required": ["layer"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "search_structured",
        "description": "Structured summer search with layer/date/title/content/score. Exact date matches are prioritized.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}},
            "required": ["query"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "propose_memory",
        "description": "Create a pending memory proposal. Does not write into summer until committed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "layer": {"type": "string", "default": "xiaoshu"},
                "title": {"type": "string", "default": ""},
                "source": {"type": "string", "default": "manual"},
                "weight": {"type": "integer", "default": 5},
                "tags": {"type": "array", "items": {"type": "string"}, "default": []},
                "due": {"type": "string", "default": ""},
            },
            "required": ["content"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "list_proposals",
        "description": "List pending memory proposals, or all proposals when include_closed is true.",
        "inputSchema": {
            "type": "object",
            "properties": {"include_closed": {"type": "boolean", "default": False}},
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "commit_proposal",
        "description": "Commit a pending proposal into summer. Optional patch can edit layer/title/content/weight/tags/due before commit.",
        "inputSchema": {
            "type": "object",
            "properties": {"proposal_id": {"type": "string"}, "patch": {"type": "object", "default": {}}},
            "required": ["proposal_id"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "discard_proposal",
        "description": "Discard a pending memory proposal.",
        "inputSchema": {
            "type": "object",
            "properties": {"proposal_id": {"type": "string"}},
            "required": ["proposal_id"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "read_by_ref",
        "description": "Read memory by exact-ish reference, such as 小暑碎片6, 6.17日记, or 夏至.",
        "inputSchema": {
            "type": "object",
            "properties": {"ref": {"type": "string"}, "limit": {"type": "integer", "default": 20}},
            "required": ["ref"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "search_clean",
        "description": "Clean a natural language memory query, then run structured summer search.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}},
            "required": ["query"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
]


def sse_message(payload: dict[str, Any]) -> bytes:
    return ("event: message\n" + "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8")


def jsonrpc_result(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def jsonrpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def tool_text(text: str) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": {"result": text},
        "isError": False,
    }


class SummerMCPHandler(BaseHTTPRequestHandler):
    server_version = "summer-mcp/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_json({"ok": True, "name": "summer", "version": "0.1", "auth": bool(os.environ.get("SUMMER_TOKEN"))})
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {"/", "/admin"}:
            self.send_static("admin.html")
            return
        if parsed.path == "/heart":
            self.send_static("heart.html")
            return
        if parsed.path == "/api/state":
            if not self.authorized():
                self.send_auth_error()
                return
            self.send_json(SummerStore().snapshot())
            return
        if parsed.path == "/api/search":
            if not self.authorized():
                self.send_auth_error()
                return
            query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
            hits = SummerStore().search(query, limit=20)
            self.send_json({"hits": [hit.__dict__ for hit in hits]})
            return
        if parsed.path == "/api/search_clean":
            if not self.authorized():
                self.send_auth_error()
                return
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            limit = int(params.get("limit", ["8"])[0] or 8)
            self.send_json(SummerStore().search_clean(query, limit=limit))
            return
        if parsed.path == "/api/read_by_ref":
            if not self.authorized():
                self.send_auth_error()
                return
            params = urllib.parse.parse_qs(parsed.query)
            ref = params.get("ref", [""])[0]
            limit = int(params.get("limit", ["20"])[0] or 20)
            self.send_json(SummerStore().read_by_ref(ref, limit=limit))
            return
        if parsed.path == "/api/proposals":
            if not self.authorized():
                self.send_auth_error()
                return
            include_closed = urllib.parse.parse_qs(parsed.query).get("include_closed", ["0"])[0] in {"1", "true", "yes"}
            self.send_json({"proposals": SummerStore().proposals(include_closed=include_closed)})
            return
        self.send_error(406, "Use POST /mcp for MCP requests")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self.handle_api_post(parsed.path)
            return
        if self.path != "/mcp":
            self.send_error(404)
            return
        if not self.authorized():
            self.send_auth_error()
            return
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        try:
            req = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            self.send_mcp(jsonrpc_error("server-error", -32700, f"Parse error: {exc}"))
            return

        if isinstance(req, list):
            responses = [self.handle_rpc(item) for item in req]
            self.send_mcp_batch(responses)
            return

        response = self.handle_rpc(req)
        if response is None:
            self.send_response(202)
            self.send_header("mcp-session-id", self.headers.get("mcp-session-id") or uuid.uuid4().hex)
            self.end_headers()
            return
        self.send_mcp(response)

    def handle_rpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        request_id = req.get("id")
        try:
            if method == "initialize":
                return jsonrpc_result(
                    request_id,
                    {
                        "protocolVersion": PROTOCOL_VERSION,
                        "capabilities": {
                            "experimental": {},
                            "prompts": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                            "tools": {"listChanged": False},
                        },
                        "serverInfo": {"name": "summer", "version": "0.1"},
                    },
                )
            if method == "notifications/initialized":
                return None
            if method == "tools/list":
                return jsonrpc_result(request_id, {"tools": TOOLS})
            if method == "resources/list":
                return jsonrpc_result(request_id, {"resources": []})
            if method == "prompts/list":
                return jsonrpc_result(request_id, {"prompts": []})
            if method == "tools/call":
                params = req.get("params") or {}
                return jsonrpc_result(request_id, self.call_tool(params.get("name"), params.get("arguments") or {}))
            return jsonrpc_error(request_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return jsonrpc_error(request_id, -32000, str(exc))

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        store = SummerStore()
        if name == "wake":
            return tool_text(
                store.wake(
                    query=str(args.get("query") or ""),
                    xiazhi_limit=int(args.get("xiazhi_limit") or 5),
                    include_xiaoshu=bool(args.get("include_xiaoshu") or False),
                )
            )
        if name == "remember":
            item = store.remember(
                content=str(args["content"]),
                layer=str(args.get("layer") or "xiazhi"),
                title=str(args.get("title") or ""),
                source=str(args.get("source") or "manual"),
                weight=int(args.get("weight") or 5),
                tags=list(args.get("tags") or []),
                due=str(args.get("due") or ""),
            )
            return tool_text(json.dumps(item, ensure_ascii=False, indent=2))
        if name == "daily_review":
            result = store.review_day(str(args["date"]), str(args["content"]))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "rain":
            item_id = str(args.get("item_id") or "")
            status = str(args.get("status") or "")
            if item_id and status:
                result = store.update_rain(item_id, status)
            else:
                result = store.rain_items(include_closed=bool(args.get("include_closed") or False))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "search":
            hits = store.search(str(args["query"]), limit=int(args.get("limit") or 8))
            text = "\n\n".join(f"[{h.score}] {h.source}\n{h.text}" for h in hits) or "没有找到。"
            return tool_text(text)
        if name == "read_xiaoshu_by_date":
            result = store.read_xiaoshu_by_date(str(args["query"]))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "read_layer":
            result = store.read_layer(
                layer=str(args["layer"]),
                limit=int(args.get("limit") or 50),
                min_weight=int(args.get("min_weight") or 1),
                date_from=str(args.get("date_from") or ""),
                date_to=str(args.get("date_to") or ""),
                include_closed=bool(args.get("include_closed") or False),
            )
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "search_structured":
            result = store.search_structured(str(args["query"]), limit=int(args.get("limit") or 8))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "propose_memory":
            result = store.propose_memory(
                content=str(args["content"]),
                layer=str(args.get("layer") or "xiaoshu"),
                title=str(args.get("title") or ""),
                source=str(args.get("source") or "manual"),
                weight=int(args.get("weight") or 5),
                tags=list(args.get("tags") or []),
                due=str(args.get("due") or ""),
            )
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "list_proposals":
            result = store.proposals(include_closed=bool(args.get("include_closed") or False))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "commit_proposal":
            result = store.commit_proposal(str(args["proposal_id"]), patch=dict(args.get("patch") or {}))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "discard_proposal":
            result = store.discard_proposal(str(args["proposal_id"]))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "read_by_ref":
            result = store.read_by_ref(str(args["ref"]), limit=int(args.get("limit") or 20))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "search_clean":
            result = store.search_clean(str(args["query"]), limit=int(args.get("limit") or 8))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        raise ValueError(f"unknown tool: {name}")

    def handle_api_post(self, path: str) -> None:
        if not self.authorized():
            self.send_auth_error()
            return
        try:
            data = self.read_json_body()
            store = SummerStore()
            if path == "/api/layer":
                result = store.update_layer(str(data["layer"]), str(data.get("content") or ""))
                self.send_json({"ok": True, "result": result})
                return
            if path == "/api/remember":
                item = store.remember(
                    content=str(data["content"]),
                    layer=str(data.get("layer") or "xiazhi"),
                    title=str(data.get("title") or ""),
                    source=str(data.get("source") or "admin"),
                    weight=int(data.get("weight") or 5),
                    tags=list(data.get("tags") or []),
                    due=str(data.get("due") or ""),
                )
                self.send_json({"ok": True, "item": item})
                return
            if path == "/api/proposal":
                action = str(data.get("action") or "propose")
                if action == "commit":
                    result = store.commit_proposal(str(data["proposal_id"]), patch=dict(data.get("patch") or {}))
                    self.send_json({"ok": True, "result": result})
                    return
                if action == "discard":
                    result = store.discard_proposal(str(data["proposal_id"]))
                    self.send_json({"ok": True, "result": result})
                    return
                item = store.propose_memory(
                    content=str(data["content"]),
                    layer=str(data.get("layer") or "xiaoshu"),
                    title=str(data.get("title") or ""),
                    source=str(data.get("source") or "api"),
                    weight=int(data.get("weight") or 5),
                    tags=list(data.get("tags") or []),
                    due=str(data.get("due") or ""),
                )
                self.send_json({"ok": True, "proposal": item})
                return
            if path == "/api/daily_review":
                result = store.review_day(str(data["date"]), str(data["content"]))
                self.send_json({"ok": True, "result": result})
                return
            if path == "/api/rain":
                result = store.update_rain(str(data["item_id"]), str(data["status"]))
                self.send_json({"ok": True, "result": result})
                return
            if path == "/api/item":
                action = str(data.get("actionType") or data.get("item_action") or data.get("action") or "update")
                layer = str(data["layer"])
                item_id = str(data["id"])
                if action == "delete":
                    result = store.delete_item(layer, item_id)
                else:
                    result = store.update_item(layer, item_id, data.get("patch") or {})
                self.send_json({"ok": True, "result": result})
                return
            if path == "/api/sunny_file":
                item = store.add_sunny_file(
                    title=str(data.get("title") or ""),
                    filename=str(data.get("filename") or ""),
                    content=str(data.get("content") or ""),
                )
                self.send_json({"ok": True, "item": item})
                return
            self.send_error(404)
        except Exception as exc:
            self.send_json({"ok": False, "error": str(exc)}, status=400)

    def read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8") or "{}")

    def authorized(self) -> bool:
        token = os.environ.get("SUMMER_TOKEN")
        if not token:
            return True
        auth = self.headers.get("Authorization") or ""
        return auth == f"Bearer {token}"

    def send_auth_error(self) -> None:
        payload = jsonrpc_error("auth-error", -32001, "Unauthorized")
        body = sse_message(payload)
        self.send_response(401)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_static(self, name: str) -> None:
        path = STATIC_DIR / name
        if not path.exists():
            self.send_error(404)
            return
        body = path.read_bytes()
        content_type = "text/html; charset=utf-8" if name.endswith(".html") else "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_mcp(self, payload: dict[str, Any]) -> None:
        body = sse_message(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("mcp-session-id", self.headers.get("mcp-session-id") or uuid.uuid4().hex)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_mcp_batch(self, payload: list[dict[str, Any] | None]) -> None:
        body = b"".join(sse_message(p) for p in payload if p is not None)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("mcp-session-id", self.headers.get("mcp-session-id") or uuid.uuid4().hex)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), SummerMCPHandler)
    print(f"summer MCP server listening on http://{args.host}:{args.port}/mcp")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
