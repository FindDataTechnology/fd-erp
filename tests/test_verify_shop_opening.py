"""开张验收脚本测试（change establish-ai-native-ecommerce-stack 5.3）。

spec `ecommerce-tenant-provisioning`：「已开张」以一次真实匿名下单链路为判据，
MUST NOT 以部署成功/构建成功/配置存在作为开张证据。

这组测试守的是「这条判据真的会红」——一个永远返回 ok 的验收脚本比没有更糟。
用假 HTTP 层替掉网络，判据逻辑本身照真跑。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import verify_shop_opening as vso  # type: ignore  # noqa: E402

BASE = "http://shop.test"

#: 第 3/4 步要商家身份（change close-the-storefront-loop 起脚本签名要求非空令牌）。
MERCHANT_TOKEN = "test-merchant-token"


def _patch(monkeypatch, responses: dict):
    """responses: {(method, path_suffix[, 第 n 次]): (status, body)}。

    同一路径需要先后返回不同结果时（例如 confirm 前/后各读一次订单），键可带次序。
    未登记的路径即测试失败——一个永远返回 ok 的桩会让判据变成永真。
    """
    seen: dict[tuple, int] = {}
    # 长后缀优先：`/shop/acme/orders/SO-1` 与 `/merchant/orders/SO-1/payment` 都能匹配
    # 到同一 URL 的前缀关系，短的那个先命中就会把真实请求认错。
    ordered = sorted(responses.items(), key=lambda kv: -len(kv[0][1]))

    def fake(method, url, body=None, headers=None, timeout=20):
        for key, resp in ordered:
            m, suffix = key[0], key[1]
            if m != method or not url.endswith(suffix):
                continue
            if len(key) == 3:
                seen[(m, suffix)] = seen.get((m, suffix), 0) + 1
                if seen[(m, suffix)] != key[2]:
                    continue
            return resp
        raise AssertionError(f"未预期的请求：{method} {url}")
    monkeypatch.setattr(vso, "_req", fake)


PRODUCT = {"productId": "SKU-1", "title": "商品", "unit_price": "88",
           "currency": "CNY", "price_source": "retail/price-list/v1"}


def test_four_steps_pass_means_opened(monkeypatch):
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [PRODUCT]}),
        ("POST", "/shop/acme/orders"): (200, {"ok": True, "data": {
            "order_ref": "SO-1", "amount_total": "88", "currency": "CNY",
            "settlement_mode": "prepaid", "payment_state": "awaiting_payment"}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/payment"): (200, {"ok": True, "data": {
            "received": True, "requires_posting": False}}),
        # 第 3 步之后读一次订单（复核到账），第 4 步 confirm 之后再复核一次（confirmed）。
        # 同一个 URL 两次结果不同，故 _patch 支持按调用次序取桩。
        ("POST", "/shop/acme/merchant/orders/SO-1/confirm"): (200, {"ok": True, "data": {
            "status": "confirmed", "handoff_ref": "FH-0001"}}),
        # 脚本只在 confirm 之后读一次订单复核状态（confirmed + 已到账）。
        ("GET", "/shop/acme/orders/SO-1"): (200, {"ok": True, "data": {
            "status": "confirmed", "payment_state": "received"}}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is True
    assert [s["ok"] for s in r["steps"]] == [True] * 4


def test_empty_catalog_means_not_opened(monkeypatch):
    """店面关闭 / 无货 → 第 1 步就红，且不继续往下打。"""
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": []}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is False
    assert len(r["steps"]) == 1
    assert "零售渠道" in r["steps"][0]["reason"]


def test_leaked_internal_fields_block_opening(monkeypatch):
    """公开读面带内部口径（entity_id / 成本 / 供应商）即不算开张。"""
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [
            {**PRODUCT, "entity_id": "abc", "base_price": "10"}]}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is False
    assert set(r["steps"][0]["leak"]) == {"entity_id", "base_price"}


def test_order_not_prepaid_blocks(monkeypatch):
    """下单没按预付走（或没返回 payment_state）即不算。"""
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [PRODUCT]}),
        ("POST", "/shop/acme/orders"): (200, {"ok": True, "data": {
            "order_ref": "SO-1", "amount_total": "88", "settlement_mode": "credit"}}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is False
    assert r["steps"][1]["step"] == "2-place-order"


def test_payment_posting_true_blocks(monkeypatch):
    """到账事实若 requires_posting=true（平台落了分录）即不算——钱不该进我们的账。"""
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [PRODUCT]}),
        ("POST", "/shop/acme/orders"): (200, {"ok": True, "data": {
            "order_ref": "SO-1", "amount_total": "88", "currency": "CNY",
            "settlement_mode": "prepaid", "payment_state": "awaiting_payment"}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/payment"): (200, {"ok": True, "data": {
            "received": True, "requires_posting": True}}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is False
    assert r["steps"][2]["step"] == "3-record-payment"


def test_payment_not_received_blocks_fourth_step(monkeypatch):
    """到账没落（payment_state 仍是 awaiting）→ 第 4 步红。"""
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [PRODUCT]}),
        ("POST", "/shop/acme/orders"): (200, {"ok": True, "data": {
            "order_ref": "SO-1", "amount_total": "88", "currency": "CNY",
            "settlement_mode": "prepaid", "payment_state": "awaiting_payment"}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/payment"): (200, {"ok": True, "data": {
            "received": True, "requires_posting": False}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/confirm"): (200, {"ok": True, "data": {
            "status": "confirmed", "handoff_ref": "FH-0001"}}),
        ("GET", "/shop/acme/orders/SO-1"): (200, {"ok": True, "data": {
            "status": "confirmed", "payment_state": "awaiting_payment"}}),
    })
    r = vso.verify(BASE, "acme", MERCHANT_TOKEN)
    assert r["opened"] is False
    assert r["steps"][3]["step"] == "4-enter-fulfillment"


def test_cli_exit_codes(monkeypatch, capsys):
    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": []}),
    })
    # 缺商家令牌 = 判不出（不是「没开张」）：脚本 SystemExit 并说明缺什么。
    with pytest.raises(SystemExit):
        vso.main(["--base", BASE, "--tenant", "acme"])
    assert vso.main(["--base", BASE, "--tenant", "acme",
                     "--merchant-token", MERCHANT_TOKEN]) == 1

    _patch(monkeypatch, {
        ("GET", "/shop/acme/products?limit=5"): (200, {"ok": True, "data": [PRODUCT]}),
        ("POST", "/shop/acme/orders"): (200, {"ok": True, "data": {
            "order_ref": "SO-1", "amount_total": "88", "currency": "CNY",
            "settlement_mode": "prepaid", "payment_state": "awaiting_payment"}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/payment"): (200, {"ok": True, "data": {
            "received": True, "requires_posting": False}}),
        ("POST", "/shop/acme/merchant/orders/SO-1/confirm"): (200, {"ok": True, "data": {
            "status": "confirmed", "handoff_ref": "FH-0001"}}),
        ("GET", "/shop/acme/orders/SO-1"): (200, {"ok": True, "data": {
            "status": "confirmed", "payment_state": "received"}}),
    })
    capsys.readouterr()          # 清掉上一次非 json 调用的输出
    assert vso.main(["--base", BASE, "--tenant", "acme", "--json",
                     "--merchant-token", MERCHANT_TOKEN]) == 0
    assert json.loads(capsys.readouterr().out)["opened"] is True
