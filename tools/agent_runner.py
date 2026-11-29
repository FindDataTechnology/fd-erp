#!/usr/bin/env python3
"""模型无关的购物 agent（change acp-checkout-surface / commerce-agent-bridge 配套）。

为什么不是"Anthropic 配置"：anthropics/commerce-agents 只是一个**参考实现**，
我们借的是它的后端接口形状；真正对外的是 ACP（REST + MCP）。本 runner 用
**OpenAI 兼容的 /chat/completions 工具调用**驱动同一个 MCP 店，因此可接：
OpenAI、DeepSeek、LiteLLM、vLLM、Ollama 或任何自建兼容端点——只要换 base_url/model。

用法：
  AGENT_BASE_URL=https://api.deepseek.com/v1 AGENT_API_KEY=... AGENT_MODEL=deepseek-chat \\
  python3 fd-erp/tools/agent_runner.py --prompt "帮我买两瓶矿泉水"
  （也读 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL）
  --mcp-url 默认 acme 的 ACP MCP 地址。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_MCP = "https://erp.finddatatech.cloud/shop-api/shop/acme/acp/mcp"
MAX_TURNS = 8


def _post(url: str, body: dict, headers: dict | None = None,
          timeout: int = 60) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code} from {url}: "
                         f"{exc.read().decode('utf-8', 'replace')[:300]}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"连不上 {url}：{exc}") from exc


def mcp_call(url: str, payload: dict) -> dict:
    return _post(url, {"jsonrpc": "2.0", **payload})


def load_tools(mcp_url: str) -> list[dict]:
    body = mcp_call(mcp_url, {"id": 1, "method": "tools/list"})
    return body.get("result", {}).get("tools", [])


def call_tool(mcp_url: str, name: str, arguments: dict) -> dict:
    body = mcp_call(mcp_url, {"id": 2, "method": "tools/call",
                              "params": {"name": name, "arguments": arguments}})
    result = body.get("result") or {}
    if result.get("isError"):
        return {"error": (result.get("content") or [{}])[0].get("text", "tool error")}
    return result.get("structuredContent") or {}


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function",
             "function": {"name": t["name"],
                          "description": t.get("description", ""),
                          "parameters": t.get("inputSchema") or {"type": "object"}}}
            for t in tools]


def chat(base: str, key: str, model: str, messages: list[dict],
         tools: list[dict], transport=_post) -> dict:
    body = {"model": model, "messages": messages,
            "tools": tools, "tool_choice": "auto", "temperature": 0}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    resp = transport(f"{base.rstrip('/')}/chat/completions", body, headers)
    return resp["choices"][0]["message"]


def run(prompt: str, *, base: str, key: str, model: str, mcp_url: str,
        transport=_post, echo=print) -> str:
    tools = load_tools(mcp_url)
    oa_tools = to_openai_tools(tools)
    messages: list[dict] = [
        {"role": "system",
         "content": "你是一个购物助手。只通过工具完成操作；下单前确认买家已接受预付方式。"},
        {"role": "user", "content": prompt}]
    for _ in range(MAX_TURNS):
        msg = chat(base, key, model, messages, oa_tools, transport=transport)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or ""
        for call in calls:
            fn = call.get("function") or {}
            args = {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = call_tool(mcp_url, fn.get("name", ""), args)
            echo(f"[tool] {fn.get('name')} -> {json.dumps(result, ensure_ascii=False)[:300]}")
            messages.append({"role": "tool", "tool_call_id": call.get("id"),
                             "content": json.dumps(result, ensure_ascii=False)})
    return "（达到最大轮次仍未完成；上面的工具调用是全部进展）"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="模型无关的 ACP 购物 agent")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--base-url", default=os.environ.get(
        "AGENT_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "")
    ap.add_argument("--api-key", default=os.environ.get(
        "AGENT_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
    ap.add_argument("--model", default=os.environ.get(
        "AGENT_MODEL") or os.environ.get("OPENAI_MODEL") or "")
    ap.add_argument("--mcp-url", default=os.environ.get("AGENT_MCP_URL") or DEFAULT_MCP)
    args = ap.parse_args(argv)
    if not args.base_url or not args.model:
        print("判不出：需要 --base-url/--model（或 OPENAI_* / AGENT_*）；"
              "任何 OpenAI 兼容端点都行（OpenAI/DeepSeek/LiteLLM/vLLM/Ollama）")
        return 2
    answer = run(args.prompt, base=args.base_url, key=args.api_key,
                 model=args.model, mcp_url=args.mcp_url)
    print(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
