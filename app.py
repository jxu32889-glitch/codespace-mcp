import os
import json
import base64
import urllib.request
import urllib.error

GITHUB_API = "https://api.github.com"

def gh(path, token, method="GET"):
    url = GITHUB_API + path
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "aliyun-fc-mcp"
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        raise Exception("GitHub API " + str(e.code) + ": " + text)

def list_all(token):
    all_cs = []
    page = 1
    while page <= 10:
        data = gh("/user/codespaces?per_page=100&page=" + str(page), token)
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
        "web_url": c.get("web_url")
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
        c = gh("/user/codespaces/" + enc, token)
        return summarize(c)
    if name == "start_codespace":
        gh("/user/codespaces/" + enc + "/start", token, "POST")
        c = gh("/user/codespaces/" + enc, token)
        s = summarize(c)
        s["note"] = "已可用" if s.get("state") == "Available" else "当前状态 " + str(s.get("state")) + "，启动是异步的，请稍后用 get_codespace 查询直到 state=Available"
        return s
    if name == "stop_codespace":
        gh("/user/codespaces/" + enc + "/stop", token, "POST")
        c = gh("/user/codespaces/" + enc, token)
        s = summarize(c)
        s["note"] = "已停止" if s.get("state") == "Shutdown" else "当前状态 " + str(s.get("state")) + "，停止是异步的，请稍后用 get_codespace 查询直到 state=Shutdown"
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
                "display_name": {"type": "string", "description": "Codespace 显示名"}
            }
        }
    },
    {
        "name": "get_codespace",
        "description": "查看一个 Codespace 的状态",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"}
            }
        }
    },
    {
        "name": "start_codespace",
        "description": "启动一个已停止的 Codespace。可传 name，或 repository + display_name 自动查找",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"}
            }
        }
    },
    {
        "name": "stop_codespace",
        "description": "停止一个运行中的 Codespace",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "repository": {"type": "string"},
                "display_name": {"type": "string"}
            }
        }
    }
]

def make_response(status, body=None):
    headers = {
        "content-type": "application/json; charset=utf-8",
        "access-control-allow-origin": "*",
        "access-control-allow-headers": "authorization, content-type, mcp-session-id",
        "access-control-allow-methods": "POST, GET, OPTIONS"
    }
    if body is None:
        return {"statusCode": status, "headers": headers, "body": ""}
    if isinstance(body, (dict, list)):
        body = json.dumps(body, ensure_ascii=False)
    return {"statusCode": status, "headers": headers, "body": body}

def handler(event, context):
    # FC HTTP 触发器传给 event 的结构可能是 dict 或 json 字符串
    if isinstance(event, str):
        try:
            event = json.loads(event)
        except Exception:
            return make_response(400, "Invalid event")
    if not isinstance(event, dict):
        return make_response(400, "Invalid event")

    method = (event.get("httpMethod") or event.get("method") or "GET").upper()
    headers = event.get("headers") or {}
    path = event.get("path") or event.get("rawPath") or "/"

    if method == "OPTIONS":
        return make_response(204, None)

    if method == "GET":
        return make_response(200, {"status": "ok", "service": "aliyun-fc-codespace-mcp"})

    if method != "POST":
        return make_response(405, "Method Not Allowed")

    if path not in ("/mcp", "/", "/invoke"):
        return make_response(404, "Not found")

    auth = headers.get("Authorization") or headers.get("authorization") or ""
    mcp_token = os.environ.get("MCP_TOKEN", "")
    expected = "Bearer " + mcp_token
    if not mcp_token or auth != expected:
        return make_response(401, "Unauthorized")

    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        body = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return make_response(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})

    msgs = body if isinstance(body, list) else [body]
    responses = []

    for msg in msgs:
        m = msg.get("method")
        mid = msg.get("id")
        if m == "initialize":
            responses.append({
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "aliyun-fc-codespace-control", "version": "1.0.0"}
                }
            })
        elif m == "notifications/initialized":
            pass
        elif m == "ping":
            responses.append({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif m == "tools/list":
            responses.append({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif m == "tools/call":
            tname = (msg.get("params") or {}).get("name")
            targs = (msg.get("params") or {}).get("arguments") or {}
            try:
                res = call_tool(tname, targs, os.environ.get("GITHUB_TOKEN", ""))
                responses.append({
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": False
                    }
                })
            except Exception as e:
                responses.append({
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "content": [{"type": "text", "text": str(e)}],
                        "isError": True
                    }
                })
        elif mid is not None:
            responses.append({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})

    if not responses:
        return make_response(202, None)

    out = responses[0] if len(responses) == 1 else responses
    return make_response(200, out)
