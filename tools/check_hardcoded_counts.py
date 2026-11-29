#!/usr/bin/env python3
"""对外材料手写计数扫描（change: harden-erp-delivery-evidence 3.1）。

数字会 rot，口径会分叉：生成器已从 `coverage/evidence.json` 现算路由/占位，
但材料里仍可能手写「65 路由」。本闸扫描对外材料里的「数字 + 领域词」配对，
排除代码围栏与 claim-gate 生成块（那些由生成器写、不是手写）。

命中即红，并给出文件、行号与数字；修法是把数字改为派生占位或删掉。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TARGETS = (
    # 只扫**手写**材料；README/site 是生成物，数字来自生成器，扫它们只会假红。
    "fd-erp/PRODUCT.md",
    "fd-erp/docs/README.md",
)

#: 「数字 + 领域词」：只扫可能被当成对外事实的计数，不扫日期/版本/金额。
COUNT_RE = re.compile(
    r"(?<![\w.-])(\d{1,6})\s*(?:条|个)?\s*(路由|MCP\s*工具|工具|连接器|行业模板|模板|功能点)")
FENCE_RE = re.compile(r"^\s*```")
BLOCK_BEGIN = "<!-- claim-gate:begin:"
BLOCK_END = "<!-- claim-gate:end:"


def scan_text(text: str, *, name: str = "<text>") -> list[str]:
    hits: list[str] = []
    in_fence = False
    in_block = False
    for no, line in enumerate(text.splitlines(), start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if BLOCK_BEGIN in line:
            in_block = True
            continue
        if BLOCK_END in line:
            in_block = False
            continue
        if in_block:
            continue
        for m in COUNT_RE.finditer(line):
            hits.append(f"{name}:{no}: 手写计数「{m.group(0).strip()}」"
                        "——改为由 evidence 快照/工具面/清单派生")
    return hits


def scan(paths: list[Path]) -> list[str]:
    out: list[str] = []
    for p in paths:
        if p.is_file():
            out.extend(scan_text(p.read_text(encoding="utf-8"),
                                 name=str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="对外材料手写计数扫描")
    ap.add_argument("paths", nargs="*", help="要扫的文件（缺省 fd-erp 对外材料）")
    args = ap.parse_args(argv)
    paths = [Path(p) for p in args.paths] if args.paths else [ROOT / p for p in DEFAULT_TARGETS]
    hits = scan(paths)
    if hits:
        print(f"FAIL: 手写计数 {len(hits)} 处：")
        for h in hits:
            print("  " + h)
        return 1
    print(f"OK: {len(paths)} 份对外材料无手写计数")
    return 0


if __name__ == "__main__":
    sys.exit(main())
