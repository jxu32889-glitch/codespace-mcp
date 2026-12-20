import os
import json
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

GITHUB_API = "https://api.github.com"

def gh(path, token, method="GET"):
    req = urllib.request.Request(
        GITHUB_API + path,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "aliyun-fc-mcp"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read().decode("utf-8")
            return resp.status, json.loads(data) if data else None
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        raise Exception(f"GitHub API {e.code}: {text}")
    except Exception as e:
        raise Exception(f"GitHub API error: {e}")

def list_all(token):
    all_cs = []
    page = 1
    while page <= 10:
        _, data = gh(f"/user/codespaces?per_page=100&page={page}", token)
        arr = data.get("codespaces", []) if isinstance(data, dict) else []
        all_cs.extend(arr)
        if len(arr) < 100:
            break
        page += 1
    return all_cs

def summarize(c):
    return {
        "name": c.get("name"),
        "display_name": c.get("display_name"),
        "repository": (c.get("repository") or {}).get("full_name"),
        "state": c.get("state"),
        "machine": (c.get("machine") or {}).get("display_name"),
        "created_at": c.get("created_at"),
        "updated_at": c.get("updated_at"),
        "web_url": c.get("web_url"),
    }

def resolve_name(args, token):
    if args.get("name"):
        return args["name"]
    all_cs = list_all(token)
    matched = []
    for c in all_cs:
        repo = (c.get("repository") or {}).get("full_name")
        if args.get("repository") and repo != args["repository"]:
            continue
        if args.get("display_name") and c.get("display_name") != args["display_name"]:
            continue
        matched.append(c)
    if len(matched) == 0:
        raise Exception("未找到匹配的 Codespace")
    if len(matched) > 1:
        raise Exception("找到多个匹配的 Codespace，请提供 name: " + ", ".join([x.get("name", "") for x in matched]))
    return matched[0]["name"]

def call_tool(name, args, token):
    if not token:
        raise Exception("缺少 GITHUB_TOKEN 环境变量")

    if name == "list_codespaces":
        all_cs = list_all(token)
        if args.get("repository"):
            all_cs = [c for c in all_cs if (c.get("repository") or {}).get("full_name") == args["repository"]]
        if args.get("display_name"):
            all_cs = [c for c in all_cs if c.get("display_name") == args["display_name"]]
        return [summarize(c) for c in all_cs]

    n = resolve_name(args, token)
    enc = urllib.parse.quote(n, safe="")

    if name == "get_codespace":
        _, c = gh(f"/user/codespaces/{enc}", token)
        return summarize(c)

    if name == "start_codespace":
        gh(f"/user/codespaces/{enc}/start", token, "POST")
        _, c = gh(f"/user/codespaces/{enc}", token)
        s = summarize(c)
        s["note"] = "已可用" if s.get("state") == "Available" else f"当前状态 {s.get('state')}，启动是异步的，请稍后用 get_codespace 查询直到 state=Available"
        return s

    if name == "stop_codespace":
        gh(f"/user/codespaces/{enc}/stop", token, "POST")
        _, c = gh(f"/user/codespaces/{enc}", token)
        s = summarize(c)
        s["note"] = "已停止" if s.get("state") == "Shutdown" else f"当前状态 {s.get('state')}，停止是异步的，请稍后用 get_codespace 查询直到 state=Shutdown"
        return s

    raise Exception("未知工具: " + name)

TOOLS = [
    {
        "name": "list_codespaces",
        "description": "列出当前 GitHub 用户的 Codespaces，可按仓库或显示名过滤",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repository": {"type": "string", "description": "owner/repo"},
                "display_name": {"type": "string", "description": "Codespace 显示名"},
            },
        },
    },
    {
        "name": "get_codespace",
        "description": "查看一个 Codespace 的状态",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"},
            },
        },
    },
    {
        "name": "start_codespace",
        "description": "启动一个已停止的 Codespace。可传 name，或 repository + display_name 自动查找",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"},
            },
        },
    },
    {
        "name": "stop_codespace",
        "description": "停止一个运行中的 Codespace",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"},
            },
        },
    },
]

class MCPHandler(BaseHTTPRequestHandler):
    def _send(self, status, body=None, headers=None):
        self.send_response(status)
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        if body is not None:
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False)
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.wfile.write(body)

    def _cors(self):
        return {
            "access-control-allow-origin": "*",
            "access-control-allow-headers": "authorization, content-type, mcp-session-id",
            "access-control-allow-methods": "POST, GET, OPTIONS",
        }

    def do_OPTIONS(self):
        self._send(204, None, self._cors())

    def do_GET(self):
        self._send(200, {"status": "ok", "service": "aliyun-fc-codespace-mcp"}, self._cors())

    def do_POST(self):
        if self.path not in ("/mcp", "/"):
            self._send(404, "Not found", self._cors())
            return

        auth = self.headers.get("Authorization", "")
        expected = "Bearer " + os.environ.get("MCP_TOKEN", "")
        if not os.environ.get("MCP_TOKEN") or auth != expected:
            self._send(401, "Unauthorized", self._cors())
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, self._cors())
            return

        msgs = body if isinstance(body, list) else [body]
        responses = []
        extra_headers = dict(self._cors())

        for msg in msgs:
            method = msg.get("method")
            mid = msg.get("id")

            if method == "initialize":
                responses.append({
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "aliyun-fc-codespace-control", "version": "1.0.0"},
                    },
                })
                extra_headers["Mcp-Session-Id"] = "stateless"
            elif method == "notifications/initialized":
                pass
            elif method == "ping":
                responses.append({"jsonrpc": "2.0", "id": mid, "result": {}})
            elif method == "tools/list":
                responses.append({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                tname = (msg.get("params") or {}).get("name")
                targs = (msg.get("params") or {}).get("arguments") or {}
                try:
                    result = call_tool(tname, targs, os.environ.get("GITHUB_TOKEN", ""))
                    responses.append({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                            "isError": False,
                        },
                    })
                except Exception as e:
                    responses.append({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "content": [{"type": "text", "text": str(e)}],
                            "isError": True,
                        },
                    })
            elif mid is not None:
                responses.append({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})

        if not responses:
            self._send(202, None, extra_headers)
            return

        out = responses[0] if len(responses) == 1 else responses
        self._send(200, out, extra_headers)

    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    print("Server starting on 0.0.0.0:9000 ...", flush=True)
    HTTPServer(("0.0.0.0", 9000), MCPHandler).serve_forever()
