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

自动铸 key 的账号在 `shared/agent-mint.json`（shop-agent@finddatatech.cloud, user 206,
group 3）；管理面地址是集群内 `http://100.64.0.9:32080`，admin key 从 k8s secret
`fd-prod/wanxing-fleet` 的 `sub2api_admin_key` 取。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_MCP = "https://erp.finddatatech.cloud/shop-api/shop/acme/acp/mcp"
#: 词元（sub2api）网关：自动铸 key 用；BYOK 时完全不需要这些。
WANXING_BASE = os.environ.get("WANXING_LLM_BASE", "https://token.finddatatech.cloud/v1")
MINT_CONFIG = os.environ.get("AGENT_MINT_CONFIG") or str(
    __import__("pathlib").Path(__file__).resolve().parents[1] / "shared" / "agent-mint.json")


def _mint_config() -> dict:
    import pathlib
    try:
        return json.loads(pathlib.Path(MINT_CONFIG).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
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


def _admin_call(path: str, *, method: str = "GET", body: dict | None = None) -> dict:
    base = os.environ.get("SUB2API_BASE_URL", "http://127.0.0.1:32080").rstrip("/")
    key = os.environ.get("SUB2API_ADMIN_KEY") or os.environ.get("SUB2API_ADMIN_TOKEN") or ""
    if not key:
        raise SystemExit("判不出：--mint-key 需要 SUB2API_ADMIN_KEY/SUB2API_ADMIN_TOKEN")
    req = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"content-type": "application/json", "x-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            doc = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"词元管理面 {method} {path} → {exc.code}") from exc
    if isinstance(doc, dict) and doc.get("code") not in (None, 0):
        raise SystemExit(f"词元管理面失败：{doc.get('message')}")
    return doc.get("data") or doc


def mint_wanxing_key(name: str | None = None,
                     group_id: int | None = None) -> tuple[str, int | None]:
    """用管理凭据给「词元」用户铸一把 sk- key（不出现在输出里）。"""
    cfg = _mint_config()
    user_id = str(os.environ.get("AGENT_MINT_USER_ID")
                  or os.environ.get("SUB2API_AGENT_USER_ID")
                  or cfg.get("user_id") or os.environ.get("SUB2API_ADMIN_USER_ID") or "")
    if not user_id:
        email = os.environ.get("SUB2API_ADMIN_EMAIL", "")
        found = _admin_call(f"/api/v1/admin/users?search={email}&page=1&page_size=50")
        users = found.get("items") or []
        user_id = str(users[0]["id"]) if users else ""
    if not user_id:
        raise SystemExit("判不出：缺 SUB2API_ADMIN_USER_ID（或可检索的 ADMIN_EMAIL）")
    gid = (group_id if group_id is not None
           else int(os.environ.get("AGENT_MINT_GROUP_ID")
                    or _mint_config().get("group_id") or 3))
    out = _admin_call(f"/api/v1/admin/users/{int(user_id)}/api-keys",
                      method="POST",
                      body={"name": (name or "shop-agent")[:64], "group_id": gid})
    key = out.get("key")
    if not isinstance(key, str) or not key.startswith("sk-"):
        raise SystemExit("词元回了 key 但没有 sk- 值")
    return key, out.get("id")


def delete_wanxing_key(key_id: int | None) -> None:
    if key_id is None:
        return
    try:
        _admin_call(f"/api/v1/admin/api-keys/{int(key_id)}", method="DELETE")
    except SystemExit:
        pass


def list_models(base: str, key: str) -> list[str]:
    req = urllib.request.Request(base.rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        doc = json.loads(r.read() or b"{}")
    return [m.get("id") for m in doc.get("data") or [] if m.get("id")]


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
         "content": "你是购物助手。先用 search_products 找商品，再用 create_checkout_session "
                    "下单（item_id 用搜索结果里的 productId）；本店是预付单，下单后告知买家"
                    "按 get_payment_instructions 的指引付款。只通过工具操作，不编造订单号。"},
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
    ap.add_argument("--mint-key", action="store_true",
                    help="用词元管理凭据自动铸一把 sk- key（跑完删除）")
    ap.add_argument("--mint-group", type=int, default=None)
    ap.add_argument("--keep-minted", action="store_true",
                    help="保留自动铸的 key（默认跑完删除，避免孤儿）")
    ap.add_argument("--probe-only", action="store_true",
                    help="只铸 key + 列模型，不跑模型回合（验证接线）")
    args = ap.parse_args(argv)

    key = args.api_key
    base = args.base_url
    minted_id = None
    if args.mint_key:
        key, minted_id = mint_wanxing_key(group_id=args.mint_group)
        base = base or WANXING_BASE
        if args.probe_only:
            models = list_models(base, key)
            print(f"已铸 key（id={minted_id}），{base} 可用模型 {len(models)} 个：")
            print(chr(10).join(models[:20]))
            if not args.keep_minted:
                delete_wanxing_key(minted_id)
                print("已删除本次铸的 key。")
            return 0
        model = args.model or (list_models(base, key) or [""])[0]
        if not model:
            print("判不出：铸到 key 但模型列表为空")
            return 2
        args.model = model
    if not base or not args.model:
        print("判不出：需要 --base-url/--model（或 OPENAI_* / AGENT_*）；"
              "任何 OpenAI 兼容端点都行（OpenAI/DeepSeek/LiteLLM/vLLM/Ollama），"
              "或用 --mint-key 自动铸词元 key")
        return 2
    try:
        answer = run(args.prompt, base=base, key=key,
                     model=args.model, mcp_url=args.mcp_url)
        print(answer)
        return 0
    finally:
        if args.mint_key and not args.keep_minted:
            delete_wanxing_key(minted_id)


if __name__ == "__main__":
    sys.exit(main())
