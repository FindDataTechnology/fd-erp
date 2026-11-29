"""手写计数扫描的负例自证（change: harden-erp-delivery-evidence 3.1）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "check_hardcoded_counts.py"
_spec = importlib.util.spec_from_file_location("_counts_gate", MODULE_PATH)
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def test_handwritten_count_is_flagged():
    hits = gate.scan_text("本服务 REST 65 路由，另见 3 个行业模板。\n")
    assert len(hits) == 2
    assert "65 路由" in hits[0]


def test_generated_block_is_ignored():
    text = ("<!-- claim-gate:begin:coverage-matrix -->\n"
            "REST 153 路由\n"
            "<!-- claim-gate:end:coverage-matrix -->\n")
    assert gate.scan_text(text) == []


def test_code_fence_is_ignored():
    assert gate.scan_text("```\n示例 65 路由\n```\n") == []


def test_dates_and_versions_are_not_counts():
    assert gate.scan_text("发布于 2026-11-29，版本 v1.2.3。\n") == []
