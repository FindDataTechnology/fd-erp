"""店面索引 → 店目录投影（纯函数）与同步口径。"""
from __future__ import annotations

import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import sync_shop_directory as sync  # type: ignore  # noqa: E402


def test_entries_project_index():
    idx = {"shops": [{"tenant": "a", "title": "A 店", "url": "/shop/a/",
                      "categories": ["饮品"]}]}
    rows = sync.entries_from(idx, "https://example.test/")
    assert rows == [{"tenant": "a", "title": "A 店",
                     "public_base": "https://example.test/shop/a/",
                     "categories": ["饮品"], "keywords": []}]
