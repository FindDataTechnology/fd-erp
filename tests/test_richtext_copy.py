"""店面生成器的富文本渲染器与本仓根副本、模板层正本三方一致。

为什么要有这道门（2026-11-30 实撞）：`tools/gen_storefront.py` 曾经跨仓
`import fd_erp_vertical_templates.richtext`，并在 import 失败时静默退回纯转义。
CI 是单仓 checkout（兄弟仓不在），于是**同一份快照在 CI 与本地渲染出不同字节**——
「店面产物漂移」闸在 CI 上永远红、本地永远绿，而两边都读的是同一份已提交产物。

判据三层：
1. 生成器必须用本仓 `tools/richtext.py`，不得再跨仓 import（静态断言）；
2. 根副本与模板层正本**逐字节相等**（正本在座时；不在座如实 skip）；
3. 两棵树对同一批样例的渲染输出逐例相等（防「看起来一样、边界不同」）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FINDDATA = REPO.parent
GENERATOR = REPO / "tools" / "gen_storefront.py"
LOCAL_COPY = REPO / "tools" / "richtext.py"
CANONICAL = FINDDATA / "fd-erp-vertical-templates" / "fd_erp_vertical_templates" / "richtext.py"

#: 渲染边界样例：每一条都对应正本里的一条规则（内联/列表/分段/转义）。
CASES = [
    "纯文本一行",
    "**粗体** 与 *斜体*",
    "`code` 行内",
    "见 [官网](https://example.com/x)",
    "- 一\n- 二",
    "1. 甲\n2. 乙",
    "段落一\n\n段落二",
    "第一行\n第二行",
    "<script>alert(1)</script>",
    "[x](javascript:alert(1))",
    "1. a\n- b",
    "**a**b*c*",
]


def test_generator_uses_the_local_copy_and_never_imports_across_repos():
    code = GENERATOR.read_text(encoding="utf-8")
    # 必须有本仓副本的 import
    assert "from richtext import render" in code
    # 不得再出现跨仓 import 或「失败即退回纯转义」的兜底
    assert "fd-erp-vertical-templates" not in code.replace(
        "# 富文本：本仓**根副本**", ""
    ).replace("正本在 fd-erp-vertical-templates", ""), (
        "生成器里不该再有跨仓 import；富文本走本仓 tools/richtext.py")
    assert "except Exception:  # noqa: BLE001\n    def _rt_render" not in code


def test_local_copy_carries_a_provenance_header():
    text = LOCAL_COPY.read_text(encoding="utf-8")
    assert text.startswith("# 正本：fd-erp-vertical-templates/"), (
        "根副本必须在文件头写正本路径（工作区「根副本 = 正本 + 出处行」惯例）")


def test_local_copy_is_byte_identical_to_the_canonical():
    if not CANONICAL.is_file():
        pytest.skip(f"正本不在座，无法逐字节对拍：{CANONICAL}")
    local = LOCAL_COPY.read_text(encoding="utf-8")
    canonical = CANONICAL.read_text(encoding="utf-8")
    # 副本 = 若干行 `#` 出处注释 + 正本原文，正文逐字节相等
    body = "".join(
        line for line in local.splitlines(keepends=True) if not line.startswith("#")
    ).lstrip("\n")
    assert body == canonical, (
        "根副本正文与正本不一致——改正本后逐字节同步 tools/richtext.py")


def test_both_trees_render_every_case_identically():
    if not CANONICAL.is_file():
        pytest.skip(f"正本不在座，无法对拍渲染：{CANONICAL}")
    import importlib.util
    import sys as _sys

    _sys.path.insert(0, str(REPO / "tools"))
    import richtext as local  # noqa: E402

    spec = importlib.util.spec_from_file_location("rt_canonical", CANONICAL)
    canonical = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(canonical)

    diffs = [
        {"input": case, "local": local.render(case), "canonical": canonical.render(case)}
        for case in CASES
        if local.render(case) != canonical.render(case)
    ]
    assert diffs == [], json.dumps(diffs, ensure_ascii=False, indent=1)
