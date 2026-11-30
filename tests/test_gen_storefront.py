"""店面产物测试（change establish-ai-native-ecommerce-stack 0.14/0.15）。

判据：
1. 有商品时渲染成卡片，价格与 currency 来自快照（不重算、不四舍五入）；
2. 无商品时如实缺位，**不摆样例商品、不写占位价**；
3. 采集失败（available=false）时把**原因**写进页面，空列表不能冒充「没有商品」；
4. 图片用相对路径（私域/内网部署依赖这一点）；
5. `--check` 在快照变过但没重生成时非零退出。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import gen_storefront as gs  # type: ignore  # noqa: E402

def _snap(products, *, available=True, reason="", title="示例商店", note="",
          api_base="", tenant="acme"):
    return {"schema": "erp-storefront-snapshot/v1", "as_of": "2026-11-24T00:00:00+00:00",
            "tenant": tenant, "api_base": api_base,
            "shop": {"title": title, "note": note},
            "available": available, "products": products, "reason": reason}


def _p(code="SKU-1", title="商品甲", price="99.000000", cur="CNY", images=None):
    return {"productId": code, "title": title, "category": "饮料",
            "images": images or [], "unit_price": price, "currency": cur,
            "price_source": "retail/price-list/v1"}


def test_products_render_as_cards_with_snapshot_price():
    page = gs.render(_snap([_p(), _p("SKU-2", "商品乙", "12.50")],
                           api_base="https://api.example.com"))
    assert page.count('<article class="card"') == 2
    assert "商品甲" in page and "商品乙" in page
    assert "99.000000" in page          # 原样透出，不重算
    assert "12.50" in page
    # 每张卡带一个「加入订单」按钮，把商品编码填进下单表单
    assert page.count('data-add="SKU-1"') == 1
    assert page.count('data-add="SKU-2"') == 1


def test_order_form_only_when_api_base_present():
    """没有接口地址就不出表单——宁可不给入口，也不给点了必然失败的按钮。"""
    with_api = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert 'id="order-form"' in with_api
    assert 'data-api="https://api.example.com"' in with_api

    without = gs.render(_snap([_p()]))       # api_base 缺省为空
    assert 'id="order-form"' not in without
    assert 'data-add=' not in without        # 没有写入口就不出可点按钮


def test_order_form_never_embeds_order_or_buyer_data():
    """表单是空的：下单数据只由买家在浏览器里填，不经快照。

    注意区分「字段名」与「数据」：脚本里出现 `d.order_ref` 是读响应字段，正常；
    出现一个**具体的**订单号 / 手机号才是泄露。
    """
    import re
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    for forbidden in ("PMT-", "13800000000", "bank-ref"):
        assert forbidden not in page, forbidden
    # 允许「订单号形状」出现在脚本里，但不得有具体单号
    assert not re.search(r"SO-[0-9A-F]{10}", page)


def test_empty_catalog_is_honest_not_placeholder():
    page = gs.render(_snap([], reason="该渠道当前没有已上架且有零售价的商品"))
    assert "暂无在售商品" in page
    assert "该渠道当前没有已上架且有零售价的商品" in page
    assert not page.count('<article class="card">')
    # 不能出现样例商品 / 占位价
    assert "示例商品" not in page and "待定" not in page


def test_collector_failure_reason_is_surfaced():
    page = gs.render(_snap([], available=False, reason="店面读面返回 404"))
    assert "暂无在售商品" in page
    assert "店面读面返回 404" in page


def test_images_use_relative_paths():
    page = gs.render(_snap([_p(images=["https://cdn.example/x.png"])]))
    # 快照里给的是绝对 URL 时原样保留（渠道提供），但页面自身不产生绝对引用
    assert 'src="https://cdn.example/x.png"' in page
    assert "http://localhost" not in page and "127.0.0.1" not in page


def test_as_of_is_rendered_from_snapshot():
    page = gs.render(_snap([_p()]))
    assert "数据期 2026-11-24" in page
    assert "手工写的日期" not in page


def test_check_mode_detects_drift(tmp_path):
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps(_snap([_p()]), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "site"
    assert gs.main(["--snapshot", str(snap), "--out", str(out)]) == 0
    assert gs.main(["--snapshot", str(snap), "--out", str(out), "--check"]) == 0
    # 改快照但不重生成 → check 必须红
    snap.write_text(json.dumps(_snap([]), ensure_ascii=False), encoding="utf-8")
    assert gs.main(["--snapshot", str(snap), "--out", str(out), "--check"]) == 1


def test_missing_snapshot_is_undetermined_not_pass(tmp_path):
    assert gs.main(["--snapshot", str(tmp_path / "none.json"),
                    "--out", str(tmp_path / "o"), "--check"]) == 2


def test_no_orders_or_buyer_data_in_snapshot(tmp_path):
    """快照只含公开读面字段：不含订单、买家、到账（页面只带查单动作，不内联订单）。"""
    snap = tmp_path / "s.json"
    snap.write_text(json.dumps(_snap([_p()], api_base="https://api.example.com"),
                               ensure_ascii=False), encoding="utf-8")
    gs.main(["--snapshot", str(snap), "--out", str(tmp_path / "o")])
    blob = (tmp_path / "o" / "index.html").read_text(encoding="utf-8")
    # 表单字段名（shipTo/phone）可出现；不得内联任何具体买家数据/订单号
    for forbidden in ("13800000000", "bank-ref", "PMT-"):
        assert forbidden not in blob, forbidden


def test_payment_instructions_rendered_from_snapshot():
    """付款指引来自租户声明投影；未声明就如实说，不摆账号、不出按钮。"""
    snap = _snap([_p()], api_base="https://api.example.com")
    snap["payment"] = {"available": True, "settlement": "offline_transfer",
                       "payee": "示例银行 6222-0000", "instructions": "转账备注填订单号"}
    page = gs.render(snap)
    assert "示例银行 6222-0000" in page
    assert "转账备注填订单号" in page

    snap["payment"] = {"available": False, "reason": "本店未声明收款方式"}
    page2 = gs.render(snap)
    assert "本店未声明收款方式" in page2
    assert "示例银行" not in page2


def test_order_status_query_only_with_api_base():
    """查单表单只在有接口地址时出现（与下单表单同一判据）。"""
    with_api = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert 'id="status-form"' in with_api
    without = gs.render(_snap([_p()]))
    assert 'id="status-form"' not in without


def _theme_snap(**theme_tokens):
    snap = _snap([_p()], api_base="https://api.example.com")
    snap["profile"] = {"available": True, "shop_title": "装修示例店",
                       "payment": {"available": True, "settlement": "offline_transfer",
                                   "payee": "示例银行"},
                       "theme": {"preset": "market",
                                 "tokens": {"paper": "#f3ecd8", "ink": "#22301f",
                                            "accent": "#2f4a36", "font": "serif",
                                            "density": "comfortable", **theme_tokens}}}
    return snap


def test_theme_preset_drives_page():
    page = gs.render(_theme_snap())
    assert 'class="preset-market"' in page
    assert "--paper:#f3ecd8" in page.replace(" ", "")
    assert "--accent:#2f4a36" in page.replace(" ", "")
    assert "装修示例店" in page            # 店名来自资料读面
    assert "装修未解析" not in page


def test_density_token_changes_spacing():
    page = gs.render(_theme_snap(density="compact"))
    assert "--gap:14px" in page.replace(" ", "")


def test_injection_in_profile_degrades_not_renders():
    snap = _theme_snap(paper="url(javascript:alert(1))")
    page = gs.render(snap)
    assert "url(javascript" not in page
    assert "preset-wholesale" in page and "装修未解析" in page


def test_profile_unavailable_degrades_with_reason():
    snap = _snap([_p()], api_base="https://api.example.com")
    snap["profile"] = {"available": False, "reason": "资料读面返回 503"}
    page = gs.render(snap)
    assert "preset-wholesale" in page
    assert "装修未解析" in page and "503" in page


def test_rejected_tokens_not_rendered():
    snap = _theme_snap()
    snap["profile"]["theme"]["rejected"] = [
        {"key": "paper", "value": "url(x)", "reason": "非法颜色"}]
    page = gs.render(snap)
    assert "url(x)" not in page
    assert "--paper:#f3ecd8" in page.replace(" ", "")


def test_page_has_cart_filter_recent_and_deeplink():
    page = gs.render(_snap([_p(), _p("SKU-2", "商品乙")], api_base="https://api.example.com"))
    for marker in ('id="filter-bar"', 'id="product-grid"', 'id="cart-section"',
                   'id="recent-section"', 'id="status-form"', 'id="copy-link"',
                   'name="referrer"', "URLSearchParams", "storefront-profile"):
        assert marker in page, marker
    assert 'data-category="饮料"' in page       # 过滤/购物车依赖的数据属性
    assert 'data-price=' in page


def test_page_degrades_without_api_base():
    page = gs.render(_snap([_p()]))
    assert 'id="cart-section"' not in page      # 没接口就不给写入口
    assert 'id="order-submit"' not in page
    assert '<noscript>' in page
    assert 'id="product-grid"' in page


def test_theme_follow_script_whitelists_values():
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert "PRESETS" in page and "HEX.test" in page
    assert "setProperty(\"--paper\"" in page


def test_meta_description_and_og():
    page = gs.render(_snap([_p(), _p("SKU-2", "商品乙")], api_base="https://api.example.com"))
    assert '<meta name="description" content="示例商店 · 2 件在售商品' in page
    assert 'property="og:title"' in page and 'property="og:description"' in page
    empty = gs.render(_snap([], reason="该渠道当前没有已上架且有零售价的商品"))
    assert "暂无在售商品" in empty


def test_cart_total_and_preview_listener_present():
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert 'id="cart-total"' in page and "合计约" in page
    assert "shop-theme-preview" in page and "ev.origin !== location.origin" in page


def test_recent_orders_show_status():
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert "recentStatusCache" in page and "fillRecentStatus" in page


def test_footer_links_stores_and_acp():
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert 'href="/shop/all/"' in page
    assert 'rel="alternate" type="application/json" href="/.well-known/acp.json"' in page


def test_collector_note_never_reaches_the_page():
    """采集备注（--note）是内部口径，不是买家该看的店铺副标题。

    2026-11-30 实撞：快照里一句「线上店面公开读面快照（含商品资料）」被渲染成线上
    店面的副标题。生成器不再渲染它，快照也不该再写它——两道都钉住。
    """
    page = gs.render({"shop": {"title": "示例商店", "note": "内部采集口径"},
                       "products": [], "available": True})
    assert "内部采集口径" not in page
    assert '<div class="sub"></div>' in page


# ---- storefront-static-hardening ----

def test_product_jsonld_availability_reflects_stock():
    snap = _snap([{**_p(), "stock": 0}])
    page = gs.render_product(snap, snap["products"][0])
    assert "https://schema.org/OutOfStock" in page
    snap2 = _snap([{**_p(), "stock": 5}])
    page2 = gs.render_product(snap2, snap2["products"][0])
    assert "https://schema.org/InStock" in page2


def test_variant_sold_out_disabled_in_product_select():
    p = {**_p(), "stock": 5, "variants": [
        {"id": "v1", "label": "大杯", "price": "10", "sellable": True, "stock": 0},
        {"id": "v2", "label": "小杯", "price": "8", "sellable": True, "stock": 3}]}
    page = gs.render_product(_snap([p]), p)
    assert 'value="v1" data-price="10" disabled' in page


def test_category_page_itemlist_marks_sold_out_and_has_sort_data():
    items = [{**_p("SKU-1"), "stock": 0}, {**_p("SKU-2", "乙"), "stock": 3}]
    page = gs.render_category(_snap(items), "饮料", items)
    assert "https://schema.org/OutOfStock" in page and "https://schema.org/InStock" in page
    assert "data-sales=" in page and "data-rating=" in page
    assert 'value="sales"' in page and 'value="rating"' in page


def test_rating_missing_avg_does_not_crash():
    p = {**_p(), "rating": {"count": 2}}  # 缺 avg
    page = gs.render_product(_snap([p]), p)   # 不抛 KeyError
    assert 'id="pv-rating"' not in page       # 缺 avg 不渲染评分


def test_invalid_product_id_skipped(tmp_path, capsys):
    snap = tmp_path / "s.json"
    bad = _p("../evil")
    snap.write_text(json.dumps(_snap([bad, _p("OK-1")]), ensure_ascii=False),
                    encoding="utf-8")
    out = tmp_path / "o"
    assert gs.main(["--snapshot", str(snap), "--out", str(out)]) == 0
    assert (out / "p" / "OK-1" / "index.html").is_file()
    assert "跳过非法 productId" in capsys.readouterr().out
    assert not (tmp_path / "evil").exists()


def test_cart_total_groups_by_currency():
    page = gs.render(_snap([_p()], api_base="https://api.example.com"))
    assert "sums[cur]" in page          # 按币种累加，不跨币种
    assert '.join(" + ")' in page


def test_shop_policy_page_renders_with_theme_follow():
    snap = _snap([_p()], api_base="https://api.example.com")
    page = gs.render_shop_page(snap, "shipping", "配送说明", "三天送达")
    assert "配送说明" in page and "三天送达" in page
    assert "PRESETS" in page and "storefront-profile" in page
