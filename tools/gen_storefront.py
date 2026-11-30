#!/usr/bin/env python3
"""店面静态产物生成器（change establish-ai-native-ecommerce-stack 0.14/0.15）。

**零网络、零 npm**：只读 `shared/storefront-snapshot.json`，产出静态 HTML。
为什么不用 Astro：两个既有对外站（fd-erp/site、fd-marketing-web）已经证明
「Python 生成 + 静态托管」这条路在本仓能跑；而本机只有 8 GB，npm 构建会把
swap 顶满（用户明令禁止本地 build）。店面产物只需「展示快照」，不需要框架。

快照由 `tools/collect_storefront_snapshot.py` 从**运行中的 API**拉取：
  ① GET /shop/{tenant}/products（匿名读面，公开安全）；
  ② 不拉订单：订单是买家的，落盘到静态产物里就是泄露。
所以本产物只展示「有什么可卖」，下单走 API（浏览器直接 POST）。

**缺位如实**（0.15）：快照里 `products` 为空、或 `available=false`（采集没跑通）
时，页面展示「暂无在售商品 + 原因」，**MUST NOT** 摆样例商品或占位价。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

FD_ERP = Path(__file__).resolve().parents[1]
ROOT = FD_ERP.parent
# 富文本：本仓**根副本** `tools/richtext.py`（正本在 fd-erp-vertical-templates，
# 逐字节同步；见该文件头的出处行）。不用跨仓 import：生成器在 CI 是单仓 checkout，
# 兄弟仓不在 → import 失败 → 静默退回纯转义 → 同一份快照渲染出不同字节，
# 店面产物漂移闸在 CI 永远红而本地永远绿（2026-11-30 实撞）。
import sys as _sys

_sys.path.insert(0, str(Path(__file__).resolve().parent))
from richtext import render as _rt_render  # noqa: E402

SNAPSHOT = FD_ERP / "shared" / "storefront-snapshot.json"
OUT = FD_ERP / "site" / "shop"

#: 资料读面不可得时的兜底（与 storefront_theme.PRESETS 的 wholesale 同值）；
#: 仅仅为了让页面在任何情况下都能渲染，不是第二份主题配置——正常路径只消费 profile。
FALLBACK_THEME = {"preset": "wholesale",
                  "tokens": {"paper": "#f4efe3", "ink": "#1f1a16",
                             "accent": "#8e2b24", "font": "serif",
                             "density": "comfortable"}}

_HEX_RE = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")
#: 商家可控标识符（租户名/productId）拼进文件路径前的白名单；见 change
#: storefront-static-hardening。不含分隔符与 `..`，故不可能跳出站点目录。
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PRESET_IDS = ("wholesale", "corner-shop", "market")
_FONT_STACKS = {
    "serif": ('"Source Han Serif SC","Noto Serif SC","Songti SC","STSong",'
              '"SimSun",Georgia,serif'),
    "sans": ('system-ui,-apple-system,"Segoe UI","PingFang SC",'
             '"Hiragino Sans GB","Microsoft YaHei",sans-serif'),
    "mono": 'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace',
}
_DENSITIES = ("comfortable", "compact")


def _hex_mix(a: str, b: str, weight: float) -> str:
    """按 weight（a 的占比）混两色；用于从纸/墨派生次级墨色与栏线。"""
    av = [int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    bv = [int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    out = [round(x * weight + y * (1 - weight)) for x, y in zip(av, bv)]
    return "#" + "".join(f"{v:02x}" for v in out)


def _theme_of(snapshot: dict) -> tuple[dict, bool]:
    """取快照里的已解析主题；不可得或形状不对 ⇒ 兜底 + degraded=True。

    这里只核对**形状**（hex/枚举），不重做对比度语义——语义解析在 API。
    兜底而不是报错：页面永远要能打开（spec ecommerce-storefront「主题不可得」）。
    """
    profile = snapshot.get("profile") or {}
    theme = (profile.get("theme") if profile.get("available") else None) or {}
    tokens = dict(theme.get("tokens") or {})
    preset = theme.get("preset")
    ok = (preset in PRESET_IDS
          and _HEX_RE.match(str(tokens.get("paper") or ""))
          and _HEX_RE.match(str(tokens.get("ink") or ""))
          and _HEX_RE.match(str(tokens.get("accent") or ""))
          and tokens.get("font") in _FONT_STACKS
          and tokens.get("density") in _DENSITIES)
    if not ok:
        return dict(FALLBACK_THEME, tokens=dict(FALLBACK_THEME["tokens"])), True
    return {"preset": preset, "tokens": tokens}, False


def _css(theme: dict) -> str:
    t = theme["tokens"]
    paper, ink, accent = t["paper"], t["ink"], t["accent"]
    compact = t["density"] == "compact"
    gap = "14px" if compact else "22px"
    pad = "14px 14px 16px" if compact else "16px 18px 20px"
    fs = "14px" if compact else "14.5px"
    return f"""
:root{{--paper:{paper};--ink:{ink};--ink2:{_hex_mix(ink, paper, .80)};
--ink3:{_hex_mix(ink, paper, .72)};--rule:{_hex_mix(ink, paper, .18)};
--accent:{accent};--gap:{gap};--pad:{pad};--fs:{fs};
--serif:{_FONT_STACKS["serif"]};--sans:{_FONT_STACKS["sans"]};
--mono:{_FONT_STACKS["mono"]};--font-body:{_FONT_STACKS[t["font"]]};}}
*{{box-sizing:border-box;}}
html{{-webkit-text-size-adjust:100%}}
body{{margin:0;background:var(--paper);color:var(--ink);
font:400 16px/1.7 var(--font-body);}}
::selection{{background:var(--accent);color:var(--paper)}}
:focus-visible{{outline:2px solid var(--accent);outline-offset:3px}}
.skip{{position:absolute;left:-9999px}}
.skip:focus{{left:16px;top:12px;z-index:9;background:var(--paper);
padding:8px 12px;border:1px solid var(--ink)}}
.wrap{{max-width:960px;margin:0 auto;padding:32px 20px 64px;}}
header{{border-bottom:1px solid var(--rule);padding-bottom:20px;margin-bottom:28px;}}
h1{{font-size:28px;font-weight:600;margin:0 0 6px;letter-spacing:-.01em;}}
.sub{{color:var(--ink3);font-size:14px;}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));
gap:var(--gap);}}
.card{{border:1px solid var(--rule);border-radius:3px;background:color-mix(in srgb,var(--paper) 55%,#fff);
overflow:hidden;}}
.card .gallery .main{{width:100%;height:170px;object-fit:cover;display:block;
background:color-mix(in srgb,var(--rule) 60%,var(--paper));}}
.card .gallery .ph{{height:170px;background:color-mix(in srgb,var(--rule) 40%,var(--paper));
display:flex;align-items:center;justify-content:center;}}
.card .gallery .ph::after{{content:"暂无图片";color:var(--ink3);font-size:13px;}}
.card .thumbs{{display:flex;gap:6px;padding:6px;overflow-x:auto;}}
.card .thumb{{margin:0;width:44px;height:44px;padding:0;border:1px solid var(--rule);
border-radius:2px;background:none;cursor:pointer;flex:0 0 auto;}}
.card .thumb img{{width:100%;height:100%;object-fit:cover;display:block;border:0;}}
.card .desc{{margin:8px 0 0;color:var(--ink2);font-size:13px;line-height:1.5;}}
.card table.specs{{width:100%;border-collapse:collapse;margin-top:8px;font-size:12px;}}
.card table.specs th{{text-align:left;color:var(--ink3);font-weight:400;padding:3px 8px 3px 0;
white-space:nowrap;vertical-align:top;}}
.card table.specs td{{color:var(--ink2);padding:3px 0;}}
.card .variants{{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;}}
.card .variants .vchip{{margin-top:0;width:auto;font-size:12px;padding:3px 8px;
border:1px solid var(--rule);border-radius:999px;background:none;color:var(--ink2);cursor:pointer;}}
.card .variants .vchip.is-sel{{border-color:var(--accent);color:var(--accent);}}
.card .rating{{display:block;font-size:12px;color:var(--accent);margin-top:2px;}}
.card .fav{{margin-top:6px;width:auto;padding:4px 10px;background:none;color:var(--ink2);border:1px solid var(--rule);font-size:12px;}}
.pdetail .fav{{margin:8px 0;padding:4px 10px;border:1px solid var(--rule);background:none;border-radius:2px;cursor:pointer;font-size:13px;}}
.pdetail .fav.on{{color:var(--accent);border-color:var(--accent);}}
.card .fav.on{{color:var(--accent);border-color:var(--accent);}}
.card .stock{{display:block;font-size:12px;color:var(--ink3);margin-top:4px;}}
.gallery .main{{width:100%;max-height:420px;object-fit:contain;display:block;
background:color-mix(in srgb,var(--rule) 50%,var(--paper));}}
.gallery .ph{{height:240px;background:color-mix(in srgb,var(--rule) 40%,var(--paper));}}
.gallery .thumbs{{display:flex;gap:6px;margin-top:6px;overflow-x:auto;}}
.gallery .thumb{{width:56px;height:56px;padding:0;border:1px solid var(--rule);
background:none;cursor:pointer;flex:0 0 auto;}}
.gallery .thumb img{{width:100%;height:100%;object-fit:cover;display:block;}}
.crumb{{margin:10px 0;font-size:13px;color:var(--ink3);}}
.pdetail{{margin-top:20px;}} .pdetail h2{{font-size:22px;}}
.bundle{{margin:8px 0 0;font-size:13px;color:var(--ink2);}}
.stock{{font-size:13px;color:var(--ink3);margin-top:6px;}}
.announce{{margin:10px 0;padding:8px 12px;background:color-mix(in srgb,var(--accent) 10%,var(--paper));border-left:3px solid var(--accent);font-size:14px;}}
.promo-hint{{margin:10px 0;padding:8px 12px;border:1px solid var(--accent);border-radius:3px;color:var(--accent);font-size:13px;}}
.reviews{{margin-top:24px;border-top:1px solid var(--rule);padding-top:12px;}}
.review{{padding:8px 0;border-bottom:1px solid var(--rule);font-size:13px;}}
.review .rev-h{{margin:0 0 2px;color:var(--accent);}}
.reviews textarea,.reviews input{{width:100%;}}
.timeline{{margin:8px 0;padding-left:18px;font-size:13px;color:var(--ink2);}}
.review .rev-reply{{color:var(--ink2);background:color-mix(in srgb,var(--rule) 20%,var(--paper));padding:4px 8px;border-radius:2px;}}
.qa{{margin-top:24px;border-top:1px solid var(--rule);padding-top:12px;}}
.qa-item{{padding:8px 0;border-bottom:1px solid var(--rule);}}
.qa-q{{margin:0 0 2px;font-weight:600;}}
.qa-a{{margin:0;color:var(--ink2);}}
.review .rev-img{{max-width:160px;max-height:160px;display:block;margin-top:6px;border:1px solid var(--rule);}}
.related-grid li.soldout a{{opacity:.55;}}
.related-grid .so{{display:inline-block;margin:0 8px 8px;font-size:12px;color:var(--accent);}}
.catnav{{margin-top:8px;font-size:13px;color:var(--ink3);}}
.catnav a{{margin-right:10px;color:var(--accent);}}
.related-grid{{list-style:none;margin:12px 0 0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px;}}
.related-grid li a{{display:block;text-decoration:none;color:inherit;border:1px solid var(--rule);border-radius:3px;overflow:hidden;}}
.related-grid img,.related-grid .ph{{width:100%;height:90px;object-fit:cover;display:block;background:color-mix(in srgb,var(--rule) 40%,var(--paper));}}
.related-grid .rt{{display:block;padding:6px 8px 0;font-size:13px;}}
.related-grid .rp{{display:block;padding:2px 8px 8px;font-size:12px;color:var(--accent);}}
.related{{margin-top:28px;border-top:1px solid var(--rule);padding-top:14px;}}
.related h2{{font-size:17px;margin:0 0 10px;}}
.related ul{{list-style:none;margin:0;padding:0;display:grid;
grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px;}}
.related li a{{display:block;text-decoration:none;color:inherit;
border:1px solid var(--rule);border-radius:3px;overflow:hidden;}}
.related li img,.related li .ph{{width:100%;height:90px;object-fit:cover;display:block;
background:color-mix(in srgb,var(--rule) 40%,var(--paper));}}
.related .rt{{display:block;padding:6px 8px 0;font-size:13px;}}
.related .rp{{display:block;padding:2px 8px 8px;font-size:12px;color:var(--accent);}}
.card .body{{padding:var(--pad);}}
.card h2{{font-size:16px;font-weight:600;margin:0 0 4px;}}
.card .cat{{display:block;color:var(--ink3);font-size:12px;letter-spacing:.08em;}}
.price{{margin-top:10px;font-family:var(--mono);font-size:18px;color:var(--accent);
font-variant-numeric:tabular-nums lining-nums;}}
.price small{{font-size:12px;color:var(--ink3);margin-left:6px;}}
.card button{{margin-top:12px;width:100%;padding:9px 12px;
border:1px solid var(--accent);border-radius:2px;background:var(--accent);
color:var(--paper);font:inherit;font-size:14px;cursor:pointer;}}
.card button:hover{{filter:brightness(1.08)}}
.card button:disabled{{opacity:.5;cursor:default;}}
.order{{border:1px solid var(--rule);border-radius:3px;
background:color-mix(in srgb,var(--paper) 55%,#fff);padding:20px;margin-top:28px;}}
.order h2{{font-size:18px;margin:0 0 4px;}}
.order .hint{{color:var(--ink3);font-size:13px;margin-bottom:14px;}}
.order label{{display:block;margin:10px 0 4px;font-size:13px;color:var(--ink2);}}
.order input{{width:100%;padding:8px 10px;border:1px solid var(--rule);
border-radius:2px;font:inherit;font-size:var(--fs);background:var(--paper);
color:var(--ink);}}
.order .row{{display:grid;grid-template-columns:1fr 1fr;gap:12px;}}
.order button{{margin-top:16px;padding:10px 18px;border:1px solid var(--accent);
border-radius:2px;background:var(--accent);color:var(--paper);font:inherit;
cursor:pointer;}}
#order-result,#status-result{{margin-top:16px;font-size:14px;white-space:pre-wrap;}}
.err{{color:#8e2b24;}}
.ok{{color:var(--ink2);}}
.empty{{border:1px dashed var(--rule);border-radius:3px;padding:40px 20px;
text-align:center;color:var(--ink3);}}
.empty strong{{display:block;color:var(--ink);font-size:18px;margin-bottom:8px;}}
.note{{margin-top:28px;font-size:12.5px;color:var(--ink3);
border-top:1px solid var(--rule);padding-top:14px;}}
.sr-only{{position:absolute;left:-9999px}}
.tools{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:16px;}}
.tools input[type="search"]{{flex:1 1 240px;padding:8px 10px;border:1px solid var(--rule);
border-radius:2px;font:inherit;font-size:var(--fs);background:color-mix(in srgb,var(--paper) 60%,#fff);color:var(--ink);}}
.chips{{display:flex;flex-wrap:wrap;gap:6px;}}
.chip{{padding:4px 10px;border:1px solid var(--rule);border-radius:999px;
background:transparent;color:var(--ink2);font:inherit;font-size:13px;cursor:pointer;}}
.chip.is-on{{border-color:var(--accent);color:var(--accent);}}
.linklike{{background:none;border:0;padding:0;color:var(--accent);font:inherit;
font-size:13px;cursor:pointer;text-decoration:underline;text-underline-offset:3px;}}
.cart-lines,.recent-list{{list-style:none;margin:8px 0 14px;padding:0;}}
.cart-line{{display:grid;grid-template-columns:1fr 72px auto auto;gap:10px;align-items:center;
padding:8px 0;border-bottom:1px solid var(--rule);font-size:14px;}}
.cart-line input{{width:64px;padding:4px 6px;border:1px solid var(--rule);border-radius:2px;
font:inherit;background:var(--paper);color:var(--ink);}}
.cart-price{{font-family:var(--mono);font-variant-numeric:tabular-nums lining-nums;color:var(--ink2);}}
.recent-list li{{padding:4px 0;}}
details.direct{{margin-top:14px;border-top:1px dashed var(--rule);padding-top:10px;}}
details.direct summary{{cursor:pointer;font-size:13px;color:var(--ink2);}}
table.olines{{width:100%;border-collapse:collapse;margin-top:10px;font-size:13px;}}
table.olines th,table.olines td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--rule);}}
table.olines th{{font-weight:600;color:var(--ink2);}}
table.olines td:nth-child(2){{text-align:right;font-variant-numeric:tabular-nums;}}
table.olines td:nth-child(3),table.olines td:nth-child(4){{text-align:right;
font-family:var(--mono);font-variant-numeric:tabular-nums lining-nums;}}
[hidden]{{display:none!important}}
@media (max-width:520px){{.order .row{{grid-template-columns:1fr}}}}
@media (prefers-reduced-motion:reduce){{*{{transition:none!important;
animation:none!important}}}}
/* ---- 预设世界：同一骨架，不同店脸 ---- */
body.preset-wholesale .grid{{grid-template-columns:1fr;gap:0;border-top:1px solid var(--ink);}}
body.preset-wholesale .card{{display:grid;grid-template-columns:1fr auto;
border:0;border-bottom:1px solid var(--rule);border-radius:0;background:none;
padding:14px 4px;align-items:center;}}
body.preset-wholesale .card .body{{display:contents;}}
body.preset-wholesale .card h2{{grid-column:1;}}
body.preset-wholesale .card .cat{{grid-column:1;grid-row:2;}}
body.preset-wholesale .price{{grid-column:2;grid-row:1;margin:0;
font-size:22px;text-align:right;}}
body.preset-wholesale .card button{{grid-column:2;grid-row:2;width:auto;
margin:6px 0 0;padding:4px 10px;font-size:13px;background:transparent;
color:var(--accent);border:1px solid var(--accent);}}
body.preset-corner-shop .card{{border:1px solid var(--rule);border-radius:6px;
box-shadow:0 1px 0 var(--rule);}}
body.preset-corner-shop .price{{display:inline-block;background:var(--accent);
color:var(--paper);padding:2px 10px;border-radius:999px;font-size:16px;}}
body.preset-corner-shop .price small{{color:var(--paper);}}
body.preset-market .card{{border-top:6px solid var(--accent);border-radius:2px;}}
body.preset-market .card h2{{font-family:var(--serif);font-size:19px;}}
body.preset-market .price{{font-family:var(--serif);font-size:30px;letter-spacing:-.01em;}}
body.preset-market .cat{{text-transform:uppercase;}}
"""



def _products_section(products: list[dict], api_base: str) -> str:
    """商品区：过滤条 + 类目标签 + 卡片（数据属性供页面过滤与购物车用）。"""
    chips: list[str] = []
    seen: set[str] = set()
    for p in products:
        cat = str(p.get("category") or "").strip()
        if cat and cat not in seen:
            seen.add(cat)
            chips.append(f'<button type="button" class="chip" data-cat="{_esc(cat)}">'
                         f'{_esc(cat)}</button>')
    out = [
        '<div class="tools" id="filter-bar">',
        '<label class="sr-only" for="filter-q">搜索商品</label>',
        '<input id="filter-q" type="search" placeholder="搜索商品名或类目" '
        'autocomplete="off">',
        '<div class="chips"><button type="button" class="chip is-on" '
        'data-cat="">全部</button>'
        '<button type="button" class="chip" id="fav-filter">我的收藏</button>'
        + "".join(chips) + "</div>",
        '<p class="catnav">类目页：' + "".join(
            f'<a href="c/{_cat_slug(cat)}/">{_esc(cat)}</a>'
            for cat in sorted(seen)) + "</p>",
        '<label class="sr-only" for="sort-select">排序</label>',
        '<select id="sort-select" aria-label="排序">'
        '<option value="">默认顺序</option>'
        '<option value="price_asc">价格从低到高</option>'
        '<option value="price_desc">价格从高到低</option>'
        '<option value="title">按名称</option>'
        '<option value="sales">销量优先</option>'
        '<option value="rating">评分优先</option></select>',
        "</div>",
        '<div class="grid" id="product-grid">',
    ]
    for p in products:
        images = [str(u) for u in (p.get("images") or []) if u]
        code = _esc(p.get("productId"))
        rating_attr = (p.get("rating") or {}).get("avg")
        sales_attr = p.get("sales")
        out.append(
            f'<article class="card" data-product="{code}" '
            f'data-sellable="1" '
            f'data-name="{_esc(p.get("title"))}" data-category="{_esc(p.get("category"))}" '
            f'data-price="{_esc(p.get("unit_price"))}" '
            f'data-currency="{_esc(p.get("currency"))}"'
            + (f' data-stock="{_esc(p.get("stock"))}"' if p.get("stock") is not None else "")
            + (f' data-rating="{_esc(rating_attr)}"' if rating_attr is not None else "")
            + (f' data-sales="{_esc(sales_attr)}"' if sales_attr is not None else "")
            + '>')
        # 相册：主图 + 缩略图；无图用占位块（不破图、不破版）
        if images:
            thumbs = "".join(
                f'<button type="button" class="thumb" data-src="{_esc(u)}" '
                f'aria-label="查看第 {i + 1} 张图">'
                f'<img src="{_esc(u)}" alt="" loading="lazy"></button>'
                for i, u in enumerate(images[:6]))
            out.append('<div class="gallery">'
                       f'<img class="main" src="{_esc(images[0])}" '
                       f'alt="{_esc(p.get("title"))}" loading="lazy">'
                       + (f'<div class="thumbs">{thumbs}</div>' if len(images) > 1 else "")
                       + '</div>')
        else:
            out.append('<div class="gallery"><div class="ph" aria-hidden="true"></div></div>')
        desc_html = str(p.get("description_html") or "").strip() \
            or _rt_render(p.get("description") or "")
        specs = p.get("specs") or {}
        variants = p.get("variants") or []
        out.append(f'<div class="body"><h2><a href="p/{code}/">'
                   f'{_esc(p.get("title"))}</a></h2>'
                   f'<span class="cat">{_esc(p.get("category"))}</span>'
                   + _rating_text(p.get("rating")))
        if desc_html:
            out.append(f'<div class="desc">{desc_html}</div>')
        if isinstance(specs, dict) and specs:
            rows = "".join(f'<tr><th scope="row">{_esc(k)}</th>'
                           f'<td>{_esc(v)}</td></tr>' for k, v in specs.items())
            out.append(f'<table class="specs"><tbody>{rows}</tbody></table>')
        if variants:
            chips = "".join(
                f'<button type="button" class="vchip" '
                f'data-product="{code}" data-variant="{_esc(v.get("id"))}" '
                f'data-vprice="{_esc(v.get("price"))}" '
                f'data-vlabel="{_esc(v.get("label"))}"'
                + (' disabled' if _sold_out(stock=v.get("stock"), sellable=v.get("sellable")) else '')
                + f'>{_esc(v.get("label"))}'
                + (f' · {_esc(v.get("price"))}' if v.get("price") else "")
                + (' · 售罄' if _sold_out(stock=v.get("stock"), sellable=v.get("sellable")) else '')
                + '</button>' for v in variants if isinstance(v, dict))
            out.append(f'<div class="variants" aria-label="可选规格">{chips}</div>')
        pstock = p.get("stock")
        out.append(f'<div class="price">{_esc(p.get("unit_price"))}'
                   f'<small>{_esc(p.get("currency"))}</small></div>'
                   + (f'<span class="stock" data-stock>库存 {pstock}</span>'
                      if pstock is not None else '')
                   + (f'<button type="button" data-add="{code}"'
                      + (' disabled>售罄</button>' if _sold_out(stock=pstock)
                         else '>加入</button>')
                      if api_base else '')
                   + f'<button type="button" class="fav" data-fav="{code}">收藏</button>'
                   + '</div>')
        out.append("</article>")
    out.append("</div>")
    out.append('<p class="empty" id="filter-empty" hidden>无匹配商品。'
               '<button type="button" id="filter-clear" class="linklike">清除筛选</button></p>')
    return "\n".join(out)


def _cart_section() -> str:
    """购物车：只在本机保存商品标识与数量，收货信息永不落本地。"""
    return """
<section class="order js-only" id="cart-section">
  <h2>购物车</h2>
  <p class="hint">购物车只在本机浏览器保存商品与数量；收货信息只在提交时发给本店。</p>
  <ul class="cart-lines" id="cart-lines"></ul>
  <p class="hint" id="cart-empty">购物车是空的——在上方商品中「加入」，或使用下面的单行直填。</p>
  <p class="hint" id="cart-total" hidden></p>
  <button type="button" id="cart-clear" class="linklike" hidden>清空购物车</button>
</section>
"""


def _order_form() -> str:
    """下单表单（支持购物车多行；保留单行直填作为降级）。

    页面是静态产物，只带接口地址；收货信息只经浏览器直接 POST 给 API。
    """
    return """
<form class="order js-only" id="order-form">
  <h2>下单</h2>
  <div class="hint">预付单：钱进本店自有账户，平台不经手资金。金额以下单结果为准。</div>
  <div class="row">
    <div><label for="ship-name">收货人</label><input id="ship-name" name="name" required></div>
    <div><label for="ship-phone">联系电话</label><input id="ship-phone" name="phone" required></div>
  </div>
  <label for="ship-address">收货地址</label><input id="ship-address" name="address">
  <button type="button" id="clear-ship" class="linklike">清除本机收货信息</button>
  <label for="coupon-code">优惠码（可选）</label><input id="coupon-code" name="coupon"
    placeholder="输入优惠码，下单时校验" autocomplete="off">
  <details class="direct">
    <summary>单行直填（购物车为空时使用）</summary>
    <div class="row">
      <div><label for="line-code">商品编码</label><input id="line-code" name="code"></div>
      <div><label for="line-qty">数量</label><input id="line-qty" name="qty" type="number"
        min="1" max="999" value="1"></div>
    </div>
  </details>
  <button type="submit" id="order-submit">提交订单</button>
  <div id="order-result" role="status" aria-live="polite"></div>
  <button type="button" id="copy-link" class="linklike" hidden>复制查单链接</button>
</form>
"""


def _buyer_tools(payment: dict) -> str:
    """付款指引 + 最近订单 + 凭单号查状态（含深链）。"""
    if payment.get("available"):
        pay = (f'<p>收款方式：{_esc(payment.get("settlement"))}</p>'
               f'<p>收款去向：{_esc(payment.get("payee"))}</p>'
               + (f'<p class="payqr"><img src="{_esc(payment.get("qr_url"))}" '
                  f'alt="收款码" width="180" height="180" loading="lazy"></p>'
                  if payment.get("qr_url") else "")
               + f'<p class="hint">{_esc(payment.get("instructions") or "")}</p>')
    else:
        pay = ('<p class="hint">本店尚未声明收款方式，暂无法付款：'
               f'{_esc(payment.get("reason") or "未声明")}</p>')
    return """
<section class="order" id="payment">
  <h2>付款</h2>
""" + pay + """
</section>
<section class="order js-only" id="recent-section" hidden>
  <h2>最近订单</h2>
  <p class="hint">只在本机保存订单号，便于回访查询。</p>
  <ul class="recent-list" id="recent-list"></ul>
  <button type="button" id="recent-clear" class="linklike">清除本地记录</button>
</section>
<form class="order js-only" id="lookup-form">
  <h2>找回我的订单</h2>
  <div class="hint">输入下单时的手机号与收货人姓名，查回近 90 天订单（不显示地址）。</div>
  <div class="row">
    <div><label for="lk-phone">手机号</label><input id="lk-phone" autocomplete="off"></div>
    <div><label for="lk-name">收货人</label><input id="lk-name" autocomplete="off"></div>
  </div>
  <button type="submit" id="lk-submit">找回</button>
  <div id="lk-result" role="status" aria-live="polite"></div>
</form>
<form class="order js-only" id="status-form">
  <h2>查询订单</h2>
  <div class="hint">输入下单时得到的订单号，查看到账与履约状态。</div>
  <label for="status-ref">订单号</label><input id="status-ref" name="ref"
    autocomplete="off" required>
  <button type="submit" id="status-submit">查询</button>
  <div id="status-result" role="status" aria-live="polite"></div>
</form>
"""


def _page_script() -> str:
    """页面全部交互：主题跟随、过滤、购物车、下单、最近订单、深链、查单。

    安全口径：本地存储与 URL 一律当作不可信——先按形状校验再写 DOM（textContent），
    主题令牌只经 setProperty 写入，从不拼接样式表文本。
    """
    return r"""
<script>
(function () {
  var API = (document.body.dataset.api || "").replace(/\/+$/, "");
  var tenant = document.body.dataset.tenant || "";
  var $ = function (id) { return document.getElementById(id); };
  var REF_RE = /^SO-[0-9A-F]{10}$/;
  var QTY_MAX = 999;

  // ---- 转化事件（无 cookie：仅短期随机会话号，用于漏斗去重）----
  function newSession() {
    try { if (window.crypto && crypto.randomUUID) return crypto.randomUUID(); } catch (e) {}
    return "s-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }
  var SESSION = newSession();
  var SRC = "direct";
  try {
    if (document.referrer) {
      var rh = new URL(document.referrer).host;
      if (rh && rh !== location.host) SRC = rh.replace(/^www\./, "");
    }
  } catch (e) {}
  function track(kind, extra) {
    if (!API || !tenant) return;
    try {
      var body = { kind: kind, session: SESSION, src: SRC };
      if (extra && extra.productId) body.productId = extra.productId;
      if (extra && extra.orderRef) body.orderRef = extra.orderRef;
      fetch(API + "/shop/" + encodeURIComponent(tenant) + "/events", {
        method: "POST", keepalive: true,
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body)
      }).catch(function () {});
    } catch (e) {}
  }
  track("page_view");

  function storeKey(kind) { return "shop:" + tenant + ":" + kind + ":v1"; }
  function readStore(kind) {
    try {
      var raw = localStorage.getItem(storeKey(kind));
      var val = raw ? JSON.parse(raw) : null;
      return val;
    } catch (e) { return null; }
  }
  function writeStore(kind, val) {
    try { localStorage.setItem(storeKey(kind), JSON.stringify(val)); return true; }
    catch (e) { return false; }
  }

  // ---- 商品数据（只来自静态快照）----
  var cards = [].slice.call(document.querySelectorAll("#product-grid .card"));
  var catalog = {};
  cards.forEach(function (c) {
    var base = {
      name: c.dataset.name || c.dataset.product,
      category: c.dataset.category || "",
      price: c.dataset.price || "",
      currency: c.dataset.currency || "",
      soldOut: c.dataset.stock === "0",
      variants: {}
    };
    [].slice.call(c.querySelectorAll(".vchip")).forEach(function (v) {
      base.variants[v.dataset.variant] = {
        label: v.dataset.vlabel || v.dataset.variant,
        price: v.dataset.vprice || ""
      };
    });
    catalog[c.dataset.product] = base;
  });
  // ---- 收藏（本机，不涉及账号）----
  var favs = readStore("favs");
  if (!Array.isArray(favs)) favs = [];
  var favOnly = false;
  function isFav(id) { return favs.indexOf(id) !== -1; }
  function syncFavButtons() {
    [].slice.call(document.querySelectorAll("[data-fav]")).forEach(function (b) {
      var on = isFav(b.getAttribute("data-fav"));
      b.classList.toggle("on", on);
      b.textContent = on ? "已收藏" : "收藏";
    });
  }
  [].slice.call(document.querySelectorAll("[data-fav]")).forEach(function (b) {
    b.addEventListener("click", function (ev) {
      ev.stopPropagation();
      var id = b.getAttribute("data-fav");
      var i = favs.indexOf(id);
      if (i === -1) favs.push(id); else favs.splice(i, 1);
      writeStore("favs", favs); syncFavButtons(); applyFilter();
    });
  });
  var favChip = $("fav-filter");
  if (favChip) favChip.addEventListener("click", function () {
    favOnly = !favOnly; favChip.classList.toggle("is-on", favOnly); applyFilter();
  });
  var selectedVariant = {};   // productId → variantId（无则基础款）
  function lineKey(id, vid) { return vid ? id + "::" + vid : id; }
  function linePrice(id, vid) {
    var it = catalog[id];
    if (!it) return "";
    if (vid && it.variants[vid] && it.variants[vid].price) return it.variants[vid].price;
    return it.price;
  }
  function lineName(id, vid) {
    var it = catalog[id];
    if (!it) return id;
    if (vid && it.variants[vid]) return it.name + " · " + it.variants[vid].label;
    return it.name;
  }

  // ---- 过滤 ----
  var q = $("filter-q"), chips = [].slice.call(document.querySelectorAll(".chip"));
  var emptyNote = $("filter-empty");
  var activeCat = "";
  function applyFilter() {
    var needle = (q ? q.value : "").trim().toLowerCase();
    var shown = 0;
    cards.forEach(function (c) {
      var okCat = !activeCat || c.dataset.category === activeCat;
      var okFav = !favOnly || isFav(c.dataset.product);
      var hay = ((c.dataset.name || "") + " " + (c.dataset.category || "")).toLowerCase();
      var ok = okCat && okFav && (!needle || hay.indexOf(needle) !== -1);
      c.hidden = !ok;
      if (ok) shown += 1;
    });
    if (emptyNote) emptyNote.hidden = shown !== 0 || cards.length === 0;
  }
  if (q) q.addEventListener("input", applyFilter);
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      activeCat = chip.dataset.cat || "";
      chips.forEach(function (c) { c.classList.toggle("is-on", c === chip); });
      applyFilter();
    });
  });
  var filterClear = $("filter-clear");
  if (filterClear) filterClear.addEventListener("click", function () {
    if (q) q.value = ""; activeCat = "";
    chips.forEach(function (c) { c.classList.toggle("is-on", !c.dataset.cat); });
    applyFilter();
  });

  // 排序：对同一可售集合重排（与读面 sort 同口径），不改价格/集合
  var sortSel = $("sort-select");
  if (sortSel) sortSel.addEventListener("change", function () {
    var grid = $("product-grid");
    if (!grid) return;
    var mode = sortSel.value;
    var list = cards.slice();
    if (mode === "price_asc") list.sort(function (a, b) { return parseFloat(a.dataset.price) - parseFloat(b.dataset.price); });
    else if (mode === "price_desc") list.sort(function (a, b) { return parseFloat(b.dataset.price) - parseFloat(a.dataset.price); });
    else if (mode === "title") list.sort(function (a, b) { return String(a.dataset.name).localeCompare(String(b.dataset.name), "zh"); });
    else if (mode === "sales") list.sort(function (a, b) { return (parseFloat(b.dataset.sales) || 0) - (parseFloat(a.dataset.sales) || 0); });
    else if (mode === "rating") list.sort(function (a, b) {
      var ra = a.dataset.rating, rb = b.dataset.rating;   // 无评价在后
      if (ra == null) return rb == null ? 0 : 1;
      if (rb == null) return -1;
      return parseFloat(rb) - parseFloat(ra);
    });
    list.forEach(function (c) { grid.appendChild(c); });
    applyFilter();
  });

  // 本机收货信息（复购预填；只存本机）
  (function () {
    var ship = readStore("shipto");
    if (!ship || typeof ship !== "object") return;
    [["ship-name", ship.name], ["ship-phone", ship.phone], ["ship-address", ship.address]]
      .forEach(function (kv) { var el = $(kv[0]); if (el && !el.value) el.value = kv[1] || ""; });
  })();
  var clearShip = $("clear-ship");
  if (clearShip) clearShip.addEventListener("click", function () {
    try { localStorage.removeItem(storeKey("shipto")); } catch (e) {}
    ["ship-name", "ship-phone", "ship-address"].forEach(function (id) { var el = $(id); if (el) el.value = ""; });
  });
  // ---- 购物车（商品 + 变体 + 数量；收货信息永不落本地）----
  var cart = readStore("cart");
  if (!Array.isArray(cart)) cart = [];
  cart = cart.map(function (l) {
    if (!l) return null;
    var id = l.id || l.productId || "";
    var vid = l.vid || l.variantId || "";
    return { id: id, vid: vid, qty: l.qty };
  }).filter(function (l) {
    return l && catalog[l.id] && typeof l.qty === "number" && l.qty >= 1 && l.qty <= QTY_MAX;
  });
  var cartList = $("cart-lines"), cartEmpty = $("cart-empty"), cartClear = $("cart-clear");
  var cartTotal = $("cart-total");
  function persistCart() { writeStore("cart", cart); }
  function renderCart() {
    if (!cartList) return;
    cartList.textContent = "";
    cart.forEach(function (line) {
      var item = catalog[line.id];
      var li = document.createElement("li");
      li.className = "cart-line";
      var name = document.createElement("span");
      name.className = "cart-name";
      name.textContent = lineName(line.id, line.vid);
      var qty = document.createElement("input");
      qty.type = "number"; qty.min = "1"; qty.max = String(QTY_MAX);
      qty.value = String(line.qty);
      qty.setAttribute("aria-label", lineName(line.id, line.vid) + " 数量");
      qty.addEventListener("change", function () {
        var v = parseInt(qty.value, 10);
        if (!v || v < 1) v = 1;
        if (v > QTY_MAX) v = QTY_MAX;
        line.qty = v; persistCart(); renderCart();
      });
      var price = document.createElement("span");
      price.className = "cart-price";
      price.textContent = linePrice(line.id, line.vid) + " " + (item.currency || "");
      var del = document.createElement("button");
      del.type = "button"; del.className = "linklike"; del.textContent = "删除";
      del.addEventListener("click", function () {
        cart = cart.filter(function (l) { return l !== line; });
        persistCart(); renderCart();
      });
      li.appendChild(name); li.appendChild(qty); li.appendChild(price); li.appendChild(del);
      cartList.appendChild(li);
    });
    if (cartEmpty) cartEmpty.hidden = cart.length !== 0;
    if (cartClear) cartClear.hidden = cart.length === 0;
    if (cartTotal) {
      if (!cart.length) { cartTotal.hidden = true; cartTotal.textContent = ""; }
      else {
        // 按币种分列：不同币种不可相加，也绝不拿最后一行的币种标注混合合计。
        var sums = {}, order = [];
        cart.forEach(function (l) {
          var it = catalog[l.id];
          var cur = (it && it.currency) || "";
          if (!(cur in sums)) { sums[cur] = 0; order.push(cur); }
          sums[cur] += (parseFloat(linePrice(l.id, l.vid)) || 0) * l.qty;
        });
        cartTotal.hidden = false;
        cartTotal.textContent = "合计约 " + order.map(function (cur) {
          return (Math.round(sums[cur] * 100) / 100) + " " + cur;
        }).join(" + ") + "（金额以下单结果为准）";
      }
    }
  }
  function addToCart(id, vid) {
    if (!catalog[id]) return;
    vid = vid || "";
    var hit = cart.filter(function (l) { return l.id === id && l.vid === vid; })[0];
    if (hit) { hit.qty = Math.min(QTY_MAX, hit.qty + 1); }
    else { cart.push({ id: id, vid: vid, qty: 1 }); }
    persistCart(); renderCart();
    track("cart_add", { productId: id });
  }
  // 相册缩略图：点缩略图换主图（纯前端，无网络）
  [].slice.call(document.querySelectorAll(".card .thumbs")).forEach(function (box) {
    var main = box.closest(".gallery").querySelector(".main");
    [].slice.call(box.querySelectorAll(".thumb")).forEach(function (b) {
      b.addEventListener("click", function () {
        if (main) main.src = b.getAttribute("data-src");
      });
    });
  });
  // 变体选择：同卡内单选；重建后也复用此绑定
  function bindChip(v) {
    if (v.dataset.bound) return;
    v.dataset.bound = "1";
    v.addEventListener("click", function () {
      var pid = v.dataset.product, vid = v.dataset.variant || "";
      var cur = selectedVariant[pid];
      selectedVariant[pid] = (cur === vid) ? "" : vid;   // 再点取消，回基础款
      var card = v.closest(".card");
      [].slice.call(card.querySelectorAll(".vchip")).forEach(function (x) {
        x.classList.toggle("is-sel", x.dataset.variant === selectedVariant[pid]);
      });
      var priceEl = card.querySelector(".price");
      if (priceEl && priceEl.firstChild) {
        priceEl.firstChild.nodeValue = linePrice(pid, selectedVariant[pid]);
      }
    });
  }
  function bindVariantChips(root) {
    [].slice.call(root.querySelectorAll(".vchip")).forEach(bindChip);
  }
  bindVariantChips(document);
  // 商品查看：点卡片即记一次（无 cookie，仅本会话）
  [].slice.call(document.querySelectorAll("#product-grid .card")).forEach(function (c) {
    c.addEventListener("click", function () {
      track("product_view", { productId: c.dataset.product });
    });
  });
  [].slice.call(document.querySelectorAll("[data-add]")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      var id = btn.getAttribute("data-add");
      addToCart(id, selectedVariant[id] || "");
    });
  });
  if (cartClear) cartClear.addEventListener("click", function () {
    cart = []; persistCart(); renderCart();
  });

  // ---- 最近订单（只存单号与时间，按店隔离靠 storeKey）----
  var RECENT_MAX = 5;
  var recent = readStore("orders");
  if (!Array.isArray(recent)) recent = [];
  recent = recent.filter(function (r) {
    return r && REF_RE.test(String(r.order_ref || ""));
  }).slice(0, RECENT_MAX);
  var recentSection = $("recent-section"), recentList = $("recent-list");
  var recentStatusCache = {};
  function fillRecentStatus(ref, el) {
    if (recentStatusCache[ref]) { el.textContent = recentStatusCache[ref]; return; }
    el.textContent = "查询中…";
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/" + encodeURIComponent(ref))
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (body) {
        if (!body || !body.ok) { el.textContent = "未找到"; return; }
        var d = body.data;
        var text = (d.status === "cancelled" ? "已取消"
          : (d.payment_state === "received" ? "已到账" : "待付款") +
            (d.status === "confirmed" ? " · 已确认" : " · 待确认")) +
          " · " + d.amount_total + " " + d.currency;
        recentStatusCache[ref] = text;
        el.textContent = text;
      }).catch(function () { el.textContent = "查询失败"; });
  }
  function renderRecent() {
    if (!recentList || !recentSection) return;
    recentList.textContent = "";
    recent.forEach(function (r) {
      var li = document.createElement("li");
      var btn = document.createElement("button");
      btn.type = "button"; btn.className = "linklike";
      btn.textContent = r.order_ref;
      btn.addEventListener("click", function () { queryOrder(r.order_ref); });
      var st = document.createElement("span");
      st.className = "hint";
      st.style.marginLeft = "10px";
      fillRecentStatus(r.order_ref, st);
      li.appendChild(btn); li.appendChild(st);
      recentList.appendChild(li);
    });
    recentSection.hidden = recent.length === 0;
  }
  function rememberOrder(ref) {
    recent = [{ order_ref: ref, at: new Date().toISOString() }].concat(
      recent.filter(function (r) { return r.order_ref !== ref; })).slice(0, RECENT_MAX);
    writeStore("orders", recent); renderRecent();
  }
  var recentClear = $("recent-clear");
  if (recentClear) recentClear.addEventListener("click", function () {
    recent = []; writeStore("orders", recent); renderRecent();
  });

  // ---- 查单（含深链）----
  function queryOrder(ref) {
    var input = $("status-ref"), out = $("status-result");
    if (!input || !out) return;
    input.value = ref;
    if (!REF_RE.test(ref)) { out.className = "err"; out.textContent = "订单号格式不正确。"; return; }
    if (!API || !tenant) { out.className = "err"; out.textContent = "本页未配置店面接口地址。"; return; }
    out.className = ""; out.textContent = "查询中…";
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/" + encodeURIComponent(ref))
      .then(function (res) { return res.json().then(function (b) { return [res, b]; }); })
      .then(function (pair) {
        var res = pair[0], body = pair[1];
        if (!res.ok || !body.ok) {
          var err = (body && body.error) || {};
          out.className = "err"; out.textContent = "未找到：" + (err.message || res.status);
          return;
        }
        var d = body.data;
        out.className = "ok";
        out.textContent = "";
        var head = document.createElement("p");
        head.textContent = "订单 " + d.order_ref + "：" +
          (d.status === "cancelled" ? "已取消"
            : (d.payment_state === "received" ? "已到账" : "待付款") +
              (d.status === "confirmed" ? "，已确认履约" : "，待商家确认")) +
          "；金额 " + d.amount_total + " " + d.currency +
          (d.refunded_total && d.refunded_total !== "0"
            ? "；已退款 " + d.refunded_total + " " + d.currency +
              (d.refund_state === "refunded" ? "（全额）" : "（部分）") : "");
        out.appendChild(head);
        if (d.tracking_events && d.tracking_events.length) {
          var ttl = document.createElement("p"); ttl.className = "hint";
          ttl.textContent = "物流轨迹"; out.appendChild(ttl);
          var tul = document.createElement("ul"); tul.className = "timeline";
          d.tracking_events.forEach(function (ev) {
            var li = document.createElement("li");
            li.textContent = [ev.time, ev.status, ev.desc].filter(Boolean).join(" · ");
            tul.appendChild(li);
          });
          out.appendChild(tul);
        } else if (d.tracking_state === "unavailable") {
          var tu = document.createElement("p"); tu.className = "hint";
          tu.textContent = "物流轨迹暂不可得（稍后可再查）。"; out.appendChild(tu);
        }
        if (d.shipment) {
          var ship = document.createElement("p");
          ship.className = "hint";
          ship.textContent = "物流：" + (d.shipment.carrier || "承运商") + " · 运单号 " +
            (d.shipment.tracking_no || "") +
            (d.shipment.shipped_at ? "（" + String(d.shipment.shipped_at).slice(0, 10) + " 发出）" : "");
          out.appendChild(ship);
        } else if (d.status === "confirmed") {
          var pend = document.createElement("p");
          pend.className = "hint"; pend.textContent = "物流：待发货";
          out.appendChild(pend);
        }
        if (d.receipt_state === "received" && d.lines && d.lines.length) {
          var rv = document.createElement("p");
          var ra = document.createElement("a");
          ra.href = "/shop/" + encodeURIComponent(tenant) + "/p/" + encodeURIComponent(d.lines[0].product) + "/#reviews";
          ra.textContent = "去评价这件商品";
          rv.appendChild(ra); out.appendChild(rv);
        }
        if (d.return_state === "requested" || d.return_state === "approved" || d.return_state === "rejected") {
          var rr = document.createElement("p"); rr.className = "hint";
          var label = { requested: "退货申请已提交", approved: "退货已批准", rejected: "退货已驳回" }[d.return_state];
          rr.textContent = label + (d.return_reason ? "：" + d.return_reason : "");
          out.appendChild(rr);
        } else if (d.payment_state === "received" && d.status !== "cancelled") {
          var rb = document.createElement("button"); rb.type = "button";
          rb.className = "ghost"; rb.textContent = "申请退货";
          rb.addEventListener("click", function () {
            var why = window.prompt("退货原因", "");
            if (why === null) return;
            fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/"
                  + encodeURIComponent(ref) + "/return", {
              method: "POST", headers: { "content-type": "application/json" },
              body: JSON.stringify({ reason: why || "买家申请" })
            }).then(function (res) { return res.json(); }).then(function (b) {
              if (b.ok) { queryOrder(ref); }
              else { out.className = "err"; out.textContent = (b.error && b.error.message) || "申请失败"; }
            }).catch(function () { out.className = "err"; out.textContent = "申请失败"; });
          });
          out.appendChild(rb);
        }
        if (d.fulfillment_state === "shipped") {
          var rcb = document.createElement("button"); rcb.type = "button";
          rcb.className = "ghost"; rcb.textContent = "确认收货";
          rcb.addEventListener("click", function () {
            fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/"
                  + encodeURIComponent(ref) + "/receipt", { method: "POST" })
              .then(function (res) { return res.json(); }).then(function (b) {
                if (b.ok) { queryOrder(ref); }
                else { out.className = "err"; out.textContent = (b.error && b.error.message) || "确认失败"; }
              }).catch(function () { out.className = "err"; out.textContent = "确认失败"; });
          });
          out.appendChild(rcb);
        }
        if (d.payment_state !== "received" && d.status !== "cancelled"
            && d.status !== "confirmed") {
          var cb = document.createElement("button");
          cb.type = "button"; cb.className = "ghost"; cb.textContent = "取消订单（未付款）";
          cb.addEventListener("click", function () {
            if (!window.confirm("确定取消该订单？")) return;
            fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/"
                  + encodeURIComponent(ref) + "/cancel", {
              method: "POST", headers: { "content-type": "application/json" },
              body: JSON.stringify({ reason: "买家自助取消" })
            }).then(function (res) { return res.json(); })
              .then(function (b) {
                if (b.ok) { queryOrder(ref); }
                else { out.className = "err"; out.textContent = (b.error && b.error.message) || "取消失败"; }
              }).catch(function () { out.className = "err"; out.textContent = "取消请求失败"; });
          });
          out.appendChild(cb);
        }
        if (d.timeline && d.timeline.length) {
          var tlTitle = document.createElement("p"); tlTitle.className = "hint";
          tlTitle.textContent = "进度"; out.appendChild(tlTitle);
          var ul = document.createElement("ul"); ul.className = "timeline";
          d.timeline.forEach(function (it) {
            var li = document.createElement("li");
            var label = ({ "order:proposed": "下单", "order:confirmed": "商家确认",
                           "order:cancelled": "已取消", payment_received: "已到账",
                           shipment: "已发货", receipt: "已收货",
                           return_requested: "申请退货", return_decision: "退货处理",
                           refund_recorded: "已退款" })[it.kind] || it.kind;
            var extra = "";
            if (it.amount) extra += " " + it.amount;
            if (it.carrier) extra += " " + it.carrier + " " + (it.tracking_no || "");
            if (it.reason) extra += "：" + it.reason;
            li.textContent = label + extra;
            ul.appendChild(li);
          });
          out.appendChild(ul);
        }
        var printBtn = document.createElement("button");
        printBtn.type = "button"; printBtn.className = "ghost"; printBtn.textContent = "打印";
        printBtn.addEventListener("click", function () { window.print(); });
        out.appendChild(printBtn);
        if (d.lines && d.lines.length) {
          var table = document.createElement("table");
          table.className = "olines";
          var thead = document.createElement("thead");
          thead.innerHTML = "<tr><th scope='col'>商品</th><th scope='col'>数量</th>" +
            "<th scope='col'>单价</th><th scope='col'>小计</th></tr>";
          table.appendChild(thead);
          var tbody = document.createElement("tbody");
          d.lines.forEach(function (ln) {
            var item = catalog[ln.product];
            var tr = document.createElement("tr");
            [item ? item.name : ln.product, String(ln.qty), ln.unit_price + " " + ln.currency,
             ln.line_total + " " + ln.currency].forEach(function (v) {
              var td = document.createElement("td");
              td.textContent = v;
              tr.appendChild(td);
            });
            tbody.appendChild(tr);
          });
          table.appendChild(tbody);
          out.appendChild(table);
        }
      })
      .catch(function (e) {
        out.className = "err"; out.textContent = "网络错误：" + (e && e.message ? e.message : e);
      });
  }
  var statusForm = $("status-form");
  if (statusForm) statusForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    queryOrder(($("status-ref").value || "").trim());
  });

  // ---- 下单（购物车多行优先；空车时单行直填）----
  var orderForm = $("order-form"), orderOut = $("order-result");
  var copyBtn = $("copy-link"), lastRef = "";
  function orderLines() {
    if (cart.length) return cart.map(function (l) {
      var o = { productId: l.id, qty: l.qty };
      if (l.vid) o.variantId = l.vid;
      return o;
    });
    var code = (($("line-code") || {}).value || "").trim();
    var qty = parseInt((($("line-qty") || {}).value || "0"), 10);
    if (!code || !catalog[code] || !qty || qty < 1 || qty > QTY_MAX) return null;
    return [{ productId: code, qty: qty }];
  }
  if (orderForm) orderForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var lines = orderLines();
    if (!lines) {
      orderOut.className = "err";
      orderOut.textContent = "购物车为空，且单行直填的商品编码无效——请先加入商品。";
      return;
    }
    if (!API || !tenant) {
      orderOut.className = "err"; orderOut.textContent = "本页未配置店面接口地址，无法提交订单。";
      return;
    }
    track("checkout_start");
    var submit = $("order-submit");
    submit.disabled = true; orderOut.className = ""; orderOut.textContent = "提交中…";
    var idem = "web-" + Date.now() + "-" + Math.random().toString(36).slice(2);
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders", {
      method: "POST",
      headers: { "content-type": "application/json", "idempotency-key": idem },
      body: JSON.stringify({
        lines: lines,
        session: SESSION,
        couponCode: (($("coupon-code") || {}).value || "").trim() || undefined,
        shipTo: {
          name: (($("ship-name") || {}).value || "").trim(),
          phone: (($("ship-phone") || {}).value || "").trim(),
          address: (($("ship-address") || {}).value || "").trim()
        }
      })
    }).then(function (res) {
      return res.json().then(function (b) { return [res, b]; });
    }).then(function (pair) {
      var res = pair[0], body = pair[1];
      if (!res.ok || !body.ok) {
        var err = (body && body.error) || {};
        orderOut.className = "err";
        orderOut.textContent = "下单未成功：" + (err.message || res.status) +
          (err.detail && err.detail.missing ? "（缺 " + err.detail.missing + "）" : "");
        return;
      }
      var d = body.data;
      lastRef = d.order_ref;
      try {
        writeStore("shipto", {
          name: (($("ship-name") || {}).value || "").trim(),
          phone: (($("ship-phone") || {}).value || "").trim(),
          address: (($("ship-address") || {}).value || "").trim()
        });
      } catch (e) {}
      cart = []; persistCart(); renderCart(); rememberOrder(d.order_ref);
      ["ship-name", "ship-phone", "ship-address", "line-code", "coupon-code"].forEach(function (id) {
        var el = $(id); if (el) el.value = "";
      });
      orderOut.className = "ok";
      var dis = (d.discount && String(d.discount) !== "0")
        ? ("（小计 " + d.subtotal + "，优惠 " + d.discount + "）") : "";
      if (d.shipping_fee && String(d.shipping_fee) !== "0") {
        dis += "（含运费 " + d.shipping_fee + " " + d.currency + "）";
      }
      orderOut.textContent = "已受理。订单号 " + d.order_ref + "，金额 " + d.amount_total + " " +
        d.currency + dis + "。当前状态：待付款——付款方式见下方「付款」，付款后凭单号在「查询订单」查看到账。";
      if (copyBtn) copyBtn.hidden = false;
      if (window.history && history.replaceState) {
        history.replaceState(null, "", "?order=" + encodeURIComponent(d.order_ref));
      }
    }).catch(function (e) {
      orderOut.className = "err"; orderOut.textContent = "网络错误：" + (e && e.message ? e.message : e);
    }).finally(function () {
      if (submit) submit.disabled = false;
    });
  });
  if (copyBtn) copyBtn.addEventListener("click", function () {
    var link = location.origin + location.pathname + "?order=" + encodeURIComponent(lastRef);
    var done = function () { copyBtn.textContent = "已复制查单链接"; };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(link).then(done, function () { window.prompt("复制查单链接", link); });
    } else { window.prompt("复制查单链接", link); }
  });

  // ---- 主题运行时跟随（只跟随装修与店名，不跟随商品）----
  var PRESETS = { "wholesale": 1, "corner-shop": 1, "market": 1 };
  var HEX = /^#[0-9a-fA-F]{6}$/;
  var FONTS = {
    serif: '"Source Han Serif SC","Noto Serif SC","Songti SC","STSong","SimSun",Georgia,serif',
    sans: 'system-ui,-apple-system,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif',
    mono: 'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace'
  };
  var DENS = { comfortable: { gap: "22px", pad: "16px 18px 20px" },
               compact: { gap: "14px", pad: "14px 14px 16px" } };
  function validTheme(t) {
    return t && PRESETS[t.preset] && t.tokens &&
      HEX.test(t.tokens.paper || "") && HEX.test(t.tokens.ink || "") &&
      HEX.test(t.tokens.accent || "") && FONTS[t.tokens.font] && DENS[t.tokens.density];
  }
  function sameTheme(t) {
    var cs = getComputedStyle(document.documentElement);
    return document.body.className === "preset-" + t.preset &&
      cs.getPropertyValue("--paper").trim().toLowerCase() === t.tokens.paper.toLowerCase() &&
      cs.getPropertyValue("--accent").trim().toLowerCase() === t.tokens.accent.toLowerCase();
  }
  function applyTheme(t) {
    if (!validTheme(t) || sameTheme(t)) return;
    var root = document.documentElement.style;
    root.setProperty("--paper", t.tokens.paper);
    root.setProperty("--ink", t.tokens.ink);
    root.setProperty("--accent", t.tokens.accent);
    root.setProperty("--font-body", FONTS[t.tokens.font]);
    root.setProperty("--gap", DENS[t.tokens.density].gap);
    root.setProperty("--pad", DENS[t.tokens.density].pad);
    document.body.className = "preset-" + t.preset;
  }
  if (API && tenant) {
    var ctrl = "AbortController" in window ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 4000) : null;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/storefront-profile",
          ctrl ? { signal: ctrl.signal } : undefined)
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (body) {
        if (timer) clearTimeout(timer);
        var d = (body && body.data) || {};
        if (d.shop_title) {
          var h1 = document.querySelector("header h1");
          if (h1 && h1.textContent !== d.shop_title) h1.textContent = d.shop_title;
          document.title = d.shop_title;
        }
        if (d.theme) applyTheme(d.theme);
        var an = document.getElementById("shop-announce");
        // 运费说明独立：只要设了运费/包邮门槛就展示，不依赖公告或营业时间。
        if (an) {
          var parts = [];
          if (d.hours) {
            var wd = ["日","一","二","三","四","五","六"];
            parts.push("营业时间：" + (d.hours.days || []).map(function (x) { return "周" + wd[x]; }).join("、")
                       + " " + d.hours.start + "-" + d.hours.end);
          }
          if (d.announcement) parts.push(d.announcement);
          if (d.shipping_fee && parseFloat(d.shipping_fee) > 0) {
            parts.push("运费 " + d.shipping_fee + " 元" +
              (d.free_shipping_over ? "，满 " + d.free_shipping_over + " 包邮" : ""));
          }
          if (parts.length) { an.textContent = parts.join(" · "); an.hidden = false; }
        }
        if (d.open === false) {
          var f = document.getElementById("order-form"); if (f) f.innerHTML = "<strong>本店暂停接单</strong>";
          var pc = document.getElementById("cart-section"); if (pc) pc.hidden = true;
        }
      })
      .catch(function () { if (timer) clearTimeout(timer); });
  }

  // ---- 装修预览（商家控制台 iframe postMessage）：仅同源、仅装修消息 ----
  window.addEventListener("message", function (ev) {
    if (ev.origin !== location.origin) return;
    var d = ev.data || {};
    if (d.type === "shop-theme-preview" && d.theme) applyTheme(d.theme);
  });

  // ---- 深链：?order=SO-... ----
  var params = new URLSearchParams(location.search);
  var deepRef = (params.get("order") || "").trim();
  if (REF_RE.test(deepRef)) queryOrder(deepRef);

  // 公开满减提示
  if (API && tenant) {
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/promotions", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        var el = document.getElementById("promo-hint");
        if (!el || !b || !b.ok) return;
        var ps = b.data.promos || [];
        if (!ps.length) return;
        el.textContent = "优惠：" + ps.map(function (p) { return "满 " + p.threshold + " 减 " + p.reduce; }).join("；");
        el.hidden = false;
      }).catch(function () {});
  }

  // ---- 加载时以 live 读面自更新（价格/变体/可售/下架）----
  // 静态产物只是外壳：价格准确性不依赖发布。失败保留快照并标注，不清页。
  // 售罄谓词与首屏/下拉/整页同一口径：sellable===false || stock===0。
  function soldOut(stock, sellable) { return sellable === false || stock === 0; }
  function markStale() {
    var n = document.getElementById("stale-note");
    if (n) n.hidden = false;
  }
  function rebuildJsonLd() {
    var el = document.getElementById("itemlist-jsonld");
    if (!el) return;
    var items = [];
    [].slice.call(document.querySelectorAll("#product-grid .card")).forEach(function (c, i) {
      var pid = c.dataset.product, it = catalog[pid];
      if (!it) return;
      var sold = it.soldOut === true;
      items.push({ "@type": "ListItem", "position": i + 1,
        "item": { "@type": "Product", "name": it.name,
          "offers": { "@type": "Offer", "price": linePrice(pid, ""),
            "priceCurrency": it.currency || "CNY",
            "availability": sold ? "https://schema.org/OutOfStock"
                                 : "https://schema.org/InStock" } } });
    });
    el.textContent = JSON.stringify({ "@context": "https://schema.org",
      "@type": "ItemList", "itemListElement": items });
  }
  function renderContent(card, p) {
    var body = card.querySelector(".body");
    var h2 = card.querySelector("h2");
    if (h2) h2.textContent = p.title || card.dataset.product;
    if (p.title) card.dataset.name = p.title;
    // 详情（服务端已安全渲染）
    var descEl = card.querySelector(".desc");
    var dh = (p.description_html || "").trim();
    if (dh) {
      if (!descEl) {
        descEl = document.createElement("div"); descEl.className = "desc";
        if (body) body.insertBefore(descEl, body.querySelector(".price"));
      }
      if (descEl.innerHTML !== dh) descEl.innerHTML = dh;
    } else if (descEl) { descEl.remove(); }
    // 主图 + 相册
    var gallery = card.querySelector(".gallery"), imgs = p.images || [];
    if (gallery && imgs.length) {
      gallery.textContent = "";
      var main = document.createElement("img");
      main.className = "main"; main.loading = "lazy"; main.src = imgs[0];
      main.alt = p.title || ""; gallery.appendChild(main);
      if (imgs.length > 1) {
        var thumbs = document.createElement("div"); thumbs.className = "thumbs";
        imgs.slice(0, 6).forEach(function (u, i) {
          var b = document.createElement("button"); b.type = "button";
          b.className = "thumb"; b.setAttribute("aria-label", "查看第 " + (i + 1) + " 张图");
          var im = document.createElement("img"); im.src = u; im.loading = "lazy"; im.alt = "";
          b.appendChild(im);
          b.addEventListener("click", function () { main.src = u; });
          thumbs.appendChild(b);
        });
        gallery.appendChild(thumbs);
      }
    }
    // 规格
    var specs = p.specs || {}, keys = Object.keys(specs);
    var old = card.querySelector("table.specs");
    if (keys.length) {
      var table = old || document.createElement("table");
      table.className = "specs"; table.textContent = "";
      var tb = document.createElement("tbody");
      keys.forEach(function (k) {
        var tr = document.createElement("tr"), th = document.createElement("th");
        th.scope = "row"; th.textContent = k;
        var td = document.createElement("td"); td.textContent = String(specs[k]);
        tr.appendChild(th); tr.appendChild(td); tb.appendChild(tr);
      });
      table.appendChild(tb);
      if (!old && body) body.insertBefore(table, body.querySelector(".price"));
    } else if (old) { old.remove(); }
    // 变体
    var vs = p.variants || [], vbox = card.querySelector(".variants");
    if (vs.length) {
      if (!vbox) {
        vbox = document.createElement("div"); vbox.className = "variants";
        vbox.setAttribute("aria-label", "可选规格");
        if (body) body.insertBefore(vbox, body.querySelector(".price"));
      }
      vbox.textContent = "";
      vs.forEach(function (v) {
        var b = document.createElement("button"); b.type = "button"; b.className = "vchip";
        b.dataset.product = card.dataset.product; b.dataset.variant = v.id || "";
        b.dataset.vprice = (v.price != null ? String(v.price) : "");
        b.dataset.vlabel = v.label || v.id || "";
        b.textContent = (v.label || v.id || "") + (v.price != null ? (" · " + v.price) : "") + (soldOut(v.stock, v.sellable) ? " · 售罄" : "");
        if (soldOut(v.stock, v.sellable)) { b.disabled = true; b.style.opacity = ".45"; }
        vbox.appendChild(b);
      });
      bindVariantChips(card);
    } else if (vbox) { vbox.remove(); }
  }
  function liveRefresh() {
    if (!API || !tenant) return;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products?limit=500",
          { cache: "no-store" })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (body) {
        if (!body || !body.ok) { markStale(); return; }
        var live = {};
        (body.data || []).forEach(function (p) { live[p.productId] = p; });
        var grid = $("product-grid");
        cards.forEach(function (c) {
          var pid = c.dataset.product, p = live[pid], priceEl = c.querySelector(".price");
          if (!p) {                       // live 已下架 → 从网格与购物车移除
            if (grid && c.parentNode === grid) grid.removeChild(c);
            delete catalog[pid];
            cart = cart.filter(function (l) { return l.id !== pid; });
            return;
          }
          if (priceEl && priceEl.firstChild) priceEl.firstChild.nodeValue = p.unit_price;
          renderContent(c, p);
          var addBtn = c.querySelector("[data-add]");
          if (addBtn) {
            if (soldOut(p.stock, p.sellable)) { addBtn.disabled = true; addBtn.textContent = "售罄"; }
            else { addBtn.disabled = false; addBtn.textContent = "加入"; }
          }
          c.dataset.stock = (p.stock == null ? "" : String(p.stock));
          var stockEl = c.querySelector("[data-stock]");
          if (p.stock == null) { if (stockEl) stockEl.remove(); }
          else {
            if (!stockEl) {
              stockEl = document.createElement("span");
              stockEl.className = "stock"; stockEl.setAttribute("data-stock", "");
              var pe = c.querySelector(".price");
              if (pe && pe.parentNode) pe.parentNode.insertBefore(stockEl, pe.nextSibling);
            }
            stockEl.textContent = "库存 " + p.stock;
          }
          var byId = {};
          (p.variants || []).forEach(function (v) { byId[v.id] = v; });
          [].slice.call(c.querySelectorAll(".vchip")).forEach(function (chip) {
            var v = byId[chip.dataset.variant];
            if (!v) { chip.remove(); return; }
            if (v.price != null) chip.dataset.vprice = String(v.price);
            var gone = soldOut(v.stock, v.sellable);
            chip.disabled = gone;
            chip.style.opacity = gone ? ".45" : "";
          });
          if (catalog[pid]) {
            catalog[pid].name = p.title || catalog[pid].name;
            catalog[pid].price = p.unit_price;
            catalog[pid].currency = p.currency || catalog[pid].currency;
            catalog[pid].soldOut = soldOut(p.stock, p.sellable);
            (p.variants || []).forEach(function (v) {
              catalog[pid].variants[v.id] = { label: v.label, price: v.price || "" };
            });
          }
          if (p.rating && p.rating.avg != null) c.dataset.rating = String(p.rating.avg);
          if (p.sales != null) c.dataset.sales = String(p.sales);
        });
        cards = cards.filter(function (c) { return !!c.parentNode; });
        persistCart(); renderCart(); applyFilter(); rebuildJsonLd();
      })
      .catch(function () { markStale(); });
  }

  // 店铺评分
  if (API && tenant) {
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/rating", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        var el = $("shop-rating");
        if (!el || !b || !b.ok || !b.data.count) return;
        el.textContent = "★ " + b.data.avg + "（" + b.data.count + "）";
        el.hidden = false;
      }).catch(function () {});
  }
  // 订单找回
  var lkForm = $("lookup-form");
  if (lkForm) lkForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var out = $("lk-result");
    var phone = (($("lk-phone") || {}).value || "").trim();
    var name = (($("lk-name") || {}).value || "").trim();
    if (!phone || !name) { out.className = "err"; out.textContent = "请填写手机号与收货人。"; return; }
    out.className = ""; out.textContent = "查询中…";
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders/lookup", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ phone: phone, name: name })
    }).then(function (r) { return r.json(); }).then(function (b) {
      if (!b.ok) { out.className = "err"; out.textContent = (b.error && b.error.message) || "查询失败"; return; }
      var rows = b.data.orders || [];
      out.className = ""; out.textContent = "";
      if (!rows.length) { out.textContent = "没有找到匹配订单。"; return; }
      rows.forEach(function (o) {
        var p = document.createElement("p");
        var a = document.createElement("button"); a.type = "button"; a.className = "linklike";
        a.textContent = o.order_ref;
        a.addEventListener("click", function () { queryOrder(o.order_ref); });
        p.appendChild(a);
        p.appendChild(document.createTextNode(" · " + (o.ordered_at || "") + " · " +
          (o.status === "cancelled" ? "已取消" : (o.payment_state === "received" ? "已到账" : "待付款")) +
          " · " + o.amount_total + " " + o.currency));
        out.appendChild(p);
      });
    }).catch(function () { out.className = "err"; out.textContent = "查询失败"; });
  });

  // 最近浏览（本机）
  (function () {
    var box = $("recent-viewed"); if (!box) return;
    var ids = readStore("recent"); if (!Array.isArray(ids)) ids = [];
    ids = ids.filter(function (id) { return catalog[id]; }).slice(0, 8);
    ids.forEach(function (id) {
      var it = catalog[id];
      var li = document.createElement("li");
      var a = document.createElement("a");
      a.href = "p/" + encodeURIComponent(id) + "/";
      var t = document.createElement("span"); t.className = "rt"; t.textContent = it.name;
      var pr = document.createElement("span"); pr.className = "rp"; pr.textContent = it.price + " " + it.currency;
      a.appendChild(t); a.appendChild(pr); li.appendChild(a); box.appendChild(li);
    });
    var clr = $("rv-clear");
    if (clr) {
      clr.hidden = ids.length === 0;
      clr.addEventListener("click", function () {
        try { localStorage.removeItem(storeKey("recent")); } catch (e) {}
        box.textContent = ""; clr.hidden = true;
      });
    }
  })();
  renderCart(); renderRecent(); applyFilter(); syncFavButtons(); liveRefresh();
})();
</script>
"""


def _esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def _valid_ident(v) -> bool:
    return bool(_IDENT_RE.match(str(v if v is not None else "")))


def _safe_ids(products: list[dict], kinds: tuple[str, ...]) -> set:
    """快照里可安全落盘的 productId / productCode 集合（非法值只跳过不写路径）。"""
    return {str(p.get(k)) for p in products if isinstance(p, dict) and _valid_ident(p.get(k))
            for k in kinds}


def _sold_out(*, stock=None, sellable=None) -> bool:
    """统一售罄谓词：无库存或显式不可售。首屏/自刷新/下拉/整页同一判据。"""
    return sellable is False or stock == 0


def _rating_text(rating) -> str:
    """评分显示：缺 avg 就当无评分（MUST NOT 因缺值中止整站生成）。"""
    r = rating if isinstance(rating, dict) else {}
    if not r.get("count") or r.get("avg") is None:
        return ""
    return f'<span class="rating">★ {_esc(r["avg"])}（{_esc(r["count"])}）</span>'


def _availability(stock, sellable=None) -> str:
    return ("https://schema.org/OutOfStock" if _sold_out(stock=stock, sellable=sellable)
            else "https://schema.org/InStock")


def render(snapshot: dict) -> str:
    products = snapshot.get("products") or []
    reason = snapshot.get("reason") or ""
    as_of = snapshot.get("as_of") or ""
    shop = snapshot.get("shop") or {}
    profile = snapshot.get("profile") or {}
    theme, theme_degraded = _theme_of(snapshot)
    # 店名也来自资料读面（租户声明）；快照标题是采集参数，作兜底。
    title = ((profile.get("shop_title") or "").strip() if profile.get("available") else "") \
        or shop.get("title") or "网上商店"
    degraded_line = ('<div class="note">装修未解析：本页以默认店面样式呈现'
                     f'（{_esc((profile.get("reason") or "资料读面不可得"))}）。</div>'
                     if theme_degraded else "")
    # 接口地址与租户来自快照（**不含任何订单/买家数据**），用于页内下单表单。
    # 二者为空时不出表单：宁可不给入口，也不给一个点了必然失败的按钮。
    api_base = str(snapshot.get("api_base") or "").strip()
    tenant = str(snapshot.get("tenant") or "").strip()

    # 结构化数据：按首屏可售集合出 ItemList（爬虫/分享）；自更新后由页面重建。
    import json as _json
    item_list = []
    for i, p in enumerate(products, start=1):
        item_list.append({"@type": "ListItem", "position": i,
                          "item": {"@type": "Product",
                                   "name": p.get("title"),
                                   "offers": {"@type": "Offer",
                                              "price": str(p.get("unit_price")),
                                              "priceCurrency": p.get("currency") or "CNY",
                                              "availability": _availability(
                                                  p.get("stock"), p.get("sellable"))}}})
    jsonld = _json.dumps({"@context": "https://schema.org",
                          "@type": "ItemList", "itemListElement": item_list},
                         ensure_ascii=False).replace("</", "<\\/")

    body: list[str] = []
    if not snapshot.get("available", False):
        body.append('<div class="empty"><strong>暂无在售商品</strong>'
                    f'<span>{_esc(reason or "取数通道未接通")}</span></div>')
    elif not products:
        body.append('<div class="empty"><strong>暂无在售商品</strong>'
                    f'<span>{_esc(reason or "该渠道当前没有已上架且有零售价的商品")}</span></div>')
    else:
        body.append(_products_section(products, api_base))
    if api_base:
        body.append('<section class="order"><h2>最近浏览</h2>'
                    '<ul class="related-grid" id="recent-viewed"></ul>'
                    '<button type="button" id="rv-clear" class="linklike" hidden>清除最近浏览</button></section>')
        body.append(_cart_section())
        body.append(_order_form())
        body.append(_buyer_tools(snapshot.get("payment") or {}))
        body.append(_page_script())
    noscript_note = (
        '<noscript><style>.js-only{display:none}</style>'
        '<p class="note">本页需要启用脚本才能加入购物车、提交订单与查询订单；'
        '当前仍可查看商品与价格。请开启脚本后重试。</p></noscript>')

    as_of_line = (f'<span class="sub">数据期 {_esc(as_of[:10])}</span>' if as_of else "")
    # 副标题空着就空着：采集参数（--note）不是买家该看的东西，别渲染成店铺副题。
    sub_line = '<div class="sub"></div>'
    skip_to = "#order-form" if api_base else "#product-grid"
    desc = (f"{title} · {len(products)} 件在售商品" if products else f"{title} · 暂无在售商品")
    if as_of:
        desc += f"（数据期 {as_of[:10]}）"
    # 分享图：取首个有图商品的主图；相对路径按 api_base 的 origin 绝对化（og 要绝对 URL）。
    og_image = ""
    for p in products:
        imgs = p.get("images") or []
        if imgs:
            og_image = str(imgs[0])
            break
    if og_image.startswith("/") and api_base:
        from urllib.parse import urlsplit
        parts = urlsplit(api_base)
        if parts.scheme and parts.netloc:
            og_image = f"{parts.scheme}://{parts.netloc}{og_image}"
    return "\n".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        *([f'<link rel="canonical" href="{_site_base(api_base)}/shop/{_esc(tenant)}/">'] if _site_base(api_base) else []),
        f'<meta name="description" content="{_esc(desc)}">',
        f'<meta property="og:title" content="{_esc(title)}">',
        f'<meta property="og:description" content="{_esc(desc)}">',
        *([f'<meta property="og:image" content="{_esc(og_image)}">'] if og_image else []),
        '<link rel="alternate" type="application/json" href="/.well-known/acp.json">',
        f'<title>{_esc(title)}</title><style>{_css(theme)}</style></head>',
        f'<body class="preset-{_esc(theme["preset"])}" data-api="{_esc(api_base)}"'
        f' data-tenant="{_esc(tenant)}"><a class="skip" href="{skip_to}">跳到主内容</a>'
        '<div class="wrap">',
        '<header>',
        f'<h1>{_esc(title)}</h1>',
        '<span id="shop-rating" class="rating" hidden></span>',
        f'{sub_line}{as_of_line}',
        '</header>',
        '<div class="promo-hint" id="promo-hint" hidden></div>',
        '<div class="announce" id="shop-announce" hidden></div>',
        ('<p class="catnav">' + "".join(
            f'<a href="pages/{slug}/">{heading}</a>'
            for slug, heading in POLICY_KEYS
            if (profile.get(_POLICY_FIELD[slug]) or "").strip()) + '</p>')
        if profile.get("available") and any(
            (profile.get(_POLICY_FIELD[s]) or "").strip() for s, _ in POLICY_KEYS) else "",
        noscript_note,
        f'<script type="application/ld+json" id="itemlist-jsonld">{jsonld}</script>',
        '<div class="note" id="stale-note" hidden>当前显示的是缓存快照，可能不是最新价格；'
        '联网后将自动刷新。</div>',
        *body,
        '<div class="note">'
        '本页是静态快照：商品与价格由店面 API 的公开读面导出，'
        '页面只展示「当前可售」的商品。下单经同一 API 提交（预付单，钱进商家自有账户，'
        '平台不经手资金）。无可售商品时如实标注，不摆样例，不写占位价。'
        ' · <a href="/shop/all/">全部商店</a>'
        '</div>',
        degraded_line,
        '</div></body></html>',
    ]) + "\n"



def _site_base(api_base: str) -> str:
    from urllib.parse import urlsplit
    parts = urlsplit(api_base or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


def _cat_slug(category: str) -> str:
    return (str(category or "").strip().encode("utf-8").hex() or "all")


POLICY_KEYS = (("about", "关于本店"), ("shipping", "配送说明"), ("returns", "退换政策"))
_POLICY_FIELD = {"about": "about", "shipping": "shipping_policy", "returns": "returns_policy"}


def _follow_profile_script() -> str:
    """类目/政策页的装修跟随（主题 + 店名）：与首页同口径校验后应用，不新建主题来源。"""
    return r"""
<script>
(function () {
  var API = document.body.dataset.api || "", tenant = document.body.dataset.tenant || "";
  var PRESETS = { "wholesale": 1, "corner-shop": 1, "market": 1 };
  var HEX = /^#[0-9a-fA-F]{6}$/;
  var FONTS = {
    serif: '"Source Han Serif SC","Noto Serif SC","Songti SC","STSong","SimSun",Georgia,serif',
    sans: 'system-ui,-apple-system,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif',
    mono: 'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace'
  };
  var DENS = { comfortable: { gap: "22px", pad: "16px 18px 20px" },
               compact: { gap: "14px", pad: "14px 14px 16px" } };
  function applyTheme(t) {
    if (!t || !PRESETS[t.preset] || !t.tokens || !HEX.test(t.tokens.paper || "") ||
        !HEX.test(t.tokens.ink || "") || !HEX.test(t.tokens.accent || "") ||
        !FONTS[t.tokens.font] || !DENS[t.tokens.density]) return;
    var root = document.documentElement.style;
    root.setProperty("--paper", t.tokens.paper);
    root.setProperty("--ink", t.tokens.ink);
    root.setProperty("--accent", t.tokens.accent);
    root.setProperty("--font-body", FONTS[t.tokens.font]);
    root.setProperty("--gap", DENS[t.tokens.density].gap);
    root.setProperty("--pad", DENS[t.tokens.density].pad);
    document.body.className = "preset-" + t.preset;
  }
  if (!API || !tenant) return;
  fetch(API + "/shop/" + encodeURIComponent(tenant) + "/storefront-profile", { cache: "no-store" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (b) {
      var d = (b && b.data) || {};
      var h1 = document.querySelector("header h1 a") || document.querySelector("header h1");
      var old = h1 ? h1.textContent : "";
      if (h1 && d.shop_title) {
        h1.textContent = d.shop_title;
        if (old && document.title.indexOf(old) !== -1) {
          document.title = document.title.split(old).join(d.shop_title);
        }
      }
      if (d.theme) applyTheme(d.theme);
    }).catch(function () {});
})();
</script>"""


def render_shop_page(snapshot: dict, slug: str, heading: str, body_md: str) -> str:
    theme, _ = _theme_of(snapshot)
    shop = snapshot.get("shop") or {}
    profile = snapshot.get("profile") or {}
    title = ((profile.get("shop_title") or "").strip() if profile.get("available") else "") \
        or shop.get("title") or "网上商店"
    tenant = str(snapshot.get("tenant") or "").strip()
    api_base = str(snapshot.get("api_base") or "").strip()
    body_html = _rt_render(body_md)
    return "\n".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        *([f'<link rel="canonical" href="{_site_base(api_base)}/shop/{_esc(tenant)}/pages/{slug}/">'] if _site_base(api_base) else []),
        f'<title>{_esc(heading)} · {_esc(title)}</title><style>{_css(theme)}</style>',
        '</head>',
        f'<body class="preset-{_esc(theme["preset"])}" data-api="{_esc(api_base)}"'
        f' data-tenant="{_esc(tenant)}"><div class="wrap">',
        f'<header><h1><a href="/shop/{_esc(tenant)}/">{_esc(title)}</a></h1>'
        f'<div class="sub"><a href="/shop/{_esc(tenant)}/">← 返回店铺</a></div></header>',
        f'<h2>{_esc(heading)}</h2>',
        f'<div class="pdetail"><div class="desc">{body_html}</div></div>',
        _follow_profile_script(),
        '</div></body></html>',
    ]) + "\n"


def render_category(snapshot: dict, category: str, products: list[dict]) -> str:
    """类目页：该类在售商品卡片，链到单品页 + ItemList JSON-LD。"""
    import json as _json
    theme, _ = _theme_of(snapshot)
    shop = snapshot.get("shop") or {}
    profile = snapshot.get("profile") or {}
    title = ((profile.get("shop_title") or "").strip() if profile.get("available") else "") \
        or shop.get("title") or "网上商店"
    tenant = str(snapshot.get("tenant") or "").strip()
    api_base = str(snapshot.get("api_base") or "").strip()
    site_base = ""
    if api_base:
        from urllib.parse import urlsplit
        parts = urlsplit(api_base)
        if parts.scheme and parts.netloc:
            site_base = f"{parts.scheme}://{parts.netloc}"
    cards = []
    ld_items = []
    for i, p in enumerate(products, start=1):
        code = _esc(p.get("productId"))
        img = (p.get("images") or [None])[0]
        thumb = (f'<img src="{_esc(img)}" alt="" loading="lazy">' if img
                 else '<span class="ph"></span>')
        sold = _sold_out(stock=p.get("stock"), sellable=p.get("sellable"))
        cards.append(f'<li data-price="{_esc(p.get("unit_price"))}" '
                     f'data-name="{_esc(p.get("title"))}"'
                     f' data-sales="{_esc(p.get("sales") or 0)}"'
                     f' data-rating="{_esc((p.get("rating") or {}).get("avg") or "")}"'
                     + (' class="soldout"' if sold else '') + '>'
                     f'<a href="../../p/{code}/">{thumb}'
                     f'<span class="rt">{_esc(p.get("title"))}</span>'
                     f'<span class="rp">{_esc(p.get("unit_price"))} '
                     f'{_esc(p.get("currency"))}</span>'
                     + ('<span class="so">售罄</span>' if sold else '')
                     + '</a></li>')
        ld_items.append({"@type": "ListItem", "position": i,
                         "item": {"@type": "Product", "name": p.get("title"),
                                  **(({"url": f"{site_base}/shop/{tenant}/p/{p.get('productId')}/"}) if site_base else {}),
                                  "offers": {"@type": "Offer",
                                             "price": str(p.get("unit_price")),
                                             "priceCurrency": p.get("currency") or "CNY",
                                             "availability": _availability(
                                                 p.get("stock"), p.get("sellable"))}}})
    ld = _json.dumps({"@context": "https://schema.org", "@type": "ItemList",
                      "itemListElement": ld_items}, ensure_ascii=False).replace("</", "<\\/")
    ctitle = _esc(category) or "全部商品"
    return "\n".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        *([f'<link rel="canonical" href="{site_base}/shop/{_esc(tenant)}/c/{_cat_slug(category)}/">'] if site_base else []),
        f'<title>{ctitle} · {_esc(title)}</title><style>{_css(theme)}</style>',
        f'<script type="application/ld+json" id="category-jsonld">{ld}</script>',
        '</head>',
        f'<body class="preset-{_esc(theme["preset"])}" data-api="{_esc(api_base)}"'
        f' data-tenant="{_esc(tenant)}"><div class="wrap">',
        f'<header><h1><a href="/shop/{_esc(tenant)}/">{_esc(title)}</a></h1>'
        f'<div class="sub"><a href="/shop/{_esc(tenant)}/">← 返回店铺</a></div></header>',
        f'<h2>{ctitle}（{len(products)} 件）</h2>',
        '<p><label for="cat-sort">排序</label>'
        '<select id="cat-sort"><option value="">默认</option>'
        '<option value="price_asc">价格从低到高</option>'
        '<option value="price_desc">价格从高到低</option>'
        '<option value="name">按名称</option>'
        '<option value="sales">销量优先</option>'
        '<option value="rating">评分优先</option></select></p>',
        f'<ul class="related-grid" id="cat-list">{"".join(cards)}</ul>',
        '<script>(function(){var s=document.getElementById("cat-sort"),u=document.getElementById("cat-list");'
        'if(!s||!u)return;s.addEventListener("change",function(){var a=[].slice.call(u.children),m=s.value;'
        'if(m==="price_asc")a.sort(function(x,y){return parseFloat(x.dataset.price)-parseFloat(y.dataset.price)});'
        'else if(m==="price_desc")a.sort(function(x,y){return parseFloat(y.dataset.price)-parseFloat(x.dataset.price)});'
        'else if(m==="name")a.sort(function(x,y){return String(x.dataset.name).localeCompare(String(y.dataset.name),"zh")});'
        'else if(m==="sales")a.sort(function(x,y){return (parseFloat(y.dataset.sales)||0)-(parseFloat(x.dataset.sales)||0)});'
        'else if(m==="rating")a.sort(function(x,y){var p=x.dataset.rating,q=y.dataset.rating;'
        'if(!p)return q?1:0;if(!q)return -1;return parseFloat(q)-parseFloat(p)});'
        'a.forEach(function(e){u.appendChild(e)});});})();</script>',
        '<div class="note">类目页为静态快照；价格与库存在单品页/店铺页加载时自更新。</div>',
        _follow_profile_script(),
        '</div></body></html>',
    ]) + "\n"


def _product_ld(p: dict, site_base: str) -> str:
    import json as _json
    stock = p.get("stock")
    avail = ("https://schema.org/OutOfStock" if stock == 0
             else "https://schema.org/InStock")
    ld = {"@context": "https://schema.org", "@type": "Product",
          "name": p.get("title"),
          "image": [str(u) for u in (p.get("images") or []) if u],
          "description": p.get("description") or "",
          "offers": {"@type": "Offer", "price": str(p.get("unit_price")),
                     "priceCurrency": p.get("currency") or "CNY",
                     "availability": avail}}
    return _json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")


def render_product(snapshot: dict, p: dict) -> str:
    """单品页：相册/富文本/规格/变体/价格/库存 + Product JSON-LD + 直接下单。"""
    theme, _ = _theme_of(snapshot)
    shop = snapshot.get("shop") or {}
    profile = snapshot.get("profile") or {}
    title = ((profile.get("shop_title") or "").strip() if profile.get("available") else "") \
        or shop.get("title") or "网上商店"
    api_base = str(snapshot.get("api_base") or "").strip()
    tenant = str(snapshot.get("tenant") or "").strip()
    code = _esc(p.get("productId"))
    ptitle = _esc(p.get("title"))
    stock = p.get("stock")
    images = [str(u) for u in (p.get("images") or []) if u]
    desc_html = str(p.get("description_html") or "").strip() \
        or _rt_render(p.get("description") or "")
    specs = p.get("specs") or {}
    variants = [v for v in (p.get("variants") or []) if isinstance(v, dict)]
    site_base = ""
    if api_base:
        from urllib.parse import urlsplit
        parts = urlsplit(api_base)
        if parts.scheme and parts.netloc:
            site_base = f"{parts.scheme}://{parts.netloc}"
    og_image = images[0] if images else ""
    if og_image.startswith("/") and site_base:
        og_image = site_base + og_image

    gallery = ""
    if images:
        thumbs = "".join(
            f'<button type="button" class="thumb" data-src="{_esc(u)}">'
            f'<img src="{_esc(u)}" alt="" loading="lazy"></button>'
            for u in images[:8])
        gallery = ('<div class="gallery"><img class="main" src="' + _esc(images[0])
                   + '" alt="' + ptitle + '">'
                   + (f'<div class="thumbs">{thumbs}</div>' if len(images) > 1 else "")
                   + "</div>")
    else:
        gallery = '<div class="gallery"><div class="ph" aria-hidden="true"></div></div>'

    specs_html = ""
    if isinstance(specs, dict) and specs:
        rows = "".join(f'<tr><th scope="row">{_esc(k)}</th><td>{_esc(v)}</td></tr>'
                       for k, v in specs.items())
        specs_html = f'<table class="specs"><tbody>{rows}</tbody></table>'

    variant_sel = ""
    if variants:
        opts = "".join(
            f'<option value="{_esc(v.get("id"))}" data-price="{_esc(v.get("price"))}"'
            + (' disabled' if _sold_out(stock=v.get("stock"), sellable=v.get("sellable")) else '')
            + f'>{_esc(v.get("label") or v.get("id"))}'
            + (f' · {_esc(v.get("price"))}' if v.get("price") else "") + '</option>'
            for v in variants)
        variant_sel = ('<label for="pv-variant">规格</label>'
                       f'<select id="pv-variant">{opts}</select>')

    comps = [c for c in (p.get("components") or []) if isinstance(c, dict)]
    comps_html = ""
    if comps:
        title_by = {str(x.get("productId")): str(x.get("title"))
                    for x in (snapshot.get("products") or [])}
        parts = "、".join(f'{_esc(title_by.get(str(c.get("product_code")), c.get("product_code")))}×{_esc(c.get("qty"))}'
                         for c in comps)
        comps_html = f'<p class="bundle">套餐包含：{parts}</p>'
    stock_line = f'<p class="stock" id="pv-stock">库存 {stock}</p>' if stock is not None else ""
    sold_out = _sold_out(stock=stock, sellable=p.get("sellable"))
    form = ("" if sold_out else f"""
<form class="order" id="pv-form">
  <h2>立即下单</h2>
  <div class="hint">预付单：钱进本店自有账户，平台不经手资金；金额以服务端为准。</div>
  {variant_sel}
  <label for="pv-qty">数量</label><input id="pv-qty" type="number" min="1" max="999" value="1">
  <div class="row">
    <div><label for="pv-name">收货人</label><input id="pv-name" required></div>
    <div><label for="pv-phone">联系电话</label><input id="pv-phone" required></div>
  </div>
  <label for="pv-addr">收货地址</label><input id="pv-addr">
  <label for="pv-coupon">优惠码（可选）</label><input id="pv-coupon" autocomplete="off">
  <button type="submit" id="pv-submit">提交订单</button>
  <div id="pv-result" class="result" role="status" aria-live="polite"></div>
</form>""")
    if sold_out:
        form = '<div class="empty"><strong>已售罄</strong><span>该商品当前无可售库存。</span></div>'

    script = r"""
<script>
(function () {
  var API = document.body.dataset.api || "", tenant = document.body.dataset.tenant || "";
  var code = document.body.dataset.product || "";
  var $ = function (id) { return document.getElementById(id); };
  var form = $("pv-form");
  var SRC2 = "direct";
  try {
    if (document.referrer) {
      var rh2 = new URL(document.referrer).host;
      if (rh2 && rh2 !== location.host) SRC2 = rh2.replace(/^www\./, "");
    }
  } catch (e) {}
  function track(kind, extra) {
    if (!API || !tenant) return;
    try { var b = { kind: kind, session: "pv-" + Math.random().toString(36).slice(2, 10), src: SRC2 };
      if (extra) { if (extra.productId) b.productId = extra.productId; if (extra.orderRef) b.orderRef = extra.orderRef; }
      fetch(API + "/shop/" + encodeURIComponent(tenant) + "/events", { method: "POST", keepalive: true,
        headers: { "content-type": "application/json" }, body: JSON.stringify(b) }).catch(function(){}); } catch (e) {}
  }
  track("product_view", { productId: code });
  // 售罄判定与首屏同一口径。
  function pSold(stock, sellable) { return sellable === false || stock === 0; }
  // 读面失败：保留快照购买区并标注「缓存快照」，不清空（storefront-live-refresh）。
  function markProductStale() {
    var n = document.getElementById("pv-stale");
    if (n) { n.hidden = false; return; }
    n = document.createElement("p"); n.id = "pv-stale"; n.className = "hint";
    n.textContent = "当前显示的是缓存快照，可能不是最新价格；以下单结果为准。";
    var form = document.getElementById("pv-form");
    if (form && form.parentNode) { form.parentNode.insertBefore(n, form); }
    else { var pd = document.querySelector(".pdetail"); if (pd) pd.appendChild(n); }
  }
  // 自更新：价格/库存/售罄/下架
  if (API && tenant && code) {
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products/" + encodeURIComponent(code),
          { cache: "no-store" })
      .then(function (r) {
        if (r.status === 404) { var pe = $("pv-form"); if (pe) pe.innerHTML = "<strong>已下架或不可售</strong>"; return null; }
        if (!r.ok) { markProductStale(); return null; }
        return r.json();
      })
      .then(function (body) {
        if (!body) return;
        if (!body.ok) { markProductStale(); return; }
        var d = body.data, st = $("pv-stock");
        var priceEl = $("pv-price"); if (priceEl) priceEl.textContent = d.unit_price + " " + d.currency;
        var dent = document.querySelector(".pdetail");
        var h2 = document.querySelector(".pdetail h2"); if (h2) h2.textContent = d.title || "";
        document.title = (d.title || "") + " · " +
          ((document.querySelector("header h1 a") || {}).textContent || "");
        // 详情（服务端已安全渲染）
        var descEl = document.querySelector(".pdetail .desc");
        var dh = (d.description_html || "").trim();
        if (dh) {
          if (!descEl) {
            descEl = document.createElement("div"); descEl.className = "desc";
            if (dent && dent.querySelector("h2")) {
              dent.insertBefore(descEl, dent.querySelector("h2").nextSibling);
            }
          }
          descEl.innerHTML = dh;
        } else if (descEl) { descEl.remove(); }
        // 相册
        var g = document.querySelector(".gallery");
        if (g && d.images && d.images.length) {
          g.textContent = "";
          var m = document.createElement("img");
          m.className = "main"; m.src = d.images[0]; m.alt = d.title || ""; g.appendChild(m);
          if (d.images.length > 1) {
            var th = document.createElement("div"); th.className = "thumbs";
            d.images.slice(0, 8).forEach(function (u) {
              var b = document.createElement("button"); b.type = "button"; b.className = "thumb";
              b.setAttribute("data-src", u);
              var im = document.createElement("img"); im.src = u; im.alt = "";
              b.appendChild(im);
              b.addEventListener("click", function () { m.src = u; });
              th.appendChild(b);
            });
            g.appendChild(th);
          }
        }
        // 规格
        var specs = d.specs || {}, ks = Object.keys(specs);
        var oldSp = document.querySelector(".pdetail table.specs");
        if (ks.length) {
          var tb = oldSp || document.createElement("table"); tb.className = "specs";
          tb.textContent = ""; var tbd = document.createElement("tbody");
          ks.forEach(function (k) {
            var tr = document.createElement("tr");
            var th2 = document.createElement("th"); th2.textContent = k;
            var td = document.createElement("td"); td.textContent = String(specs[k]);
            tr.appendChild(th2); tr.appendChild(td); tbd.appendChild(tr);
          });
          tb.appendChild(tbd);
          if (!oldSp && dent) dent.appendChild(tb);
        } else if (oldSp) { oldSp.remove(); }
        // 变体
        var sel2 = $("pv-variant");
        if (sel2) {
          sel2.textContent = "";
          (d.variants || []).forEach(function (v) {
            var o = document.createElement("option"); o.value = v.id || "";
            if (v.price != null) o.setAttribute("data-price", v.price);
            if (pSold(v.stock, v.sellable)) o.disabled = true;
            o.textContent = (v.label || v.id || "") + (v.price != null ? (" · " + v.price) : "");
            sel2.appendChild(o);
          });
        }
        if (st) { if (d.stock == null) { st.hidden = true; } else { st.hidden = false; st.textContent = "库存 " + d.stock; } }
        if (d.stock === 0 && form) { form.innerHTML = "<strong>已售罄</strong>"; }
      }).catch(function () { markProductStale(); });
  }
  if (form) form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var out = $("pv-result");
    var line = { productId: code, qty: parseInt(($("pv-qty") || {}).value || "0", 10) };
    var sel = $("pv-variant"); if (sel && sel.value) line.variantId = sel.value;
    if (!API || !tenant) { out.className = "err"; out.textContent = "本页未配置接口地址"; return; }
    if (!line.qty || line.qty < 1) { out.className = "err"; out.textContent = "数量无效"; return; }
    var body = { lines: [line], shipTo: {
      name: (($("pv-name")||{}).value||"").trim(),
      phone: (($("pv-phone")||{}).value||"").trim(),
      address: (($("pv-addr")||{}).value||"").trim() } };
    var cc = (($("pv-coupon")||{}).value||"").trim(); if (cc) body.couponCode = cc;
    out.className = ""; out.textContent = "提交中…";
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/orders", {
      method: "POST", headers: { "content-type": "application/json",
        "idempotency-key": "pv-" + Date.now() + "-" + Math.random().toString(36).slice(2) },
      body: JSON.stringify(body)
    }).then(function (r) { return r.json().then(function (b) { return [r, b]; }); })
      .then(function (pr) {
        var res = pr[0], b = pr[1];
        if (!res.ok || !b.ok) { var e = (b && b.error) || {}; out.className = "err"; out.textContent = "下单未成功：" + (e.message || res.status); return; }
        var d = b.data;
        out.className = "ok";
        out.textContent = "已受理。订单号 " + d.order_ref + "，金额 " + d.amount_total + " " + d.currency
          + "。凭单号到店铺「查询订单」查看进度。";
        track("order_created", { orderRef: d.order_ref });
        var back = document.createElement("p");
        var a = document.createElement("a");
        a.href = "/shop/" + encodeURIComponent(tenant) + "/?order=" + encodeURIComponent(d.order_ref);
        a.textContent = "去查单 / 返回店铺"; back.appendChild(a); out.appendChild(back);
      }).catch(function (e) { out.className = "err"; out.textContent = "网络错误：" + (e && e.message ? e.message : e); });
  });
  [].slice.call(document.querySelectorAll(".gallery .thumb")).forEach(function (b) {
    b.addEventListener("click", function () {
      var m = document.querySelector(".gallery .main"); if (m) m.src = b.getAttribute("data-src");
    });
  });
})();
</script>"""

    script2 = r"""
<script>
(function () {
  var API = document.body.dataset.api || "", tenant = document.body.dataset.tenant || "";
  var code = document.body.dataset.product || "";
  var $ = function (id) { return document.getElementById(id); };
  function loadPromos() {
    if (!API || !tenant) return;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/promotions", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        var el = $("pv-promos"); if (!el || !b || !b.ok) return;
        var ps = b.data.promos || [];
        if (!ps.length) return;
        el.textContent = "优惠：" + ps.map(function (p) {
          return "满 " + p.threshold + " 减 " + p.reduce;
        }).join("；");
        el.hidden = false;
      }).catch(function () {});
  }
  function loadReviews() {
    if (!API || !tenant) return;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products/"
          + encodeURIComponent(code) + "/reviews", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        if (!b || !b.ok) return;
        var items = b.data.items || [], box = $("pv-rev-list");
        var sum = b.data.summary || {};
        var rt = $("pv-rating");
        if (sum.count) {
          if (!rt) {
            rt = document.createElement("span"); rt.id = "pv-rating"; rt.className = "rating";
            var h2 = document.querySelector(".pdetail h2");
            if (h2 && h2.parentNode) h2.parentNode.insertBefore(rt, h2.nextSibling);
          }
          rt.textContent = sum.avg + "（" + sum.count + " 条评价）";
        }
        if (!box) return;
        box.className = "";
        box.textContent = "";
        if (!items.length) { box.className = "hint"; box.textContent = "暂无评价"; return; }
        items.slice(-20).reverse().forEach(function (it) {
          var d = document.createElement("div"); d.className = "review";
          var h = document.createElement("p"); h.className = "rev-h";
          h.textContent = "★".repeat(it.rating) + " " + String(it.created_at).slice(0, 10);
          d.appendChild(h);
          if (it.text) { var p = document.createElement("p"); p.textContent = it.text; d.appendChild(p); }
          if (it.merchant_reply) {
            var rp = document.createElement("p"); rp.className = "rev-reply";
            rp.textContent = "商家回复：" + it.merchant_reply; d.appendChild(rp);
          }
          var imgs2 = it.images && it.images.length ? it.images : (it.image ? [it.image] : []);
          imgs2.forEach(function (u) {
            var im = document.createElement("img"); im.src = u; im.alt = "";
            im.loading = "lazy"; im.className = "rev-img"; im.referrerPolicy = "no-referrer";
            d.appendChild(im);
          });
          box.appendChild(d);
        });
      }).catch(function () {});
  }
  var rf = $("pv-rev-form");
  if (rf) rf.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var msg = $("pv-rev-msg");
    var rating = parseInt(($("pv-rev-r") || {}).value || "0", 10);
    var text = (($("pv-rev-t") || {}).value || "").trim();
    if (!API || !tenant) { if (msg) msg.textContent = "未配置接口"; return; }
    var imgs = (($("pv-rev-imgs") || {}).value || "").split("\n").map(function (x) { return x.trim(); }).filter(Boolean);
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products/"
          + encodeURIComponent(code) + "/reviews", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ rating: rating, text: text, images: imgs, image: (imgs[0] || "") })
    }).then(function (r) { return r.json(); }).then(function (b) {
      if (!b.ok) { if (msg) msg.textContent = (b.error && b.error.message) || "提交失败"; return; }
      if (msg) msg.textContent = "已提交，谢谢！";
      if ($("pv-rev-t")) $("pv-rev-t").value = "";
      if ($("pv-rev-imgs")) $("pv-rev-imgs").value = "";
      loadReviews();
    }).catch(function () { if (msg) msg.textContent = "网络错误"; });
  });
  function loadShop() {
    if (!API || !tenant) return;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/storefront-profile", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        if (!b || !b.ok) return; var d = b.data || {};
        var an = $("pv-announce");
        if (an && (d.announcement || d.hours)) {
          var parts = [];
          if (d.hours) {
            var wd = ["日","一","二","三","四","五","六"];
            parts.push("营业时间：" + (d.hours.days || []).map(function (x) { return "周" + wd[x]; }).join("、")
                       + " " + d.hours.start + "-" + d.hours.end);
          }
          if (d.announcement) parts.push(d.announcement);
          if (d.shipping_fee && parseFloat(d.shipping_fee) > 0) {
            parts.push("运费 " + d.shipping_fee + " 元" +
              (d.free_shipping_over ? "，满 " + d.free_shipping_over + " 包邮" : ""));
          }
          an.textContent = parts.join(" · "); an.hidden = false;
        }
        if (d.open === false) { var f2 = $("pv-form"); if (f2) f2.innerHTML = "<strong>本店暂停接单</strong>"; }
      }).catch(function () {});
  }
  try {
    var rk = "shop:" + tenant + ":recent:v1";
    var rl = []; try { rl = JSON.parse(localStorage.getItem(rk)) || []; } catch (e) {}
    if (!Array.isArray(rl)) rl = [];
    rl = [code].concat(rl.filter(function (x) { return x !== code; })).slice(0, 8);
    localStorage.setItem(rk, JSON.stringify(rl));
  } catch (e) {}
  var fk = "shop:" + tenant + ":favs:v1";
  function rf() { try { var v = JSON.parse(localStorage.getItem(fk)); return Array.isArray(v) ? v : []; } catch (e) { return []; } }
  function sf() { var b = $("pv-fav"); if (!b) return; var on = rf().indexOf(code) !== -1; b.classList.toggle("on", on); b.textContent = on ? "已收藏" : "收藏"; }
  var fb = $("pv-fav");
  if (fb) fb.addEventListener("click", function () {
    var a = rf(); var i = a.indexOf(code);
    if (i === -1) a.push(code); else a.splice(i, 1);
    try { localStorage.setItem(fk, JSON.stringify(a)); } catch (e) {}
    sf();
  });
  sf();
  var sb = $("pv-share");
  if (sb) sb.addEventListener("click", function () {
    var url = location.origin + location.pathname;
    if (navigator.share) {
      navigator.share({ title: document.title, url: url }).catch(function () {});
    } else if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(function () { sb.textContent = "已复制链接"; },
        function () { window.prompt("复制链接", url); });
    } else { window.prompt("复制链接", url); }
  });
  function loadQuestions() {
    if (!API || !tenant) return;
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products/"
          + encodeURIComponent(code) + "/questions", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (b) {
        var box = $("qa-list"); if (!box || !b || !b.ok) return;
        var items = b.data.questions || [];
        box.className = ""; box.textContent = "";
        if (!items.length) { box.className = "hint"; box.textContent = "暂无提问"; return; }
        items.forEach(function (it) {
          var d = document.createElement("div"); d.className = "qa-item";
          var q = document.createElement("p"); q.className = "qa-q"; q.textContent = "问：" + it.question;
          d.appendChild(q);
          if (it.answer) { var a = document.createElement("p"); a.className = "qa-a"; a.textContent = "答：" + it.answer; d.appendChild(a); }
          box.appendChild(d);
        });
      }).catch(function () {});
  }
  var qf = $("qa-form");
  if (qf) qf.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var msg = $("qa-msg");
    var q = (($("qa-q") || {}).value || "").trim();
    if (!q) { if (msg) msg.textContent = "请填写问题"; return; }
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products/"
          + encodeURIComponent(code) + "/questions", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ question: q })
    }).then(function (r) { return r.json(); }).then(function (b) {
      if (!b.ok) { if (msg) msg.textContent = (b.error && b.error.message) || "提交失败"; return; }
      if (msg) msg.textContent = "已提交，商家审核后展示。";
      if ($("qa-q")) $("qa-q").value = "";
    }).catch(function () { if (msg) msg.textContent = "网络错误"; });
  });
  loadPromos(); loadReviews(); loadShop(); loadQuestions();
})();
</script>"""
    ld = _product_ld(p, site_base)
    # 相关推荐：同店其他在售商品（最多 6），链到各自单品页
    others = sorted([x for x in (snapshot.get("products") or [])
              if isinstance(x, dict) and str(x.get("productId")) != str(p.get("productId"))],
                     key=lambda x: 0 if x.get("category") == p.get("category") else 1)[:6]
    rel_html = ""
    if others:
        lis = ""
        for x in others:
            img = (x.get("images") or [None])[0]
            thumb = (f'<img src="{_esc(img)}" alt="" loading="lazy">' if img
                     else '<span class="ph"></span>')
            lis += (f'<li><a href="../{_esc(x.get("productId"))}/">{thumb}'
                    f'<span class="rt">{_esc(x.get("title"))}</span>'
                    f'<span class="rp">{_esc(x.get("unit_price"))} '
                    f'{_esc(x.get("currency"))}</span></a></li>')
        rel_html = f'<section class="related"><h2>相关商品</h2><ul>{lis}</ul></section>'
    nl = "".join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        *([f'<link rel="canonical" href="{site_base}/shop/{_esc(tenant)}/p/{code}/">'] if site_base else []),
        f'<meta name="description" content="{ptitle} · {_esc(title)}">',
        f'<meta property="og:title" content="{ptitle} · {_esc(title)}">',
        f'<meta property="og:description" content="{ptitle}">',
        *([f'<meta property="og:image" content="{_esc(og_image)}">'] if og_image else []),
        f'<title>{ptitle} · {_esc(title)}</title><style>{_css(theme)}</style>',
        f'<script type="application/ld+json" id="product-jsonld">{ld}</script>',
        f'</head><body class="preset-{_esc(theme["preset"])}" data-api="{_esc(api_base)}"'
        f' data-tenant="{_esc(tenant)}" data-product="{code}"><div class="wrap">',
        f'<header><h1><a href="/shop/{_esc(tenant)}/">{_esc(title)}</a></h1>'
        f'<div class="sub"><a href="/shop/{_esc(tenant)}/">← 返回店铺</a></div></header>',
        ('<div class="crumb"><a href="/shop/' + _esc(tenant) + '/">店铺</a> / '
         + (f'<a href="/shop/{_esc(tenant)}/c/{_cat_slug(p.get("category"))}/">{_esc(p.get("category"))}</a> / '
            if str(p.get("category") or "").strip() else "")
         + ptitle + '</div>'),
        gallery,
        '<div class="promo-hint" id="pv-promos" hidden></div>',
        '<div class="announce" id="pv-announce" hidden></div>',
        f'<section class="pdetail"><h2>{ptitle}</h2>',
        f'<button type="button" class="fav" id="pv-fav" data-fav="{code}">收藏</button>',
        '<button type="button" class="fav" id="pv-share">分享</button>',
                _rating_text(p.get("rating")).replace(
            '<span class="rating">', '<span class="rating" id="pv-rating">'),
        (f'<div class="desc">{desc_html}</div>' if desc_html else ""),
        specs_html,
        comps_html,
        f'<div class="price" id="pv-price">{_esc(p.get("unit_price"))} '
        f'<small>{_esc(p.get("currency"))}</small></div>',
        stock_line,
        '</section>',
        form,
        '<section class="reviews" id="reviews"><h2>评价</h2><div id="pv-rev-list" class="hint">暂无评价</div>'
        '<form id="pv-rev-form"><label for="pv-rev-r">评分</label>'
        '<select id="pv-rev-r"><option>5</option><option>4</option><option>3</option>'
        '<option>2</option><option>1</option></select>'
        '<label for="pv-rev-t">评价（可选）</label>'
        '<textarea id="pv-rev-t" rows="2" maxlength="500"></textarea>'
        '<label for="pv-rev-imgs">图片 URL（每行一个，最多 3）</label>'
        '<textarea id="pv-rev-imgs" rows="2" placeholder="https://… 或 /shop-api/…"></textarea>'
        '<button type="submit">提交评价</button>'
        '<div id="pv-rev-msg" class="hint"></div></form></section>',
        '<section class="qa" id="qa"><h2>问答</h2>'
        '<div id="qa-list" class="hint">暂无提问</div>'
        '<form id="qa-form"><label for="qa-q">你的问题</label>'
        '<textarea id="qa-q" rows="2" maxlength="500"></textarea>'
        '<button type="submit">提问</button>'
        '<div id="qa-msg" class="hint"></div></form></section>',
        rel_html,
        '<div class="note">本页为静态快照 + 加载时自更新；下单经同一 API，价格以服务端为准。</div>',
        '</div>', script, script2, _follow_profile_script(),
        '</body></html>',
    ])
    return nl + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="店面静态产物生成器（只读快照）")
    ap.add_argument("--snapshot", default=str(SNAPSHOT))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--check", action="store_true", help="只比对不落盘")
    args = ap.parse_args(argv)

    snap_path = Path(args.snapshot)
    if not snap_path.is_file():
        print(f"判不出：快照不存在（{snap_path}）——先跑 collect_storefront_snapshot.py")
        return 2
    try:
        snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"判不出：快照不是合法 JSON（{exc}）")
        return 2

    out = Path(args.out)
    if not _valid_ident(out.name):
        print(f"判不出：输出目录名不是合法租户标识（{out.name!r}）")
        return 2

    products = [p for p in (snapshot.get("products") or []) if isinstance(p, dict)]
    cats: dict[str, list[dict]] = {}
    for p in products:
        cat = str(p.get("category") or "").strip()
        if cat:
            cats.setdefault(cat, []).append(p)

    page = render(snapshot)
    target = out / "index.html"
    if args.check:
        if not target.is_file():
            print(f"产物不存在：{target}——先跑一次生成")
            return 1
        if target.read_text(encoding="utf-8") != page:
            print(f"产物与快照不一致：{target}（快照变过但没重新生成）")
            return 1
        for p in products:
            code = str(p.get("productId") or "").strip()
            if not code or not _valid_ident(code):
                continue
            pf = out / "p" / code / "index.html"
            if not pf.is_file() or pf.read_text(encoding="utf-8") != render_product(snapshot, p):
                print(f"产物与快照不一致：{pf}（单品页缺失或过期）")
                return 1
        for cat, items in cats.items():
            cf = out / "c" / _cat_slug(cat) / "index.html"
            if not cf.is_file() or cf.read_text(encoding="utf-8") != render_category(snapshot, cat, items):
                print(f"产物与快照不一致：{cf}（类目页缺失或过期）")
                return 1
        print(f"一致：{out}")
        return 0

    # 清理陈旧产物后重建：已移出快照的商品/类目/政策页不再保留（storefront-static-hardening）。
    for sub in ("p", "c", "pages"):
        shutil.rmtree(out / sub, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    # 单品页（change storefront-product-pages）：逐件写 p/<code>/index.html
    n_prod = 0
    for p in products:
        code = str(p.get("productId") or "").strip()
        if not code:
            continue
        if not _valid_ident(code):
            print(f"跳过非法 productId：{code!r}")
            continue
        pdir = out / "p" / code
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "index.html").write_text(render_product(snapshot, p), encoding="utf-8")
        n_prod += 1
    # 类目页（change storefront-category-pages）
    for cat, items in cats.items():
        cdir = out / "c" / _cat_slug(cat)
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / "index.html").write_text(render_category(snapshot, cat, items),
                                         encoding="utf-8")
    # 店铺政策页（change storefront-shop-policies）
    prof = snapshot.get("profile") or {}
    n_policy = 0
    if prof.get("available"):
        for slug, heading in POLICY_KEYS:
            text = str(prof.get(_POLICY_FIELD[slug]) or "").strip()
            if not text:
                continue
            pdir = out / "pages" / slug
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "index.html").write_text(
                render_shop_page(snapshot, slug, heading, text), encoding="utf-8")
            n_policy += 1
    print(f"写入 {target}（{len(page)} 字节，{len(products)} 件商品，"
          f"单品页 {n_prod}，类目页 {len(cats)}，政策页 {n_policy}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
