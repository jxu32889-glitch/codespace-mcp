const GITHUB_API = "https://api.github.com";

function json(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "authorization, content-type, mcp-session-id",
      "access-control-allow-methods": "POST, GET, OPTIONS",
      ...extra,
    },
  });
}

function timingSafeEqual(a, b) {
  if (a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

async function gh(path, token, method = "GET") {
  const res = await fetch(GITHUB_API + path, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "codespace-mcp-worker",
    },
  });
  const text = await res.text();
  let data;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    throw new Error(`GitHub API ${res.status}: ${typeof data === "string" ? data : JSON.stringify(data)}`);
  }
  return data;
}

async function listAll(token) {
  let all = [];
  for (let page = 1; page <= 10; page++) {
    const data = await gh(`/user/codespaces?per_page=100&page=${page}`, token);
    const arr = Array.isArray(data.codespaces) ? data.codespaces : [];
    all = all.concat(arr);
    if (arr.length < 100) break;
  }
  return all;
}

function summarize(c) {
  return {
    name: c.name,
    display_name: c.display_name,
    repository: c.repository?.full_name,
    state: c.state,
    machine: c.machine?.display_name,
    created_at: c.created_at,
    updated_at: c.updated_at,
    web_url: c.web_url,
  };
}

async function resolveName(args, token) {
  if (args.name) return args.name;
  const all = await listAll(token);
  const match = all.filter((c) => {
    if (args.repository && c.repository?.full_name !== args.repository) return false;
    if (args.display_name && c.display_name !== args.display_name) return false;
    return true;
  });
  if (match.length === 0) throw new Error("未找到匹配的 Codespace");
  if (match.length > 1) {
    throw new Error("找到多个匹配的 Codespace，请提供 name: " + match.map((c) => c.name).join(", "));
  }
  return match[0].name;
}

async function callTool(name, args, token) {
  if (!token) throw new Error("Worker 缺少 GITHUB_TOKEN secret");

  if (name === "list_codespaces") {
    let all = await listAll(token);
    if (args.repository) all = all.filter((c) => c.repository?.full_name === args.repository);
    if (args.display_name) all = all.filter((c) => c.display_name === args.display_name);
    return all.map(summarize);
  }

  const n = await resolveName(args, token);
  const enc = encodeURIComponent(n);

  if (name === "get_codespace") {
    return summarize(await gh(`/user/codespaces/${enc}`, token));
  }
  if (name === "start_codespace") {
    await gh(`/user/codespaces/${enc}/start`, token, "POST");
    const s = summarize(await gh(`/user/codespaces/${enc}`, token));
    return {
      ...s,
      note: s.state === "Available"
        ? "已可用"
        : `当前状态 ${s.state}，启动是异步的，请稍后用 get_codespace 查询直到 state=Available`,
    };
  }
  if (name === "stop_codespace") {
    await gh(`/user/codespaces/${enc}/stop`, token, "POST");
    return summarize(await gh(`/user/codespaces/${enc}`, token));
  }
  throw new Error("未知工具: " + name);
}

const TOOLS = [
  {
    name: "list_codespaces",
    description: "列出当前 GitHub 用户的 Codespaces，可按仓库或显示名过滤",
    inputSchema: {
      type: "object",
      properties: {
        repository: { type: "string", description: "owner/repo" },
        display_name: { type: "string", description: "Codespace 显示名" },
      },
    },
  },
  {
    name: "get_codespace",
    description: "查看一个 Codespace 的状态",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string" },
        repository: { type: "string" },
        display_name: { type: "string" },
      },
    },
  },
  {
    name: "start_codespace",
    description: "启动一个已停止的 Codespace。可传 name，或 repository + display_name 自动查找",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string" },
        repository: { type: "string" },
        display_name: { type: "string" },
      },
    },
  },
  {
    name: "stop_codespace",
    description: "停止一个运行中的 Codespace",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string" },
        repository: { type: "string" },
        display_name: { type: "string" },
      },
    },
  },
];

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/mcp" && url.pathname !== "/") {
      return new Response("Not found", { status: 404 });
    }

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-headers": "authorization, content-type, mcp-session-id",
          "access-control-allow-methods": "POST, GET, OPTIONS",
        },
      });
    }

    const auth = request.headers.get("Authorization") || "";
    const expected = `Bearer ${env.MCP_TOKEN || ""}`;
    if (!env.MCP_TOKEN || !timingSafeEqual(auth, expected)) {
      return new Response("Unauthorized", { status: 401 });
    }
    if (!env.GITHUB_TOKEN) {
      return json({ error: "Worker 缺少 GITHUB_TOKEN secret" }, 500);
    }

    if (request.method === "GET") {
      return new Response(null, { status: 405, headers: { Allow: "POST, OPTIONS" } });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405, headers: { Allow: "POST, OPTIONS" } });
    }

    let body;
    try { body = await request.json(); } catch {
      return json({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, 400);
    }

    const msgs = Array.isArray(body) ? body : [body];
    const responses = [];
    const extraHeaders = {};

    for (const msg of msgs) {
      if (msg.method === "initialize") {
        responses.push({
          jsonrpc: "2.0",
          id: msg.id,
          result: {
            protocolVersion: msg.params?.protocolVersion || "2024-11-05",
            capabilities: { tools: {} },
            serverInfo: { name: "codespace-control", version: "1.0.0" },
          },
        });
        extraHeaders["Mcp-Session-Id"] = "stateless";
      } else if (msg.method === "notifications/initialized") {
        // no response
      } else if (msg.method === "ping") {
        responses.push({ jsonrpc: "2.0", id: msg.id, result: {} });
      } else if (msg.method === "tools/list") {
        responses.push({ jsonrpc: "2.0", id: msg.id, result: { tools: TOOLS } });
      } else if (msg.method === "tools/call") {
        const name = msg.params?.name;
        const args = msg.params?.arguments ?? {};
        try {
          const result = await callTool(name, args, env.GITHUB_TOKEN);
          responses.push({
            jsonrpc: "2.0",
            id: msg.id,
            result: { content: [{ type: "text", text: JSON.stringify(result, null, 2) }], isError: false },
          });
        } catch (e) {
          console.error("tool error", name, e);
          responses.push({
            jsonrpc: "2.0",
            id: msg.id,
            result: { content: [{ type: "text", text: String(e.message || e) }], isError: true },
          });
        }
      } else if (msg.id !== undefined) {
        responses.push({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "Method not found" } });
      }
    }

    if (responses.length === 0) return new Response(null, { status: 202 });
    return json(responses.length === 1 ? responses[0] : responses, 200, extraHeaders);
  },
};
