"""501 归属闸的负例自证（change: harden-erp-delivery-evidence 4.2）。

只断言「真树零问题」等于一段永远为真的断言；这里逐一造出三类失败并断言被点名。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "check_blocked_endpoints.py"
_spec = importlib.util.spec_from_file_location("_blocked_gate", MODULE_PATH)
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def _pkg(pid="p1", kind="tool-in-surface", subject="t", eps=None, note="note"):
    return {"id": pid, "criterion": {"kind": kind, "subject": subject, "note": note},
            "endpoints": eps or []}


def test_unassigned_501_is_named():
    live = {("GET", "/x"): {"capability": "c", "source": "app.py:1"}}
    problems, _ = gate.check({"packages": []}, live, {}, set())
    assert any("[未归属]" in p and "/x" in p for p in problems)


def test_resolved_dependency_but_still_501_is_red():
    live = {("GET", "/x"): {"capability": "c", "source": "app.py:1",
                            "planned_lane": "planned_lane: x"}}
    mapping = {"packages": [_pkg(eps=[{"method": "GET", "path": "/x"}])]}
    problems, _ = gate.check(mapping, live, {}, {"t"})
    assert any("[依赖已解除仍 501]" in p for p in problems)


def test_stale_package_is_red():
    mapping = {"packages": [_pkg(eps=[{"method": "GET", "path": "/gone"}])]}
    problems, _ = gate.check(mapping, {}, {}, set())
    assert any("[包陈旧]" in p and "/gone" in p for p in problems)


def test_real_tree_is_clean():
    """真树对拍（三仓在场时）：当前映射无问题。"""
    api = MODULE_PATH.parents[2] / "fd-erp-vertical-api"
    status = MODULE_PATH.parents[2] / "fd-erp-vertical-templates" / "connector-status.json"
    surface = MODULE_PATH.parents[2] / "fd-erp-ledger-mcp" / "tool-surface.json"
    if not (api.is_dir() and status.is_file() and surface.is_file()):
        return  # 单仓 checkout：兄弟仓不在场，按 SKIP 语义不判
    live = gate.live_501(api)
    mapping = gate.load_json(gate.MAP_PATH)
    problems, _ = gate.check(mapping, live, gate.connector_states(status),
                             gate.tool_names(surface))
    assert not problems, "\n".join(problems)
