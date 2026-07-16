# Summer source bundle

This file combines every Python source file under `src/` for single-page review. Runtime memory data and secrets are intentionally excluded.

## src/__init__.py

```python
"""summer memory system."""
```

## src/cli.py

```python
from __future__ import annotations

import argparse
import json

from .store import SummerStore


def main() -> None:
    parser = argparse.ArgumentParser(prog="summer")
    sub = parser.add_subparsers(dest="cmd", required=True)

    wake = sub.add_parser("wake")
    wake.add_argument("query", nargs="?", default="")

    search = sub.add_parser("search")
    search.add_argument("query")

    remember = sub.add_parser("remember")
    remember.add_argument("content")
    remember.add_argument("--layer", default="xiazhi", choices=["xiazhi", "xiaoshu", "rain", "sunny"])
    remember.add_argument("--title", default="")
    remember.add_argument("--source", default="manual")
    remember.add_argument("--weight", type=int, default=5)
    remember.add_argument("--due", default="")

    rain = sub.add_parser("rain")
    rain.add_argument("--include-closed", action="store_true")

    args = parser.parse_args()
    store = SummerStore()

    if args.cmd == "wake":
        print(store.wake(query=args.query))
    elif args.cmd == "search":
        for hit in store.search(args.query):
            print(f"[{hit.score}] {hit.source}\n{hit.text}\n")
    elif args.cmd == "remember":
        item = store.remember(
            args.content,
            layer=args.layer,
            title=args.title,
            source=args.source,
            weight=args.weight,
            due=args.due,
        )
        print(json.dumps(item, ensure_ascii=False, indent=2))
    elif args.cmd == "rain":
        print(json.dumps(store.rain_items(include_closed=args.include_closed), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
```

## src/mcp_server.py

```python
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .store import DATA_DIR, SummerStore, read_json, write_json


PROTOCOL_VERSION = "2025-03-26"
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
OAUTH_SCOPE = "summer"
OAUTH_CODE_TTL_SECONDS = 600
OAUTH_TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30


def oauth_client_id() -> str:
    return os.environ.get("SUMMER_OAUTH_CLIENT_ID") or "summer-claude"


def oauth_client_secret() -> str:
    return os.environ.get("SUMMER_OAUTH_CLIENT_SECRET") or os.environ.get("SUMMER_TOKEN") or ""


def oauth_now() -> int:
    return int(time.time())


def oauth_codes_path() -> Path:
    return DATA_DIR / "oauth_codes.json"


def oauth_tokens_path() -> Path:
    return DATA_DIR / "oauth_tokens.json"


def verify_pkce(code_verifier: str, code_challenge: str, method: str) -> bool:
    if not code_challenge:
        return True
    if method == "plain":
        return secrets.compare_digest(code_verifier, code_challenge)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(computed, code_challenge)


TOOLS = [
    {
        "name": "wake",
        "description": "Wake up by reading summer before answering when a chat starts, a window changes, or relationship continuity matters. Returns 立夏/小满/芒种, then 夏至、渡口、rain sorted by due, and the latest meaningful xiaoshu entries. 小暑不是日更任务；有东西压在心上才写。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "xiazhi_limit": {"type": "integer", "default": 5},
                "xiaoshu_limit": {"type": "integer", "default": 7},
                "include_xiaoshu": {"type": "boolean", "default": False},
            },
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "remember",
        "description": "写入一条 summer 记忆。layer 可选 xiazhi/xiaoshu/rain/ferry。芒种和 sea 只读，不能写入或修改。",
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
        "name": "update_item",
        "description": "更新已有的 rain/xiazhi/xiaoshu 条目。可修改 title、content、weight；rain 还可修改 status。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer": {"type": "string", "enum": ["rain", "xiazhi", "xiaoshu"]},
                "item_id": {"type": "string"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "weight": {"type": "integer", "minimum": 1, "maximum": 10},
                "status": {"type": "string"},
            },
            "required": ["layer", "item_id"],
        },
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "list_below_waterline",
        "description": "列出 rain/xiazhi/xiaoshu 中所有 weight < 6 的条目，供 review 后提权。缺失 weight 按 5 计算。",
        "inputSchema": {"type": "object", "properties": {}},
        "outputSchema": {"type": "object", "properties": {"result": {"type": "string"}}, "required": ["result"]},
    },
    {
        "name": "daily_review",
        "description": "把当天回顾落入小暑。sea 只读，不更新 sea。",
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
        "description": "Create a pending memory proposal for xiazhi/xiaoshu/rain/ferry. Does not write into summer until committed. Mangzhong and sea are read-only. Only propose xiaoshu when something is worth keeping; do not turn diaries into a daily task.",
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
    {
        "name": "expiring",
        "description": "Return the oldest xiaoshu entries still inside the current wake window, so they can be reviewed and optionally distilled into xiazhi.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {"type": "integer", "default": 7},
                "limit": {"type": "integer", "default": 3},
            },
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
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        }:
            self.send_json(self.protected_resource_metadata())
            return
        if parsed.path in {"/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"}:
            self.send_json(self.authorization_server_metadata())
            return
        if parsed.path == "/authorize":
            self.handle_authorize(parsed)
            return
        if self.path == "/health":
            self.send_json({"ok": True, "name": "summer", "version": "0.1", "auth": bool(os.environ.get("SUMMER_TOKEN"))})
            return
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
        if parsed.path == "/token":
            self.handle_token()
            return
        if parsed.path == "/register":
            self.handle_register()
            return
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
        print(f"summer tool call: {name}", flush=True)
        store = SummerStore()
        if name == "wake":
            return tool_text(
                store.wake(
                    query=str(args.get("query") or ""),
                    xiazhi_limit=int(args.get("xiazhi_limit") or 5),
                    xiaoshu_limit=int(args.get("xiaoshu_limit") or 7),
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
        if name == "update_item":
            layer = str(args["layer"])
            if layer not in {"rain", "xiazhi", "xiaoshu"}:
                raise ValueError("update_item only supports rain/xiazhi/xiaoshu")
            fields = ("title", "content", "weight", "status")
            patch = {key: args[key] for key in fields if key in args}
            if not patch:
                raise ValueError("provide at least one of title/content/weight/status")
            if "status" in patch and layer != "rain":
                raise ValueError("status can only be updated on rain items")
            result = store.update_item(layer, str(args["item_id"]), patch)
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        if name == "list_below_waterline":
            result = store.list_below_waterline()
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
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
        if name == "expiring":
            result = store.expiring(window=int(args.get("window") or 7), limit=int(args.get("limit") or 3))
            return tool_text(json.dumps(result, ensure_ascii=False, indent=2))
        raise ValueError(f"unknown tool: {name}")

    def public_base_url(self) -> str:
        proto = self.headers.get("X-Forwarded-Proto") or "https"
        host = self.headers.get("Host") or "summer.sioois.cc"
        return f"{proto}://{host}".rstrip("/")

    def protected_resource_metadata(self) -> dict[str, Any]:
        base = self.public_base_url()
        return {
            "resource": f"{base}/mcp",
            "authorization_servers": [base],
            "bearer_methods_supported": ["header"],
            "scopes_supported": [OAUTH_SCOPE],
        }

    def authorization_server_metadata(self) -> dict[str, Any]:
        base = self.public_base_url()
        return {
            "issuer": base,
            "authorization_endpoint": f"{base}/authorize",
            "token_endpoint": f"{base}/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256", "plain"],
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
            "scopes_supported": [OAUTH_SCOPE],
        }

    def handle_authorize(self, parsed: urllib.parse.ParseResult) -> None:
        params = urllib.parse.parse_qs(parsed.query)
        client_id = params.get("client_id", [""])[0]
        redirect_uri = params.get("redirect_uri", [""])[0]
        response_type = params.get("response_type", [""])[0]
        state = params.get("state", [""])[0]
        code_challenge = params.get("code_challenge", [""])[0]
        code_challenge_method = params.get("code_challenge_method", ["S256"])[0] or "S256"
        scope = params.get("scope", [OAUTH_SCOPE])[0] or OAUTH_SCOPE

        if response_type != "code" or client_id != oauth_client_id() or not redirect_uri:
            self.send_oauth_error_redirect(redirect_uri, state, "invalid_request")
            return

        code = secrets.token_urlsafe(32)
        codes = read_json(oauth_codes_path(), {})
        codes[code] = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "scope": scope,
            "expires_at": oauth_now() + OAUTH_CODE_TTL_SECONDS,
        }
        write_json(oauth_codes_path(), codes)
        query = {"code": code}
        if state:
            query["state"] = state
        location = redirect_uri + ("&" if "?" in redirect_uri else "?") + urllib.parse.urlencode(query)
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def handle_token(self) -> None:
        try:
            data = self.read_form_body()
            client_id, client_secret = self.oauth_client_credentials(data)
            if client_id != oauth_client_id() or not oauth_client_secret() or not secrets.compare_digest(client_secret, oauth_client_secret()):
                self.send_json({"error": "invalid_client"}, status=401)
                return
            grant_type = str(data.get("grant_type") or "")
            if grant_type == "authorization_code":
                self.exchange_authorization_code(data, client_id)
                return
            if grant_type == "refresh_token":
                self.exchange_refresh_token(data, client_id)
                return
            self.send_json({"error": "unsupported_grant_type"}, status=400)
        except Exception as exc:
            self.send_json({"error": "invalid_request", "error_description": str(exc)}, status=400)

    def exchange_authorization_code(self, data: dict[str, Any], client_id: str) -> None:
        code = str(data.get("code") or "")
        redirect_uri = str(data.get("redirect_uri") or "")
        code_verifier = str(data.get("code_verifier") or "")
        codes = read_json(oauth_codes_path(), {})
        saved = codes.pop(code, None)
        write_json(oauth_codes_path(), codes)
        if not saved or saved.get("client_id") != client_id or saved.get("redirect_uri") != redirect_uri:
            self.send_json({"error": "invalid_grant"}, status=400)
            return
        if int(saved.get("expires_at") or 0) < oauth_now():
            self.send_json({"error": "invalid_grant", "error_description": "authorization code expired"}, status=400)
            return
        if not verify_pkce(code_verifier, str(saved.get("code_challenge") or ""), str(saved.get("code_challenge_method") or "S256")):
            self.send_json({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status=400)
            return
        token_payload = self.issue_oauth_token(client_id, str(saved.get("scope") or OAUTH_SCOPE))
        self.send_json(token_payload)

    def exchange_refresh_token(self, data: dict[str, Any], client_id: str) -> None:
        refresh_token = str(data.get("refresh_token") or "")
        tokens = read_json(oauth_tokens_path(), {})
        saved = tokens.get(refresh_token)
        if not saved or saved.get("client_id") != client_id:
            self.send_json({"error": "invalid_grant"}, status=400)
            return
        self.send_json(self.issue_oauth_token(client_id, str(saved.get("scope") or OAUTH_SCOPE)))

    def issue_oauth_token(self, client_id: str, scope: str) -> dict[str, Any]:
        access_token = secrets.token_urlsafe(40)
        refresh_token = secrets.token_urlsafe(40)
        tokens = read_json(oauth_tokens_path(), {})
        now = oauth_now()
        tokens[access_token] = {
            "type": "access",
            "client_id": client_id,
            "scope": scope,
            "expires_at": now + OAUTH_TOKEN_TTL_SECONDS,
        }
        tokens[refresh_token] = {
            "type": "refresh",
            "client_id": client_id,
            "scope": scope,
            "expires_at": now + OAUTH_TOKEN_TTL_SECONDS * 6,
        }
        write_json(oauth_tokens_path(), tokens)
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": OAUTH_TOKEN_TTL_SECONDS,
            "refresh_token": refresh_token,
            "scope": scope,
        }

    def handle_register(self) -> None:
        self.send_json({"error": "registration_disabled"}, status=400)

    def read_form_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length).decode("utf-8")
        content_type = self.headers.get("Content-Type") or ""
        if "application/json" in content_type:
            return json.loads(raw or "{}")
        parsed = urllib.parse.parse_qs(raw, keep_blank_values=True)
        return {key: values[-1] if values else "" for key, values in parsed.items()}

    def oauth_client_credentials(self, data: dict[str, Any]) -> tuple[str, str]:
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth.removeprefix("Basic ").strip()).decode("utf-8")
                client_id, client_secret = decoded.split(":", 1)
                return urllib.parse.unquote(client_id), urllib.parse.unquote(client_secret)
            except Exception:
                return "", ""
        return str(data.get("client_id") or ""), str(data.get("client_secret") or "")

    def oauth_token_valid(self, token: str) -> bool:
        tokens = read_json(oauth_tokens_path(), {})
        saved = tokens.get(token)
        return bool(saved and saved.get("type") == "access" and int(saved.get("expires_at") or 0) > oauth_now())

    def send_oauth_error_redirect(self, redirect_uri: str, state: str, error: str) -> None:
        if not redirect_uri:
            self.send_json({"error": error}, status=400)
            return
        query = {"error": error}
        if state:
            query["state"] = state
        location = redirect_uri + ("&" if "?" in redirect_uri else "?") + urllib.parse.urlencode(query)
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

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
            if path == "/api/sea_file":
                item = store.add_sea_file(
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
        if auth == f"Bearer {token}":
            return True
        if auth.startswith("Bearer "):
            return self.oauth_token_valid(auth.removeprefix("Bearer ").strip())
        return False

    def send_auth_error(self) -> None:
        payload = jsonrpc_error("auth-error", -32001, "Unauthorized")
        body = sse_message(payload)
        self.send_response(401)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        metadata_url = f"{self.public_base_url()}/.well-known/oauth-protected-resource/mcp"
        self.send_header("WWW-Authenticate", f'Bearer resource_metadata="{metadata_url}", scope="{OAUTH_SCOPE}"')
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
```

## src/store.py

```python
from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
DATA_DIR = ROOT / "data"


LAYER_FILENAMES = {
    "lixia": "lixia.md",
    "xiaoman": "xiaoman.md",
    "mangzhong": "mangzhong.md",
}

WEIGHTED_LAYERS = ("xiazhi", "xiaoshu", "rain")
WATERLINE_WEIGHT = 6


@dataclass
class SearchHit:
    source: str
    score: int
    text: str


def cst_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def read_text(path: Path, default: str = "") -> str:
    if not path.exists():
        return default
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def normalize_query(query: str) -> list[str]:
    query = query.strip().lower()
    parts = re.findall(r"[\w\u4e00-\u9fff]{2,}", query)
    if not parts and query:
        parts = [query]
    grams = []
    chinese = re.sub(r"[^\u4e00-\u9fff]", "", query)
    for i in range(max(0, len(chinese) - 1)):
        grams.append(chinese[i : i + 2])
    return list(dict.fromkeys(parts + grams))


def score_text(text: str, terms: list[str]) -> int:
    lower = text.lower()
    return sum(lower.count(term.lower()) for term in terms)


def compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def parse_date_mentions(query: str) -> list[str]:
    year = cst_today()[:4]
    dates: list[str] = []

    def push(raw_year: str | None, month: str, day: str) -> None:
        yyyy = raw_year or year
        dates.append(f"{yyyy}-{month.zfill(2)}-{day.zfill(2)}")

    for match in re.finditer(r"(20\d{2})-(\d{1,2})-(\d{1,2})", query):
        push(match.group(1), match.group(2), match.group(3))
    for match in re.finditer(r"(?:^|[^\d])(\d{1,2})[.-](\d{1,2})(?:[^\d]|$)", query):
        push(None, match.group(1), match.group(2))
    for match in re.finditer(r"(\d{1,2})月(\d{1,2})日?", query):
        push(None, match.group(1), match.group(2))

    return list(dict.fromkeys(dates))


def parse_due_date(value: str) -> date | None:
    value = str(value or "").strip()
    if not value:
        return None
    match = re.search(r"(20\d{2})[-./](\d{1,2})(?:[-./](\d{1,2}))?", value)
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3) or 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


class SummerStore:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir

    @staticmethod
    def _slug(title: str, content: str, fallback: str = "memory") -> str:
        raw = title or content[:20]
        return re.sub(r"[^a-zA-Z0-9]+", "-", raw).strip("-").lower()[:40] or fallback

    def _new_item_id(self, layer: str, day: str, title: str, content: str) -> str:
        return f"{layer}-{day}-{self._slug(title, content)}-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _item_weight(item: dict[str, Any]) -> int:
        try:
            return max(1, min(10, int(item.get("weight") or 5)))
        except (TypeError, ValueError):
            return 5

    @staticmethod
    def _delete_first_by_id(items: list[dict[str, Any]], item_id: str) -> tuple[list[dict[str, Any]], bool]:
        kept: list[dict[str, Any]] = []
        deleted = False
        for item in items:
            if not deleted and item.get("id") == item_id:
                deleted = True
                continue
            kept.append(item)
        return kept, deleted

    def layer_text(self, layer: str) -> str:
        path = self.data_dir / LAYER_FILENAMES[layer]
        return read_text(path)

    def update_layer(self, layer: str, content: str) -> dict[str, Any]:
        if layer not in LAYER_FILENAMES:
            raise ValueError(f"unknown editable layer: {layer}")
        if layer in {"lixia", "xiaoman", "mangzhong"} and not content.strip():
            raise ValueError(f"{layer} cannot be empty")
        path = self.data_dir / LAYER_FILENAMES[layer]
        write_text(path, content.rstrip() + "\n")
        return {"layer": layer, "path": path.name, "bytes": len(content.encode("utf-8"))}

    def snapshot(self) -> dict[str, Any]:
        return {
            "layers": {name: self.layer_text(name) for name in LAYER_FILENAMES},
            "xiazhi": read_json(self.data_dir / "xiazhi.json", []),
            "sunny": self.sunny(),
            "sunny_files": self.sunny_files(),
            "ferry": self.ferry_items(include_expired=True, limit=50),
            "rain": read_json(self.data_dir / "rain.json", []),
            "xiaoshu_recent": self.xiaoshu_recent_days(days=7),
            "xiaoshu_tail": self.xiaoshu_items(limit=200),
            "proposals": self.proposals(include_closed=False),
        }

    def xiazhi_items(self, limit: int = 5, min_weight: int = 6) -> list[dict[str, Any]]:
        items = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) >= min_weight
        ]
        now = datetime.now(timezone.utc)

        def item_score(item: dict[str, Any]) -> float:
            state_factor = 0.35 if item.get("state") == "sleeping" else 1.0
            weight = float(item.get("weight") or 5)
            activations = float(item.get("activation_count") or 0)
            last = item.get("last_active") or item.get("date") or cst_today()
            try:
                last_date = datetime.fromisoformat(last).replace(tzinfo=timezone.utc)
            except ValueError:
                try:
                    last_date = datetime.fromisoformat(last + "T00:00:00+00:00")
                except ValueError:
                    last_date = now
            days = max(0.0, (now - last_date).total_seconds() / 86400)
            return state_factor * weight * math.pow(activations + 1, 0.25) * math.exp(-0.03 * days)

        return sorted(items, key=item_score, reverse=True)[:limit]

    def sunny(self) -> dict[str, Any]:
        return read_json(self.data_dir / "sunny.json", {"days": []})

    def sunny_files(self) -> list[dict[str, Any]]:
        return read_json(self.data_dir / "sunny_files.json", [])

    def rain_items(self, include_closed: bool = False) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "rain.json", [])
        if include_closed:
            filtered = items
        else:
            filtered = [item for item in items if item.get("status") != "closed"]

        def sort_key(item: dict[str, Any]) -> tuple[int, date, str]:
            due_date = parse_due_date(str(item.get("due") or ""))
            return (0 if due_date else 1, due_date or date.max, str(item.get("title") or ""))

        return sorted(filtered, key=sort_key)

    def list_below_waterline(self) -> dict[str, Any]:
        sources = {
            "xiazhi": read_json(self.data_dir / "xiazhi.json", []),
            "xiaoshu": load_jsonl(self.data_dir / "xiaoshu.jsonl"),
            "rain": read_json(self.data_dir / "rain.json", []),
        }
        items: list[dict[str, Any]] = []
        by_layer: dict[str, int] = {}
        for layer in WEIGHTED_LAYERS:
            below = []
            for item in sources[layer]:
                weight = self._item_weight(item)
                if weight < WATERLINE_WEIGHT:
                    below.append({**item, "layer": layer, "weight": weight})
            by_layer[layer] = len(below)
            items.extend(below)
        return {
            "waterline": WATERLINE_WEIGHT,
            "count": len(items),
            "by_layer": by_layer,
            "items": items,
            "note": "weight < 6 的条目不会被视为稳定核心；review 后可用 update_item 提权。",
        }

    def layer_stats(self) -> dict[str, Any]:
        xiazhi = read_json(self.data_dir / "xiazhi.json", [])
        xiaoshu = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        rain = read_json(self.data_dir / "rain.json", [])
        ferry = read_json(self.data_dir / "ferry.json", [])
        sea = self.sunny_files()
        weighted = {"xiazhi": xiazhi, "xiaoshu": xiaoshu, "rain": rain}
        below = {
            layer: sum(1 for item in items if self._item_weight(item) < WATERLINE_WEIGHT)
            for layer, items in weighted.items()
        }
        return {
            "lixia": {"count": int(bool(self.layer_text("lixia").strip()))},
            "xiaoman": {"count": int(bool(self.layer_text("xiaoman").strip()))},
            "mangzhong": {"count": int(bool(self.layer_text("mangzhong").strip()))},
            "xiazhi": {"count": len(xiazhi), "below_waterline": below["xiazhi"]},
            "xiaoshu": {"count": len(xiaoshu), "below_waterline": below["xiaoshu"]},
            "rain": {"count": len(rain), "below_waterline": below["rain"]},
            "ferry": {"count": len(ferry)},
            "sea": {"count": len(sea)},
        }

    def waterline_summary(self) -> str:
        stats = self.layer_stats()
        low_core = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) < WATERLINE_WEIGHT
        ]
        core_names = "、".join(
            str(item.get("title") or item.get("id") or "未命名").replace("\n", " ")[:30]
            for item in low_core
        ) or "无"
        return (
            "水位统计｜"
            f"立夏 {stats['lixia']['count']}｜小满 {stats['xiaoman']['count']}｜芒种 {stats['mangzhong']['count']}｜"
            f"夏至 {stats['xiazhi']['count']}（<6: {stats['xiazhi']['below_waterline']}）｜"
            f"小暑 {stats['xiaoshu']['count']}（<6: {stats['xiaoshu']['below_waterline']}）｜"
            f"rain {stats['rain']['count']}（<6: {stats['rain']['below_waterline']}）｜"
            f"ferry {stats['ferry']['count']}｜sea {stats['sea']['count']}｜"
            f"换窗死线下的核心记忆：{core_names}"
        )

    def rain_line(self, item: dict[str, Any]) -> str:
        due_raw = str(item.get("due") or "")
        due_date = parse_due_date(due_raw)
        due = f"｜due {due_raw}" if due_raw else ""
        marker = ""
        if due_date:
            days_left = (due_date - date.fromisoformat(cst_today())).days
            if 0 <= days_left <= 30:
                marker = f"｜临近 {days_left} 天"
            elif days_left < 0:
                marker = "｜已过期"
        return f"- [{item.get('id', '')}] {item.get('title', '')}{due}{marker}：{item.get('content', '')}"

    def ferry_items(self, include_expired: bool = False, limit: int = 3) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "ferry.json", [])
        now = datetime.now(timezone(timedelta(hours=8)))
        selected: list[tuple[bool, dict[str, Any]]] = []
        for item in items:
            expires_at = str(item.get("expires_at") or "")
            expired = False
            if expires_at:
                try:
                    expires_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                    if expires_dt.tzinfo is None:
                        expires_dt = expires_dt.replace(tzinfo=timezone(timedelta(hours=8)))
                    expired = expires_dt < now
                except ValueError:
                    expired = False
            if include_expired or not expired:
                selected.append((expired, item))
        selected.sort(
            key=lambda entry: str(entry[1].get("created_at") or entry[1].get("date") or ""),
            reverse=True,
        )
        # Active handoffs stay at the top. Expired handoffs remain available as
        # history, but sink below the active 24-hour window.
        selected.sort(key=lambda entry: entry[0])
        items = [item for _, item in selected]
        return items[: max(1, min(50, int(limit or 3)))]

    def add_ferry(self, content: str, title: str = "", source: str = "manual", ttl_hours: int = 24) -> dict[str, Any]:
        content = content.strip()
        if not content:
            raise ValueError("ferry content cannot be empty")
        now_dt = datetime.now(timezone(timedelta(hours=8)))
        ttl = max(1, min(168, int(ttl_hours or 24)))
        item = {
            "id": self._new_item_id("ferry", now_dt.date().isoformat(), title, content),
            "date": now_dt.date().isoformat(),
            "created_at": now_dt.isoformat(),
            "expires_at": (now_dt + timedelta(hours=ttl)).isoformat(),
            "title": title.strip() or content[:30],
            "content": content,
            "source": source,
            "ttl_hours": ttl,
        }
        # Ferry expiry controls wake visibility only. It must never prune the
        # stored handoff history when a new item is written.
        items = read_json(self.data_dir / "ferry.json", [])
        items.append(item)
        items.sort(key=lambda row: str(row.get("created_at") or row.get("date") or ""))
        write_json(self.data_dir / "ferry.json", items)
        return item

    def xiaoshu_items(self, limit: int = 5) -> list[dict[str, Any]]:
        return load_jsonl(self.data_dir / "xiaoshu.jsonl")[-limit:]

    def xiaoshu_recent_entries(self, limit: int = 7) -> list[dict[str, Any]]:
        rows = [row for row in load_jsonl(self.data_dir / "xiaoshu.jsonl") if str(row.get("content") or row.get("title") or "").strip()]
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for row in reversed(rows):
            title = str(row.get("title") or "").strip()
            content = self._clean_xiaoshu_content(str(row.get("content") or ""))
            key = re.sub(r"\s+", "", f"{row.get('date', '')}|{title}|{content}")
            if key in seen:
                continue
            seen.add(key)
            result.append({**row, "title": title, "content": content})
            if len(result) >= max(1, min(50, int(limit or 7))):
                break
        return result

    def xiaoshu_expiring_entries(self, window: int = 7, limit: int = 3) -> list[dict[str, Any]]:
        window_items = self.xiaoshu_recent_entries(limit=max(1, int(window or 7)))
        count = max(1, min(20, int(limit or 3)))
        expiring = list(reversed(window_items))[:count]
        return expiring

    def proposals(self, include_closed: bool = False) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "proposals.json", [])
        if include_closed:
            return items
        return [item for item in items if item.get("status") == "pending"]

    def propose_memory(
        self,
        content: str,
        layer: str = "xiaoshu",
        title: str = "",
        source: str = "manual",
        weight: int = 5,
        tags: list[str] | None = None,
        due: str = "",
    ) -> dict[str, Any]:
        if layer not in {"xiazhi", "xiaoshu", "rain"}:
            raise ValueError(f"unknown proposal layer: {layer}")
        content = content.strip()
        if not content:
            raise ValueError("proposal content cannot be empty")
        now = cst_today()
        item = {
            "id": self._new_item_id("proposal", now, title, content),
            "date": now,
            "status": "pending",
            "layer": layer,
            "title": title.strip() or content[:30],
            "content": content,
            "source": source,
            "weight": max(1, min(10, int(weight or 5))),
            "due": due.strip(),
            "tags": list(tags or []),
        }
        items = read_json(self.data_dir / "proposals.json", [])
        items.append(item)
        write_json(self.data_dir / "proposals.json", items)
        return item

    def commit_proposal(self, proposal_id: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
        path = self.data_dir / "proposals.json"
        proposals = read_json(path, [])
        patch = patch or {}
        for proposal in proposals:
            if proposal.get("id") != proposal_id:
                continue
            if proposal.get("status") != "pending":
                raise ValueError(f"proposal is not pending: {proposal_id}")
            merged = {**proposal, **{k: v for k, v in patch.items() if k in {"layer", "title", "content", "weight", "tags", "due"}}}
            item = self.remember(
                content=str(merged.get("content") or ""),
                layer=str(merged.get("layer") or "xiaoshu"),
                title=str(merged.get("title") or ""),
                source=f"proposal:{proposal_id}",
                weight=int(merged.get("weight") or 5),
                tags=list(merged.get("tags") or []),
                due=str(merged.get("due") or ""),
            )
            proposal.update(merged)
            proposal["status"] = "committed"
            proposal["committed_date"] = cst_today()
            proposal["committed_item_id"] = item.get("id")
            write_json(path, proposals)
            return {"proposal": proposal, "item": item}
        raise KeyError(proposal_id)

    def discard_proposal(self, proposal_id: str) -> dict[str, Any]:
        path = self.data_dir / "proposals.json"
        proposals = read_json(path, [])
        for proposal in proposals:
            if proposal.get("id") == proposal_id:
                proposal["status"] = "discarded"
                proposal["discarded_date"] = cst_today()
                write_json(path, proposals)
                return proposal
        raise KeyError(proposal_id)

    def read_xiaoshu_by_date(self, query: str) -> dict[str, Any]:
        dates = parse_date_mentions(query)
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        hits = [row for row in rows if str(row.get("date") or "") in dates]
        return {"dates": dates, "items": hits, "count": len(hits)}

    def read_layer(
        self,
        layer: str,
        limit: int = 50,
        min_weight: int = 1,
        date_from: str = "",
        date_to: str = "",
        include_closed: bool = False,
    ) -> dict[str, Any]:
        limit = max(1, min(200, int(limit or 50)))

        def in_range(item: dict[str, Any]) -> bool:
            item_date = str(item.get("date") or "")
            if date_from and item_date and item_date < date_from:
                return False
            if date_to and item_date and item_date > date_to:
                return False
            return True

        if layer in LAYER_FILENAMES:
            return {"layer": layer, "type": "document", "content": self.layer_text(layer), "count": 1}
        if layer == "xiazhi":
            items = [
                item for item in read_json(self.data_dir / "xiazhi.json", [])
                if int(item.get("weight") or 5) >= int(min_weight or 1) and in_range(item)
            ]
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "xiaoshu":
            items = [item for item in load_jsonl(self.data_dir / "xiaoshu.jsonl") if in_range(item)]
            items = sorted(items, key=lambda item: str(item.get("date") or ""), reverse=True)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "rain":
            items = self.rain_items(include_closed=include_closed)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "ferry":
            items = self.ferry_items(include_expired=include_closed, limit=limit)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer in {"sea", "sunny", "sunny_file"}:
            items = self.sunny_files()
            return {"layer": "sea", "type": "items", "items": items[:limit], "count": len(items)}
        raise ValueError(f"unknown layer: {layer}")

    def xiaoshu_recent_days(self, days: int = 7) -> list[dict[str, Any]]:
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        dated: list[tuple[date, dict[str, Any]]] = []
        for row in rows:
            raw_date = str(row.get("date") or "")
            try:
                parsed = date.fromisoformat(raw_date)
            except ValueError:
                continue
            dated.append((parsed, row))
        if not dated:
            return []
        today = date.fromisoformat(cst_today())
        cutoff = today - timedelta(days=max(1, days) - 1)
        grouped: dict[date, list[dict[str, Any]]] = {}
        for parsed, row in dated:
            if cutoff <= parsed <= today:
                grouped.setdefault(parsed, []).append(row)

        result = []
        for day in sorted(grouped.keys(), reverse=True):
            lines = []
            seen = set()
            for row in grouped[day]:
                title = str(row.get("title") or "").strip()
                content = self._clean_xiaoshu_content(str(row.get("content") or ""))
                if title and content and content.startswith(title):
                    line = f"- {content}"
                elif title and content:
                    line = f"- {title}：{content}"
                else:
                    line = f"- {title or content}"
                key = re.sub(r"\s+", "", line)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(line)
            result.append({"date": day.isoformat(), "title": "小暑日常", "content": "\n".join(lines)})
        return result

    def wake(self, query: str = "", xiazhi_limit: int = 5, include_xiaoshu: bool = False, xiaoshu_limit: int = 7) -> str:
        parts = [
            "# summer wake",
            "",
            "读取顺序：先身份，再底色，再来时路，再近期和未了结，再读小暑最近几篇有内容的条目。",
            self.waterline_summary(),
            "",
            "## 立夏：我们是谁",
            self.layer_text("lixia").strip(),
            "",
            "## 小满：我们是怎样的人",
            self.layer_text("xiaoman").strip(),
            "",
            "## 芒种：来时路",
            self.layer_text("mangzhong").strip(),
            "",
            "## 夏至：稳定后的深刻",
        ]
        for item in self.xiazhi_items(xiazhi_limit):
            parts.append(f"- {item.get('date', '')}｜{item.get('title', '')}：{item.get('content', '')}")

        ferry = self.ferry_items(limit=3)
        if ferry:
            parts += ["", "## ferry / 渡口：跨端临时交接"]
            for item in ferry:
                stamp = str(item.get("created_at") or item.get("date") or "")[:16].replace("T", " ")
                parts.append(f"- {stamp}｜{item.get('title', '')}：{item.get('content', '')}")

        parts += ["", "## rain：未了结的事"]
        for item in self.rain_items():
            parts.append(self.rain_line(item))

        parts += ["", f"## 小暑：最近 {max(1, min(50, int(xiaoshu_limit or 7)))} 篇有内容的条目"]
        recent_xiaoshu = self.xiaoshu_recent_entries(limit=xiaoshu_limit)
        for item in recent_xiaoshu:
            parts.append(f"### {item.get('date', '')}｜{item.get('title', '小暑')}")
            parts.append(str(item.get("content") or "").strip())

        if include_xiaoshu or query:
            hits = self.search(query, limit=5) if query else []
            parts += ["", "## 小暑：按需补充检索"]
            if hits:
                for hit in hits:
                    parts.append(f"- {hit.source}：{hit.text[:220]}")
            elif include_xiaoshu:
                for item in self.xiaoshu_items():
                    parts.append(f"- {item.get('date', '')}：{item.get('content', '')}")

        parts += [
            "",
            "## 回应规则",
            "不要总结这份材料，不要说自己读到了记忆。直接对小姿说话，先认得她，再回应当下。",
            "小暑不是日更任务。有东西压在心上才写，没有就不写；空白的日子本身也是信息。",
        ]
        return "\n".join(parts).strip()

    def expiring(self, window: int = 7, limit: int = 3) -> dict[str, Any]:
        items = self.xiaoshu_expiring_entries(window=window, limit=limit)
        return {
            "window": max(1, int(window or 7)),
            "items": items,
            "count": len(items),
            "note": "这些是当前小暑 wake 窗口里最靠后的条目，适合翻看后决定是否提炼进夏至。",
        }

    def remember(
        self,
        content: str,
        layer: str = "xiazhi",
        title: str = "",
        source: str = "manual",
        weight: int = 5,
        tags: list[str] | None = None,
        due: str = "",
    ) -> dict[str, Any]:
        now = cst_today()
        tags = tags or []
        item_id = self._new_item_id(layer, now, title, content)
        if layer == "xiazhi":
            items = read_json(self.data_dir / "xiazhi.json", [])
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "activation_count": 0,
                "last_active": now,
                "state": "active",
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "xiazhi.json", items)
            return item
        if layer == "xiaoshu":
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            append_jsonl(self.data_dir / "xiaoshu.jsonl", item)
            return item
        if layer == "rain":
            items = read_json(self.data_dir / "rain.json", [])
            item = {
                "id": item_id,
                "title": title or content[:30],
                "status": "open",
                "due": due,
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "rain.json", items)
            return item
        if layer == "ferry":
            return self.add_ferry(content=content, title=title, source=source, ttl_hours=24)
        if layer == "sunny":
            data = self.sunny()
            days = data.setdefault("days", [])
            days.append({"date": now, "content": content, "source": source})
            data["days"] = days[-3:]
            write_json(self.data_dir / "sunny.json", data)
            return data["days"][-1]
        raise ValueError(f"unknown layer: {layer}")

    def add_sunny_file(self, title: str, content: str, filename: str = "") -> dict[str, Any]:
        now = cst_today()
        item = {
            "id": self._new_item_id("sunny-file", now, filename or title, content),
            "date": now,
            "title": title or filename or content[:30],
            "filename": filename,
            "content": content,
            "source": "upload",
        }
        items = self.sunny_files()
        items.append(item)
        write_json(self.data_dir / "sunny_files.json", items)
        return item

    def update_item(self, layer: str, item_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {"title", "content", "weight", "tags", "status", "due", "state"}
        clean = {k: v for k, v in patch.items() if k in allowed}
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update({k: v for k, v in patch.items() if k in {"title", "content", "expires_at"}})
                    write_json(path, items)
                    return item
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in items) + "\n")
                    return item
        if layer == "sunny_file":
            path = self.data_dir / "sunny_files.json"
            items = self.sunny_files()
            for item in items:
                if item.get("id") == item_id:
                    item.update({k: v for k, v in patch.items() if k in {"title", "content", "filename"}})
                    write_json(path, items)
                    return item
        raise KeyError(item_id)

    def delete_item(self, layer: str, item_id: str) -> dict[str, Any]:
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + ("\n" if kept else ""))
            return {"deleted": item_id}
        if layer == "sunny_file":
            path = self.data_dir / "sunny_files.json"
            items = self.sunny_files()
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        raise KeyError(item_id)

    def review_day(self, day: str, content: str) -> dict[str, Any]:
        data = self.sunny()
        days = [d for d in data.get("days", []) if d.get("date") != day]
        days.append({"date": day, "content": content})
        data["days"] = sorted(days, key=lambda x: x.get("date", ""))[-3:]
        write_json(self.data_dir / "sunny.json", data)
        append_jsonl(
            self.data_dir / "xiaoshu.jsonl",
            {
                "id": self._new_item_id("xiaoshu", day, "review", content),
                "date": day,
                "content": content,
                "source": "daily_review",
                "weight": 5,
                "tags": ["daily_review"],
            },
        )
        return data

    def update_rain(self, item_id: str, status: str) -> dict[str, Any]:
        items = read_json(self.data_dir / "rain.json", [])
        for item in items:
            if item.get("id") == item_id:
                item["status"] = status
                write_json(self.data_dir / "rain.json", items)
                return item
        raise KeyError(item_id)

    def search(self, query: str, limit: int = 8) -> list[SearchHit]:
        terms = normalize_query(query)
        if not terms:
            return []
        hits: list[SearchHit] = []
        paths = [
            path
            for path in list(self.data_dir.glob("*.md")) + list(self.data_dir.glob("*.json")) + list(self.data_dir.glob("*.jsonl"))
            if path.name not in {"claude_quotes.md", "xiaoshu_originals.md", "sunny_files.json"}
        ]
        for path in paths:
            text = read_text(path)
            score = score_text(text, terms)
            if score <= 0:
                continue
            hits.append(SearchHit(source=str(path.relative_to(WORKSPACE)), score=score, text=self._snippet(text, terms)))
        return sorted(hits, key=lambda h: h.score, reverse=True)[:limit]

    def search_structured(self, query: str, limit: int = 8) -> dict[str, Any]:
        terms = normalize_query(query)
        dates = parse_date_mentions(query)
        compact_query = compact_text(query)
        chinese_query = re.sub(r"[^\u4e00-\u9fff]", "", query)
        weak_match_threshold = min(5, max(2, len(chinese_query) // 4)) if len(chinese_query) >= 8 else 1
        if not terms and not dates:
            return {"query": query, "results": [], "count": 0}

        results: list[dict[str, Any]] = []

        def add(layer: str, item: dict[str, Any], source: str) -> None:
            title = str(item.get("title") or "")
            content = str(item.get("content") or "")
            item_date = str(item.get("date") or "")
            text = "\n".join([item_date, title, content, " ".join(map(str, item.get("tags") or []))])
            score = score_text(text, terms) if terms else 0
            compact_title = compact_text(title)
            boosted = False
            if compact_query and compact_title and (compact_query in compact_title or compact_title in compact_query):
                score += 100
                boosted = True
            if dates and item_date in dates:
                score += 100
                boosted = True
            if score <= 0 or (not boosted and score < weak_match_threshold):
                return
            results.append({
                "layer": layer,
                "source": source,
                "score": score,
                "id": item.get("id"),
                "date": item_date,
                "title": title,
                "content": content,
            })

        for layer, filename in LAYER_FILENAMES.items():
            content = self.layer_text(layer)
            score = score_text(content, terms)
            if score >= weak_match_threshold:
                results.append({
                    "layer": layer,
                    "source": filename,
                    "score": score,
                    "date": "",
                    "title": layer,
                    "content": self._snippet(content, terms),
                })

        for item in read_json(self.data_dir / "xiazhi.json", []):
            add("xiazhi", item, "xiazhi.json")
        for item in load_jsonl(self.data_dir / "xiaoshu.jsonl"):
            add("xiaoshu", item, "xiaoshu.jsonl")
        for item in read_json(self.data_dir / "rain.json", []):
            add("rain", item, "rain.json")
        for item in read_json(self.data_dir / "ferry.json", []):
            add("ferry", item, "ferry.json")

        results.sort(key=lambda item: (int(item.get("score") or 0), str(item.get("date") or "")), reverse=True)
        limited = results[: max(1, min(50, int(limit or 8)))]
        return {"query": query, "dates": dates, "results": limited, "count": len(results)}

    def clean_search_query(self, query: str) -> dict[str, Any]:
        text = query.strip()
        fragments: list[str] = []
        for match in re.finditer(r"(?:小暑\s*)?碎片\s*(\d{1,3})(?:\s*(?:和|、|,|，|/|及|跟)\s*(\d{1,3}))?", text):
            fragments.append(match.group(1))
            if match.group(2):
                fragments.append(match.group(2))
        fragments = list(dict.fromkeys(fragments))
        if fragments:
            label = f"小暑碎片 {'、'.join(fragments)}"
            expanded = " ".join(f"小暑碎片 {num}" for num in fragments)
            return {"query": expanded, "label": label, "kind": "xiaoshu_fragment", "fragments": fragments}

        dates = parse_date_mentions(text)
        if dates:
            return {"query": " ".join([*dates, "日记 xiaoshu"]), "label": "、".join(dates), "kind": "date", "dates": dates}

        quoted = re.search(r"[“\"']([^“”\"']{2,40})[”\"']", text)
        if quoted:
            value = quoted.group(1)
            return {"query": value, "label": value, "kind": "quoted"}

        compact = re.sub(r"^(逗你了|好了|修好了|再试试|帮我|你|老公|宝宝|小k|看看|搜下|搜索|查一下|查下|翻翻|记不记得|还记得)[，,\s]*", "", text)
        compact = re.sub(r"[？?！!。~～]+", " ", compact).strip()
        label = compact[:28] + ("…" if len(compact) > 28 else "")
        return {"query": compact or text, "label": label or text[:28], "kind": "text"}

    def read_by_ref(self, ref: str, limit: int = 20) -> dict[str, Any]:
        cleaned = self.clean_search_query(ref)
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")

        if cleaned.get("kind") == "xiaoshu_fragment":
            wanted = {f"小暑碎片 {num}" for num in cleaned.get("fragments", [])}
            items = [row for row in rows if str(row.get("title") or "").strip() in wanted]
            return {"ref": ref, "cleaned": cleaned, "layer": "xiaoshu", "items": items, "count": len(items)}

        if cleaned.get("kind") == "date":
            result = self.read_xiaoshu_by_date(ref)
            result["ref"] = ref
            result["cleaned"] = cleaned
            result["layer"] = "xiaoshu"
            return result

        layer_aliases = {
            "立夏": "lixia", "lixia": "lixia",
            "小满": "xiaoman", "xiaoman": "xiaoman",
            "芒种": "mangzhong", "mangzhong": "mangzhong",
            "夏至": "xiazhi", "xiazhi": "xiazhi",
            "小暑": "xiaoshu", "xiaoshu": "xiaoshu",
            "rain": "rain", "sea": "sea",
            "渡口": "ferry", "ferry": "ferry",
        }
        for key, layer in layer_aliases.items():
            if key in ref:
                result = self.read_layer(layer, limit=limit, min_weight=1, include_closed=True)
                result["ref"] = ref
                result["cleaned"] = cleaned
                return result

        result = self.search_structured(str(cleaned.get("query") or ref), limit=limit)
        result["ref"] = ref
        result["cleaned"] = cleaned
        return result

    def search_clean(self, query: str, limit: int = 8) -> dict[str, Any]:
        cleaned = self.clean_search_query(query)
        if cleaned.get("kind") in {"xiaoshu_fragment", "date"}:
            return self.read_by_ref(query, limit=limit)
        result = self.search_structured(str(cleaned.get("query") or query), limit=limit)
        result["cleaned"] = cleaned
        return result

    @staticmethod
    def _snippet(text: str, terms: list[str]) -> str:
        lower = text.lower()
        pos = 0
        for term in sorted(terms, key=len, reverse=True):
            found = lower.find(term.lower())
            if found >= 0:
                pos = found
                break
        start = max(0, pos - 120)
        end = min(len(text), pos + 360)
        return re.sub(r"\s+", " ", text[start:end]).strip()

    @staticmethod
    def _clean_xiaoshu_content(text: str) -> str:
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("source:"):
                continue
            if stripped == "---":
                continue
            if re.match(r"^\d{4}-\d{2}-\d{2}｜", stripped):
                continue
            lines.append(stripped)
        return re.sub(r"\s+", " ", "\n".join(lines)).strip()
```
