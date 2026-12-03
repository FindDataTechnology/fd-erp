"""REST 读面 ↔ MCP 读工具对等闸的负例自证（change: fix-invoice-read-mcp-parity 2.3）。

只断言「真树零问题」等于一段永远为真的断言；这里造出「REST 有、MCP 无、未声明豁免」
的孤儿读端点并断言被点名——这一臂在旧闸（只判 REST↔REST 声明）下必绿，证明原本漏判。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "check_mcp_surface_parity.py"
_spec = importlib.util.spec_from_file_location("_mcp_parity_gate", MODULE_PATH)
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

ORPHAN = ("app = 1\n"
          "@app.get('/erp/supply-chain/v1/fi/invoices')\n"
          "async def a(): ...\n")


def _check(tmp_path: Path, src: str, manifest: dict, baseline: set[str] | None = None):
    d = tmp_path / "api"
    d.mkdir(parents=True, exist_ok=True)
    (d / "faces.py").write_text(src, encoding="utf-8")
    return gate.check(d, manifest, baseline)


def test_orphan_read_endpoint_is_red_and_named(tmp_path):
    problems = _check(tmp_path, ORPHAN, {})
    assert any("/erp/supply-chain/v1/fi/invoices" in p for p in problems)


def test_mcp_tool_cover_turns_it_green(tmp_path):
    problems = _check(tmp_path, ORPHAN,
                      {"covers": ["/erp/supply-chain/v1/fi/invoices"]})
    assert problems == []


def test_frontend_only_needs_a_real_reason(tmp_path):
    assert _check(tmp_path / "a", ORPHAN,
                  {"frontend-only": {"/erp/supply-chain/v1/fi/invoices": ""}})
    assert _check(tmp_path / "b", ORPHAN,
                  {"frontend-only": {"/erp/supply-chain/v1/fi/invoices":
                                     "纯界面渲染辅助，agent 决策不需要它"}}) == []


def test_baseline_only_shrinks(tmp_path):
    # 已被认领却还在基线里 → 红（基线只缩不长）。
    problems = _check(tmp_path, ORPHAN,
                      {"covers": ["/erp/supply-chain/v1/fi/invoices"]},
                      {"/erp/supply-chain/v1/fi/invoices"})
    assert any("baseline" in p for p in problems)


def test_real_tree_is_clean():
    """真树对拍（兄弟仓在场时）：当前声明无问题。"""
    root = MODULE_PATH.parents[2]
    api = root / "fd-erp-vertical-api" / "fd_erp_vertical_api"
    if not api.is_dir():
        return  # 单仓 checkout：兄弟仓不在场，按 SKIP 语义不判
    import json
    manifest = json.loads((MODULE_PATH.parent / "surfaces"
                           / "mcp-read-surface.json").read_text(encoding="utf-8"))
    base_path = MODULE_PATH.parent / "surfaces" / "mcp-read-surface-baseline.json"
    baseline = set(json.loads(base_path.read_text(encoding="utf-8"))["routes"])
    assert gate.check(api, manifest, baseline) == []
