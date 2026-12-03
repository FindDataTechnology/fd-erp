#!/usr/bin/env python3
"""从运行中的店面 API 拉公开读面快照（change establish-ai-native-ecommerce-stack 0.14）。

**只拉公开读面**：`GET /shop/{tenant}/products`。订单、买家信息、到账事实一律不拉——
它们不是公开数据，落进提交进仓的快照就是泄露。

三种退出码（与 `line-seam-proof` 同口径）：
  0  快照已写入
  1  API 返回错误（店面关着或被拒）
  2  **判不出**（没有配置地址 / 连不上）——仍写快照，但写 `available: false` + 原因，
     让下游如实渲染「未取得」而不是空列表冒充「没有商品」。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

FD_ERP = Path(__file__).resolve().parents[1]
OUT = FD_ERP / "shared" / "storefront-snapshot.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="拉店面公开读面快照")
    ap.add_argument("--base-url", default=os.environ.get("STOREFRONT_API_BASE", ""))
    ap.add_argument("--tenant", default=os.environ.get("STOREFRONT_TENANT", "acme"))
    ap.add_argument("--title", default="")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    out = Path(args.out)
    record = {"schema": "erp-storefront-snapshot/v1", "as_of": _now(),
              "tenant": args.tenant,
              # 页内下单表单要打这个地址（买家浏览器直连 API）。存的是**对外可达**的
              # 基址——不是集群内 ClusterIP，否则买家浏览器到不了。
              "api_base": args.base_url.rstrip("/") if args.base_url else "",
              # 只存店铺展示名。采集备注（--note）不进快照：它会被生成器渲染成
              # 面向买家的副标题（2026-11-30 实撞：一句采集口径上了线上店面）。
              "shop": {"title": args.title or "网上商店"}}

    if not args.base_url:
        record.update({"available": False, "products": [],
                       "reason": "未配置取数地址（STOREFRONT_API_BASE 为空）"})
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print(f"判不出：未配置 STOREFRONT_API_BASE——已写快照（available=false）到 {out}")
        return 2

    base_products = f"{args.base_url.rstrip('/')}/shop/{args.tenant}/products"
    # 翻页取尽：读面单页上限 500，商品多于 500 时单次取会静默丢后续页。循环 offset
    # 直到 truncated=false，并与读面 total 对账；取不完全在快照里照实记录。
    url = base_products + "?limit=500&offset=0"
    try:
        page = json.loads(urllib.request.urlopen(url, timeout=20).read().decode("utf-8"))
        all_rows = list(page.get("data") or [])
        declared_total = page.get("total")
        offset = 500
        while page.get("truncated") and len(all_rows) < 20000:
            page = json.loads(urllib.request.urlopen(
                base_products + f"?limit=500&offset={offset}", timeout=20
            ).read().decode("utf-8"))
            chunk = page.get("data") or []
            if not chunk:
                break
            all_rows.extend(chunk)
            offset += 500
        body = {**page, "data": all_rows}
        if isinstance(declared_total, int) and len(all_rows) != declared_total:
            body["_reconcile_note"] = (
                f"翻页取到 {len(all_rows)} 件，读面声明 total={declared_total}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        record.update({"available": False, "products": [],
                       "reason": f"店面读面返回 {exc.code}：{detail}"})
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print(f"API 错误 {exc.code}——已写快照（available=false）到 {out}")
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        record.update({"available": False, "products": [],
                       "reason": f"连不上店面读面：{exc}"})
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print(f"判不出：连不上 {url}——已写快照（available=false）到 {out}")
        return 2

    if not body.get("ok") or not isinstance(body.get("data"), list):
        err = (body.get("error") or {}).get("message") if isinstance(body, dict) else ""
        record.update({"available": False, "products": [],
                       "reason": f"店面读面返回不可用：{err or 'ok=false'}"})
        out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print(f"读面不可用（ok=false）——已写快照（available=false）到 {out}")
        return 1

    # 付款指引（change: close-the-storefront-loop D4）：来自租户声明的收款方式，
    # 是买家付款前要读的公开投影；未声明 ⇒ available=false + 原因（不造默认账户）。
    pay_url = (f"{args.base_url.rstrip('/')}/shop/{args.tenant}"
               "/payment-instructions")
    payment: dict = {"available": False, "reason": "未声明收款方式"}
    try:
        with urllib.request.urlopen(pay_url, timeout=20) as resp:
            pay_body = json.loads(resp.read().decode("utf-8"))
        payment = {"available": True, **(pay_body.get("data") or {})}
    except urllib.error.HTTPError as exc:
        payment = ({"available": False, "reason": "本店未声明收款方式"}
                   if exc.code == 501 else
                   {"available": False,
                    "reason": f"付款指引读面返回 {exc.code}"})
    except (urllib.error.URLError, TimeoutError) as exc:
        payment = {"available": False, "reason": f"连不上付款指引：{exc}"}
    record["payment"] = payment

    # 店面装修（change merchant-storefront-theming）：主题的唯一来源是资料读面；
    # 生成器只消费这里拿到的**已解析**结果，不再读清单或 env。
    profile_url = (f"{args.base_url.rstrip('/')}/shop/{args.tenant}"
                   "/storefront-profile")
    try:
        with urllib.request.urlopen(profile_url, timeout=20) as resp:
            prof_body = json.loads(resp.read().decode("utf-8"))
        record["profile"] = {"available": True, **(prof_body.get("data") or {})}
    except urllib.error.HTTPError as exc:
        record["profile"] = {"available": False,
                             "reason": f"资料读面返回 {exc.code}"}
    except (urllib.error.URLError, TimeoutError) as exc:
        record["profile"] = {"available": False,
                             "reason": f"连不上资料读面：{exc}"}

    products = body.get("data") or []
    record.update({
        "available": True,
        "products": [
            {"productId": p.get("productId"), "title": p.get("title"),
             "category": p.get("category"), "images": p.get("images") or [],
             "description": p.get("description") or "",
             "description_html": p.get("description_html") or "",
             "specs": p.get("specs") or {},
             "variants": p.get("variants") or [],
             "components": p.get("components") or [],
             "stock": p.get("stock"),
             "rating": p.get("rating"),
             "unit_price": p.get("unit_price"), "currency": p.get("currency"),
             "price_source": p.get("price_source")}
            for p in products
        ],
        "channel": body.get("channel"),
        "caliber_note": body.get("caliber_note"),
        **({"reconcile_note": body["_reconcile_note"]}
           if body.get("_reconcile_note") else {}),
    })
    if not products:
        record["reason"] = ("该渠道当前没有已上架且有零售价的商品"
                            "（不是取数失败）")
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(f"写入 {out}（{len(products)} 件商品，channel={record.get('channel')}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
