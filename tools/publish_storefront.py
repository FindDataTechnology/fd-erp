#!/usr/bin/env python3
"""多店店面发布：逐店采集 → 生成 → 店索引 → 同步（change storefront-multi-tenant-publishing）。

输入是一份发布侧租户清单 `shared/storefront-tenants.json`（哪几家店要上公网），
不是租户开张清单的复制：开张清单管业务声明，这份管发布落点。

三条纪律：
1. **逐店产出、互不覆盖**：每店写到 `site/shop/<tenant>/`；一家失败沿用它的上一版，
   其余照常，退出码 1 并点名。
2. **索引只列可用店**：`shops.json` 只收「页面已生成且商品读面可达」的店；
   不可用的店附原因但不冒充可用。
3. **发布判据是真实读取**：`--check-index` 用真 HTTP 复核每个地址是页面、
   商品读面 200（可选与店目录对拍）。

用法：
  python3 fd-erp/tools/publish_storefront.py --no-publish          # 本地生成 + 索引
  python3 fd-erp/tools/publish_storefront.py --publish             # 生成并 rsync 到 cheap1
  python3 fd-erp/tools/publish_storefront.py --check-index         # 线上复核
退出码：0 全部成功 / 1 有店失败（点名）/ 2 判不出（清单或站点缺失）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from xml.sax.saxutils import escape as _xml_escape
from datetime import datetime, timezone
from pathlib import Path

FD_ERP = Path(__file__).resolve().parents[1]
DEFAULT_TENANTS = FD_ERP / "shared" / "storefront-tenants.json"
SNAP_DIR = FD_ERP / "shared" / "storefront-snapshots"
SITE_ROOT = FD_ERP / "site" / "shop"
PUBLISH_TARGET = "cheap1:/opt/fd/erp/site/shop/"
#: 租户名拼进文件路径前的白名单（与 gen_storefront 同口径）。
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _load(path: Path) -> dict:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"判不出：读不到租户清单 {path}（{exc}）") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"判不出：租户清单不是合法 JSON（{exc}）") from exc
    tenants = body.get("tenants")
    if not isinstance(tenants, list) or not tenants:
        raise SystemExit("判不出：租户清单为空（tenants 缺失）")
    seen: set[str] = set()
    for t in tenants:
        name = str(t.get("tenant") or "").strip()
        if not name:
            raise SystemExit(f"清单条目不合法：缺 tenant（{t!r}）")
        if not _IDENT_RE.match(name):
            raise SystemExit(f"清单条目不合法：tenant 名含非法字符（{name!r}）")
        if name in seen:
            raise SystemExit(f"清单重复租户：{name}")
        seen.add(name)
        if not str(t.get("api_base") or "").strip():
            raise SystemExit(f"{name}: 缺 api_base")
    return body


def _run(cmd: list[str]) -> int:
    return subprocess.run(cmd, capture_output=True, text=True).returncode


def collect(tenant: dict) -> tuple[bool, str]:
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    snap = SNAP_DIR / f"{tenant['tenant']}.json"
    code = _run([sys.executable, str(FD_ERP / "tools" / "collect_storefront_snapshot.py"),
                 "--base-url", str(tenant["api_base"]),
                 "--tenant", str(tenant["tenant"]),
                 "--title", str(tenant.get("title") or ""),
                 "--out", str(snap)])
    if code == 2:
        return False, "连不上该店 API（判不出）"
    if not snap.is_file():
        return False, "采集未产出快照"
    body = json.loads(snap.read_text(encoding="utf-8"))
    if not body.get("available"):
        return False, str(body.get("reason") or "商品读面不可用")
    return True, ""


def _redirect_html(target: str) -> str:
    """默认店入口：/shop/ 指向默认店（相对链接落到不存在的 /shop/p 是旧 bug）。"""
    t = _xml_escape(target, {'"': "&quot;"})
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<link rel="canonical" href="{t}">'
            f'<meta http-equiv="refresh" content="0;url={t}">'
            f'<title>商店</title></head><body>'
            f'<p>正在前往 <a href="{t}">{t}</a>…</p>'
            f'<script>location.replace({json.dumps(target)});</script>'
            '</body></html>\n')


def generate(tenant: dict) -> tuple[bool, str]:
    name = str(tenant["tenant"])
    if not _IDENT_RE.match(name):
        return False, f"租户名非法（{name!r}）"
    snap = SNAP_DIR / f"{name}.json"
    out = SITE_ROOT / name
    out.mkdir(parents=True, exist_ok=True)
    code = _run([sys.executable, str(FD_ERP / "tools" / "gen_storefront.py"),
                 "--snapshot", str(snap), "--out", str(out)])
    if code != 0:
        return False, f"生成失败（exit {code}）"
    # 商家控制台（change merchant-storefront-console）：同店一页，源码不含业务数据
    import gen_console

    merchant = out / "merchant"
    merchant.mkdir(parents=True, exist_ok=True)
    (merchant / "index.html").write_text(
        gen_console.render(name, str(tenant["api_base"]),
                           str(tenant.get("title") or name)), encoding="utf-8")
    if tenant.get("default"):
        SITE_ROOT.mkdir(parents=True, exist_ok=True)
        (SITE_ROOT / "index.html").write_text(
            _redirect_html(f"/shop/{name}/"), encoding="utf-8")
    return True, ""


def write_sitemap(rows: list[dict], base_url: str) -> Path:
    """只列可用店与站点根；控制台页也列（可被索引到，便于商家自助）。"""
    base = base_url.rstrip("/")
    urls = [f"{base}/shop/all/"]
    for r in rows:
        if not r.get("available"):
            continue
        urls.append(f"{base}{r['url']}")
        urls.append(f"{base}{r['url']}merchant/")
        # 单品页（change storefront-product-pages）：按该店快照列在售商品
        snap = SNAP_DIR / f"{r['tenant']}.json"
        try:
            products = (json.loads(snap.read_text(encoding="utf-8")).get("products") or [])
        except (OSError, json.JSONDecodeError):
            products = []
        cats = set()
        for p in products:
            code = str(p.get("productId") or "").strip()
            if code:
                urls.append(f"{base}{r['url']}p/{code}/")
            cat = str(p.get("category") or "").strip()
            if cat:
                cats.add(cat)
        for cat in sorted(cats):
            urls.append(f"{base}{r['url']}c/{cat.encode('utf-8').hex()}/")
        prof = {}
        try:
            prof = json.loads(snap.read_text(encoding="utf-8")).get("profile") or {}
        except (OSError, json.JSONDecodeError):
            prof = {}
        if prof.get("available"):
            for slug, field in (("about", "about"), ("shipping", "shipping_policy"),
                                ("returns", "returns_policy")):
                if str(prof.get(field) or "").strip():
                    urls.append(f"{base}{r['url']}pages/{slug}/")
    from datetime import date as _date
    lm = _date.today().isoformat()
    items = "".join(f"<url><loc>{_xml_escape(u)}</loc><lastmod>{lm}</lastmod></url>" for u in urls)
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{items}</urlset>\n")
    target = SITE_ROOT / "sitemap.xml"
    target.write_text(body, encoding="utf-8")
    robots = SITE_ROOT / "robots.txt"
    robots.write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/shop/sitemap.xml\n",
                      encoding="utf-8")
    return target


def write_index(rows: list[dict]) -> Path:
    body = {"schema": "storefront-index/v1",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "shops": rows}
    target = SITE_ROOT / "shops.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return target


STORES_SCRIPT = """
<script>
(function () {
  var list = document.getElementById("shop-list");
  var items = [].slice.call(list.children);
  var cats = [];
  items.forEach(function (li) {
    (li.getAttribute("data-cats") || "").split("|").forEach(function (c) {
      if (c && cats.indexOf(c) === -1) cats.push(c);
    });
  });
  var box = document.getElementById("cat-filter");
  if (!cats.length) return;
  var all = document.createElement("button");
  all.type = "button"; all.className = "chip on"; all.textContent = "全部";
  box.appendChild(all);
  var none = document.getElementById("none");
  var q = document.getElementById("shop-q");
  function apply(cat) {
    var needle = (q && q.value ? q.value : "").trim().toLowerCase();
    var shown = 0;
    items.forEach(function (li) {
      var cats = (li.getAttribute("data-cats") || "").split("|");
      var ok = !cat || cats.indexOf(cat) !== -1;
      if (ok && needle) {
        ok = li.textContent.toLowerCase().indexOf(needle) !== -1 ||
             cats.join(" ").toLowerCase().indexOf(needle) !== -1;
      }
      li.hidden = !ok; if (ok) shown += 1;
    });
    none.hidden = shown !== 0;
  }
  if (q) q.addEventListener("input", function () {
    var on = box.querySelector(".chip.on");
    apply(on && on !== all ? on.textContent : "");
  });
  cats.forEach(function (cat) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "chip"; b.textContent = cat;
    b.addEventListener("click", function () {
      [].slice.call(box.children).forEach(function (x) { x.classList.remove("on"); });
      b.classList.add("on"); apply(cat);
    });
    box.appendChild(b);
  });
  all.addEventListener("click", function () {
    [].slice.call(box.children).forEach(function (x) { x.classList.remove("on"); });
    all.classList.add("on"); apply("");
  });
})();
</script>
"""

STORES_TEMPLATE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全部商店</title>
<meta name="description" content="在册且当前可用的商店列表">
<style>
:root{--paper:#f4efe3;--ink:#1f1a16;--ink2:#5a524a;--rule:#cbbfae;--accent:#8e2b24;
--serif:"Source Han Serif SC","Noto Serif SC",Songti SC,STSong,SimSun,Georgia,serif;
--sans:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.7 var(--sans)}
.wrap{max-width:760px;margin:0 auto;padding:32px 20px 64px}
h1{font:600 28px/1.25 var(--serif);margin:0 0 6px}
.sub{color:var(--ink2);font-size:14px;margin-bottom:20px}
ul{list-style:none;margin:0;padding:0;border-top:1px solid var(--ink)}
li{display:flex;gap:12px;align-items:baseline;padding:12px 4px;
border-bottom:1px solid var(--rule);flex-wrap:wrap}
a{color:var(--ink);text-decoration:none;border-bottom:1px solid var(--rule)}
a:hover{color:var(--accent);border-color:var(--accent)}
.cats{color:var(--ink2);font-size:13px}
.id{margin-left:auto;color:var(--ink2);font-size:12px;
font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.empty{color:var(--ink2)}
.filter{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:0 0 12px}
.filter input{flex:1 1 240px;padding:8px 10px;border:1px solid var(--rule);border-radius:2px;
font:inherit;font-size:14px;background:color-mix(in srgb,var(--paper) 60%,#fff);color:var(--ink)}
#cat-filter{display:flex;gap:6px;flex-wrap:wrap}
.chip{padding:4px 10px;border:1px solid var(--rule);border-radius:999px;
background:transparent;color:var(--ink2);font:inherit;font-size:13px;cursor:pointer}
.chip.on{border-color:var(--accent);color:var(--accent)}
.note{margin-top:24px;color:var(--ink2);font-size:12.5px;
border-top:1px solid var(--rule);padding-top:12px}
:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
</style></head><body><div class="wrap">
<h1>全部商店</h1>
<div class="sub">生成于 __GENERATED__；只列当前可用的店。</div>
<div class="filter">
  <input id="shop-q" type="search" placeholder="搜索店名 / 租户 / 类目" autocomplete="off">
  <span id="cat-filter"></span>
</div>
<ul id="shop-list">__ITEMS__</ul>
<p class="empty" id="none" hidden>没有匹配该类目的店。</p>
__SCRIPT__
<p class="note">本页是店索引的静态视图，不含商品与价格；点进各店查看。店内的下单、付款与
查单各自独立，钱进各店自有账户。</p>
</div></body></html>
"""


def render_stores_page(rows: list[dict], generated_at: str) -> str:
    """公开的店目录页（人类可读）：只列本次可用的店，指向各自地址。"""
    import html as _html

    esc = lambda v: _html.escape(str(v or ""))  # noqa: E731
    items = []
    for shop in rows:
        cats = "、".join(shop.get("categories") or [])
        items.append(
            f'<li data-cats="{esc("|".join(shop.get("categories") or []))}">'
            f'<a href="{esc(shop["url"])}">{esc(shop.get("title") or shop["tenant"])}</a>'
            + (f'<span class="cats">{esc(cats)}</span>' if cats else "")
            + f'<span class="id">{esc(shop["tenant"])}</span></li>')
    if not items:
        items.append('<li class="empty">当前没有可用的店（索引为空或全部未发布）。</li>')
    return (STORES_TEMPLATE
            .replace("__ITEMS__", "".join(items))
            .replace("__GENERATED__", esc(generated_at))
            .replace("__SCRIPT__", STORES_SCRIPT.strip()))


def publish_index() -> int:
    return _run(["rsync", "-az", str(SITE_ROOT) + "/", PUBLISH_TARGET])


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return r.status, r.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("content-type", "") if exc.headers else ""
    except (urllib.error.URLError, TimeoutError):
        return 0, ""


def check_index(base_url: str, directory_url: str | None = None) -> int:
    index_path = SITE_ROOT / "shops.json"
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"判不出：读不到店索引（{exc}）")
        return 2
    base = base_url.rstrip("/")
    problems: list[str] = []
    for shop in index.get("shops") or []:
        page_url = f"{base}{shop['url']}"
        status, ctype = _get(page_url)
        if status != 200 or "text/html" not in ctype:
            problems.append(f"{shop['tenant']}: 页面不可读（{status} {ctype or '无类型'}）")
        pbase = str(shop.get("api_base") or "").rstrip("/")
        purl = (f"{pbase}/shop/{shop['tenant']}/products" if pbase
                else f"{base}/shop-api/shop/{shop['tenant']}/products")
        pstatus, _ = _get(purl)
        if pstatus != 200:
            problems.append(f"{shop['tenant']}: 商品读面 {pstatus}")
        if directory_url:
            dstatus, _ = _get(directory_url)
            if dstatus != 200:
                problems.append(f"店目录读面 {dstatus}")
    if problems:
        for p in problems:
            print(f"x {p}")
        return 1
    print(f"ok 店索引 {len(index.get('shops') or [])} 条，全部地址可读")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多店店面发布")
    ap.add_argument("--tenants", default=str(DEFAULT_TENANTS))
    ap.add_argument("--no-publish", action="store_true", help="只本地生成，不 rsync")
    ap.add_argument("--publish", action="store_true", help="生成后 rsync 到站点目录")
    ap.add_argument("--check-index", action="store_true", help="对线上店索引与地址复核")
    ap.add_argument("--base-url", default="https://erp.finddatatech.cloud")
    ap.add_argument("--directory-url", default=None)
    args = ap.parse_args(argv)

    if args.check_index:
        return check_index(args.base_url, args.directory_url)

    body = _load(Path(args.tenants))
    rows: list[dict] = []
    failed: list[str] = []
    for tenant in body["tenants"]:
        name = str(tenant["tenant"])
        ok_collect, reason = collect(tenant)
        if ok_collect:
            ok_gen, gen_reason = generate(tenant)
            if not ok_gen:
                failed.append(f"{name}: {gen_reason}")
                continue
            if tenant.get("default"):
                # 根快照与默认店保持一致（门禁按根快照重生成比对产物）
                try:
                    (FD_ERP / "shared" / "storefront-snapshot.json").write_bytes(
                        (SNAP_DIR / f"{name}.json").read_bytes())
                except OSError:
                    pass
            rows.append({"tenant": name,
                         "title": str(tenant.get("title") or name),
                         "url": f"/shop/{name}/",
                         "api_base": str(tenant.get("api_base") or ""),
                         "categories": tenant.get("categories") or [],
                         "available": True})
        else:
            failed.append(f"{name}: {reason}")
    index = write_index(rows)
    write_sitemap(rows, args.base_url)
    page_dir = SITE_ROOT / "all"
    page_dir.mkdir(parents=True, exist_ok=True)
    (page_dir / "index.html").write_text(
        render_stores_page(rows, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        encoding="utf-8")
    print(f"店索引：{index}（{len(rows)} 家可用）")
    for item in failed:
        print(f"x {item}")
    if args.publish:
        code = publish_index()
        print(f"同步：{'ok' if code == 0 else f'失败（exit {code}）'}")
        if code != 0:
            return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
