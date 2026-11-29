#!/usr/bin/env python3
"""anthropics/commerce-agents 的店面适配器（change commerce-agent-bridge）。

把它的 `StorefrontBackend` 接到我们真实运行的 ACP/店面接口上：
  search_products / get_product_details → /shop/{t}/products
  cart（get/add/update/remove）        → /acp/carts（服务端取价，内存购物车）
  get_preferences                       → 最小 profile（无账号体系，只有 session.user_id）
  checkout_handoff                      → 店面页地址（预付：付款指引在页面/商家侧完成）

依赖：commerce-agents 的 shopping-agent-core（非 PyPI；从仓库
`pip install -e commerce-common -e shopping-agent/core`）。
大小写/字段以该接口为准；我们没有变体族，所以每个商品都是 plain product。

诚实边界：本适配器**不代收资金**，checkout 只把用户带回店面完成预付；merchant agent
的 `MerchantBackend` 尚未实现（我们的商家面是订单/到账/装修，与它的分析/目录模型不同）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from shopping_agent.backend import StorefrontBackend
from datetime import datetime, timezone

from shopping_agent.types import (
    Cart,
    CartItem,
    CheckoutHandoff,
    FulfillmentOption,
    Order,
    OrderItem,
    OrderStatus,
    Policy,
    Product,
    ProductDetails,
    SearchFilters,
    ShoppingSessionContext,
    UserPreferences,
)


class StoreUnavailable(RuntimeError):
    pass


def _req(method: str, url: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"content-type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise StoreUnavailable(f"{method} {url} → {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise StoreUnavailable(f"{method} {url} 连不上：{exc}") from exc


class FindDataStorefront(StorefrontBackend):
    """一个租户一家店；`api_base` 是店面的 API 基址（含 /shop-api 前缀时也支持）。"""

    def __init__(self, api_base: str, tenant: str,
                 storefront_base: str | None = None):
        self._api = api_base.rstrip("/")
        self._tenant = tenant
        self._storefront = (storefront_base or api_base).rstrip("/")
        self._carts: dict[str, str] = {}   # user_id → ACP cart id

    # ---- 基础 ----
    def _shop(self, path: str) -> str:
        return f"{self._api}/shop/{self._tenant}{path}"

    def _products(self) -> list[dict[str, Any]]:
        body = _req("GET", self._shop("/products?limit=500"))
        return body.get("data") or []

    def _to_product(self, p: dict[str, Any]) -> Product:
        return Product(product_id=str(p.get("productId")),
                       title=str(p.get("title") or p.get("productId")),
                       price=float(p.get("unit_price") or 0),
                       currency=str(p.get("currency") or "CNY"),
                       category=p.get("category"),
                       image_url=(p.get("images") or [None])[0],
                       in_stock=True,
                       short_description=p.get("category"))

    # ---- 目录 ----
    async def search_products(self, session: ShoppingSessionContext, query: str,
                              filters: SearchFilters | None = None,
                              limit: int = 8) -> list[Product]:
        items = self._products()
        needle = (query or "").strip().lower()
        cat = (filters.category if filters else None) or ""
        out: list[Product] = []
        for p in items:
            hay = f"{p.get('title','')} {p.get('category','')}".lower()
            if needle and needle not in hay:
                continue
            if cat and (p.get("category") or "") != cat:
                continue
            price = float(p.get("unit_price") or 0)
            if filters and filters.min_price is not None and price < filters.min_price:
                continue
            if filters and filters.max_price is not None and price > filters.max_price:
                continue
            out.append(self._to_product(p))
        out.sort(key=lambda x: x.price)
        return out[:limit]

    async def get_product_details(self, session: ShoppingSessionContext,
                                  product_id: str) -> ProductDetails | None:
        for p in self._products():
            if str(p.get("productId")) == product_id:
                base = self._to_product(p)
                return ProductDetails(**base.model_dump(),
                                      long_description=base.short_description,
                                      specs={"类目": base.category or ""})
        return None

    # ---- 购物车（ACP carts；服务端取价）----
    async def _cart(self, session: ShoppingSessionContext) -> dict[str, Any]:
        cid = self._carts.get(session.user_id)
        if cid:
            try:
                return _req("GET", self._shop(f"/acp/carts/{cid}"))["data"]
            except StoreUnavailable:
                self._carts.pop(session.user_id, None)
        # ACP create 需要非空行；空车用本地空视图表示，首次加购时才建 cart
        return {"id": "", "line_items": [], "currency": "CNY", "totals": []}

    def _to_cart(self, view: dict[str, Any]) -> Cart:
        return Cart(items=[CartItem(product_id=str(ln["item_id"]),
                                    title=str(ln["item_id"]),
                                    price=float(ln.get("unit_amount", 0)) / 100,
                                    quantity=int(ln.get("quantity", 1)))
                           for ln in view.get("line_items") or []],
                    currency=str(view.get("currency") or "CNY"))

    async def get_cart(self, session: ShoppingSessionContext) -> Cart:
        return self._to_cart(await self._cart(session))

    async def _write_cart(self, session: ShoppingSessionContext,
                          lines: list[dict[str, Any]]) -> Cart:
        cid = self._carts.get(session.user_id)
        if not lines:
            if cid:
                try:
                    _req("POST", self._shop(f"/acp/carts/{cid}/cancel"))
                finally:
                    self._carts.pop(session.user_id, None)
            return Cart()
        if cid:
            view = _req("PUT", self._shop(f"/acp/carts/{cid}"),
                        {"line_items": lines})["data"]
        else:
            view = _req("POST", self._shop("/acp/carts"),
                        {"line_items": lines})["data"]
            self._carts[session.user_id] = view["id"]
        return self._to_cart(view)

    async def add_to_cart(self, session: ShoppingSessionContext, product_id: str,
                          quantity: int) -> Cart:
        cart = await self._cart(session)
        lines = [{"item_id": ln["item_id"], "quantity": ln["quantity"]}
                 for ln in cart.get("line_items") or []]
        hit = next((ln for ln in lines if ln["item_id"] == product_id), None)
        if hit:
            hit["quantity"] += quantity
        else:
            lines.append({"item_id": product_id, "quantity": quantity})
        return await self._write_cart(session, lines)

    async def update_cart_item(self, session: ShoppingSessionContext,
                               product_id: str, quantity: int) -> Cart:
        cart = await self._cart(session)
        lines = [{"item_id": ln["item_id"], "quantity": ln["quantity"]}
                 for ln in cart.get("line_items") or []]
        for ln in lines:
            if ln["item_id"] == product_id:
                ln["quantity"] = quantity
        return await self._write_cart(session, lines)

    async def remove_from_cart(self, session: ShoppingSessionContext,
                               product_id: str) -> Cart:
        cart = await self._cart(session)
        lines = [{"item_id": ln["item_id"], "quantity": ln["quantity"]}
                 for ln in cart.get("line_items") or []
                 if ln["item_id"] != product_id]
        return await self._write_cart(session, lines)

    # ---- 订单与政策 ----
    async def get_orders(self, session: ShoppingSessionContext,
                         limit: int = 5) -> list[Order]:
        # 我们不做买家账号体系：订单按不透明单号持有，无法按 user_id 列单。
        return []

    async def get_order(self, session: ShoppingSessionContext,
                        order_id: str) -> Order | None:
        try:
            d = _req("GET", self._shop(f"/orders/{order_id}"))["data"]
        except StoreUnavailable:
            return None
        day = (d.get("ordered_at") or "")
        try:
            placed = datetime.fromisoformat(day)
        except ValueError:
            placed = datetime.now(timezone.utc)
        items = [OrderItem(product_id=str(ln.get("product")),
                           title=str(ln.get("product")),
                           quantity=int(float(ln.get("qty") or 1)),
                           price=float(ln.get("unit_price") or 0))
                 for ln in d.get("lines") or []]
        raw = d.get("status")
        status = (OrderStatus.CANCELLED if raw == "cancelled"
                  else OrderStatus.SHIPPED if raw == "confirmed"
                  else OrderStatus.PROCESSING)
        return Order(order_id=str(d.get("order_ref")), status=status,
                     placed_at=placed, items=items,
                     total=float(d.get("amount_total") or 0),
                     currency=str(d.get("currency") or "CNY"))

    async def search_policies(self, session: ShoppingSessionContext,
                              query: str) -> list[Policy]:
        body = _req("GET", self._shop("/payment-instructions")).get("data") or {}
        text = body.get("instructions") or ""
        out = []
        if text and (not query or any(w in text for w in (query, "付款", "支付", "转账"))):
            out.append(Policy(policy_id="payment", title="付款方式",
                              category="payment", content=text))
        return out

    async def get_fulfillment_options(self, session: ShoppingSessionContext,
                                      product_ids: list[str]) -> list[FulfillmentOption]:
        # 预付 + 商家自有履约：没有可选择/可报价的配送选项（到付/自提由商家线下约定）。
        return []

    # ---- 顾客上下文与结账 ----
    async def get_preferences(self, session: ShoppingSessionContext) -> UserPreferences:
        return UserPreferences(user_id=session.user_id,
                               preferences={"store": self._tenant})

    async def checkout_handoff(self, session: ShoppingSessionContext,
                               cart: Cart) -> list[CheckoutHandoff]:
        # 预付单在店面页完成：付款指引由商家声明，平台不经手资金。
        return [CheckoutHandoff(
            url=f"{self._storefront}/shop/{self._tenant}/",
            label="到店面完成预付下单",
            seller=self._tenant)]


# =====================================================================
# MerchantBackend：只映射我们真实拥有的系统（订单/商品/付款指引），
# 目录编辑/库存/定价/促销没有暂存车道 —— 一律 ChangeNotApplicable，
# 不假装能改、更不写任何东西。
# =====================================================================
from merchant_agent.backend import MerchantBackend  # noqa: E402
from merchant_agent.changes import ChangeNotApplicable  # noqa: E402
from datetime import datetime
from merchant_agent.types import (  # noqa: E402
    BusinessSnapshot,
    ChangeItem,
    ChangeKind,
    ChangeStatus,
    Listing,
    ListingDetails,
    ListingFilters,
    MerchantSessionContext,
    MetricPoint,
    MetricSeries,
    StagedChange,
)


class FindDataMerchant(MerchantBackend):
    """商家面适配器：读订单/商品/付款指引；所有写操作如实拒绝。"""

    def __init__(self, api_base: str, tenant: str, merchant_token: str,
                 channel: str = "retail-online"):
        self._api = api_base.rstrip("/")
        self._tenant = tenant
        self._token = merchant_token
        self._channel = channel

    def _req(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-ERP-Tenant": self._tenant,
                   "X-ERP-Merchant-Token": self._token}
        if data:
            headers["content-type"] = "application/json"
        req = urllib.request.Request(
            f"{self._api}/shop/{self._tenant}{path}", data=data,
            headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise StoreUnavailable(f"{method} {path} → {exc.code}") from exc

    def _orders(self) -> list[dict[str, Any]]:
        out, offset = [], 0
        while True:
            body = self._req("GET", f"/merchant/orders?limit=500&offset={offset}")
            out.extend(body.get("data") or [])
            if not body.get("truncated") or len(out) >= 2000:
                return out
            offset += 500

    async def get_business_snapshot(self, session: MerchantSessionContext,
                                    period: str | None = None) -> BusinessSnapshot:
        orders = self._orders()
        sales = sum(float(o.get("amount_total") or 0) for o in orders)
        count = len(orders)
        return BusinessSnapshot(
            period=period or "all", sales=sales, orders=count,
            average_order_value=(sales / count) if count else None,
            currency=(orders[0].get("currency") if orders else "CNY"),
            note="无流量/转化数据源；仅订单事实")

    async def query_metrics(self, session: MerchantSessionContext, metric: str,
                            period: str | None = None, granularity: str = "day",
                            segment: str | None = None) -> MetricSeries:
        orders = self._orders()
        by_day: dict[str, float] = {}
        for o in orders:
            day = str(o.get("ordered_at") or "")
            val = float(o.get("amount_total") or 0) if metric == "sales" else 1.0
            by_day[day] = by_day.get(day, 0.0) + val
        points = [MetricPoint(date=d, value=v) for d, v in sorted(by_day.items()) if d]
        return MetricSeries(metric=metric, granularity=granularity,
                            period=period, segment=segment, points=points,
                            note=None if points else "该指标没有可用数据")

    async def get_campaign_performance(self, session: MerchantSessionContext,
                                       campaign_id: str | None = None) -> list:
        return []

    async def search_listings(self, session: MerchantSessionContext, query: str,
                              filters: ListingFilters | None = None,
                              limit: int = 8) -> list[Listing]:
        body = _req("GET", f"{self._api}/shop/{self._tenant}/products?limit=500")
        needle = (query or "").lower()
        out = []
        for p in body.get("data") or []:
            hay = f"{p.get('title','')} {p.get('category','')}".lower()
            if needle and needle not in hay:
                continue
            out.append(Listing(listing_id=str(p["productId"]),
                               title=str(p.get("title")),
                               price=float(p.get("unit_price") or 0),
                               currency=str(p.get("currency") or "CNY"),
                               category=p.get("category"),
                               short_description=p.get("category")))
        return out[:limit]

    async def get_listing(self, session: MerchantSessionContext,
                          listing_id: str) -> ListingDetails | None:
        for p in await self.search_listings(session, "", None, 500):
            if p.listing_id == listing_id:
                return ListingDetails(**p.model_dump())
        return None

    async def get_inventory_alerts(self, session: MerchantSessionContext) -> list:
        return []

    async def get_order_issues(self, session: MerchantSessionContext) -> list:
        return []

    async def get_pricing_context(self, session: MerchantSessionContext,
                                  listing_id: str):
        return None

    # ---- 暂存/审批（价格与上下架有真实车道；其余如实拒绝）----
    KIND_MAP = {"price": ChangeKind.PRICE_UPDATE,
                "listing": ChangeKind.LISTING_UPDATE}

    def _to_staged(self, row: dict) -> StagedChange:
        items = []
        for it in row.get("items") or []:
            if row.get("kind") == "price":
                items.append(ChangeItem(target=it.get("product_code", ""),
                                        field="price", after=it.get("price")))
            else:
                items.append(ChangeItem(target=it.get("product_code", ""),
                                        field="status", after=it.get("state")))
        status = {"staged": ChangeStatus.STAGED,
                  "applied": ChangeStatus.APPLIED,
                  "discarded": ChangeStatus.DISCARDED}.get(
                      row.get("status"), ChangeStatus.STAGED)
        return StagedChange(
            change_id=row["id"], kind=self.KIND_MAP.get(row.get("kind"),
                                                       ChangeKind.LISTING_UPDATE),
            status=status,
            summary=(row.get("note") or f"{row.get('kind')} 变更")[:200],
            items=items,
            created_at=datetime.fromisoformat(row["created_at"]),
            created_by=str(row.get("requested_by") or "merchant"))

    async def stage_price_update(self, session: MerchantSessionContext,
                                 items: list, note: str | None = None) -> StagedChange:
        rows = self._req("POST", "/merchant/changes", {
            "kind": "price",
            "items": [{"product_code": it.listing_id, "price": str(it.new_price),
                       "channel": self._channel} for it in items],
            "note": note, "requestedBy": session.operator})
        return self._to_staged(rows["data"])

    async def stage_listing_update(self, session: MerchantSessionContext,
                                   listing_id: str, fields: dict,
                                   note: str | None = None) -> StagedChange:
        status = str(fields.get("status") or "").lower()
        state = {"active": "active", "paused": "stop_selling"}.get(status)
        if state is None or set(fields) - {"status"}:
            raise ChangeNotApplicable(
                "本店只支持上下架（status=active/paused）的暂存；其它目录字段没有写车道")
        rows = self._req("POST", "/merchant/changes", {
            "kind": "listing",
            "items": [{"product_code": listing_id, "state": state}],
            "note": note, "requestedBy": session.operator})
        return self._to_staged(rows["data"])

    async def stage_inventory_action(self, *a, **k):
        raise ChangeNotApplicable("本店没有库存调整的暂存车道")

    async def stage_promotion(self, *a, **k):
        raise ChangeNotApplicable("本店没有促销的暂存车道")

    async def stage_campaign(self, *a, **k):
        raise ChangeNotApplicable("本店没有 campaign 的暂存车道")

    async def get_pending_changes(self, session: MerchantSessionContext) -> list:
        body = self._req("GET", "/merchant/changes?status=staged")
        return [self._to_staged(r) for r in body.get("data") or []]

    async def apply_change(self, session: MerchantSessionContext,
                           change_id: str) -> StagedChange:
        body = self._req("POST", f"/merchant/changes/{change_id}/apply",
                         {"decidedBy": session.operator})
        return self._to_staged(body["data"])

    async def discard_change(self, session: MerchantSessionContext, change_id: str,
                             actor_kind=None) -> StagedChange:
        body = self._req("POST", f"/merchant/changes/{change_id}/discard",
                         {"decidedBy": session.operator})
        return self._to_staged(body["data"])
