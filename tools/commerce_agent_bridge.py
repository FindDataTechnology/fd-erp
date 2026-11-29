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
        status = (OrderStatus.SHIPPED if d.get("status") == "confirmed"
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
