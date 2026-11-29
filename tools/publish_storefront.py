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
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

FD_ERP = Path(__file__).resolve().parents[1]
DEFAULT_TENANTS = FD_ERP / "shared" / "storefront-tenants.json"
SNAP_DIR = FD_ERP / "shared" / "storefront-snapshots"
SITE_ROOT = FD_ERP / "site" / "shop"
PUBLISH_TARGET = "cheap1:/opt/fd/erp/site/shop/"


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


def generate(tenant: dict) -> tuple[bool, str]:
    name = str(tenant["tenant"])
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
        (SITE_ROOT / "index.html").write_bytes((out / "index.html").read_bytes())
    return True, ""


def write_index(rows: list[dict]) -> Path:
    body = {"schema": "storefront-index/v1",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "shops": rows}
    target = SITE_ROOT / "shops.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return target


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
        pstatus, _ = _get(f"{base}/shop-api/shop/{shop['tenant']}/products")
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
            rows.append({"tenant": name,
                         "title": str(tenant.get("title") or name),
                         "url": f"/shop/{name}/",
                         "categories": tenant.get("categories") or [],
                         "available": True})
        else:
            failed.append(f"{name}: {reason}")
    index = write_index(rows)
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
