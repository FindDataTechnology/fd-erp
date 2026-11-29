"""commerce-agents 适配器：映射逻辑用假 HTTP 验证（不依赖线上）。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("shopping_agent")

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import commerce_agent_bridge as bridge  # type: ignore  # noqa: E402
from shopping_agent.types import ShoppingSessionContext  # noqa: E402

SESSION = ShoppingSessionContext(session_id="s", user_id="u")


def test_search_and_cart_mapping(monkeypatch):
    calls = []

    def fake_req(method, url, body=None):
        calls.append((method, url, body))
        if url.endswith("/products?limit=500"):
            return {"data": [{"productId": "P1", "title": "矿泉水", "category": "饮品",
                              "unit_price": "12.5", "currency": "CNY", "images": []}]}
        if url.endswith("/acp/carts"):
            return {"data": {"id": "cart-1", "currency": "CNY", "totals": [],
                             "line_items": [{"item_id": "P1", "quantity": 2,
                                             "unit_amount": 1250}]}}
        if "/acp/carts/" in url:
            return {"data": {"id": "cart-1", "currency": "CNY", "totals": [],
                             "line_items": [{"item_id": "P1", "quantity": 2,
                                             "unit_amount": 1250}]}}
        raise AssertionError(url)

    monkeypatch.setattr(bridge, "_req", fake_req)
    b = bridge.FindDataStorefront("https://api.test", "acme")

    found = asyncio.run(b.search_products(SESSION, "水"))
    assert [p.product_id for p in found] == ["P1"]
    cart = asyncio.run(b.add_to_cart(SESSION, "P1", 2))
    assert cart.items[0].product_id == "P1" and cart.items[0].quantity == 2
    assert any(url.endswith("/acp/carts") for _, url, _ in calls)
