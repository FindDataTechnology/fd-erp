"""模型无关 agent runner：用假模型端点驱动真实 ACP MCP（工具面真跑）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import agent_runner as ar  # type: ignore  # noqa: E402


def test_runner_drives_tools_through_openai_compatible_api():
    turns = {"n": 0}
    seen = []

    def fake_transport(url, body, headers=None):
        seen.append((url, body, headers))
        turns["n"] += 1
        if turns["n"] == 1:
            return {"choices": [{"message": {
                "role": "assistant", "content": "",
                "tool_calls": [{"id": "call-1", "type": "function",
                                "function": {"name": "get_checkout_session",
                                             "arguments": json.dumps(
                                                 {"session_id": "SO-DF26D911FA"})}}]}}]}
        return {"choices": [{"message": {"role": "assistant",
                                         "content": "查到了，该单已取消。"}}]}

    answer = ar.run("查一下 SO-DF26D911FA",
                    base="https://api.example.test/v1", key="k",
                    model="any-model",
                    mcp_url="https://erp.finddatatech.cloud/shop-api/shop/acme/acp/mcp",
                    transport=fake_transport, echo=lambda *_: None)
    assert "已取消" in answer
    assert seen[0][0].endswith("/chat/completions")
    assert seen[0][1]["tools"] and seen[0][1]["model"] == "any-model"
