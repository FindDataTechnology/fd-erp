#!/usr/bin/env python3
"""商家控制台页生成（change merchant-storefront-console D1）。

一店一页，静态壳：**源码里没有任何令牌、订单或主题数据**——登录后由商家令牌取。
无第三方脚本/字体；样式沿用店面同一套纸墨变量。

与 `publish_storefront.py` 的关系：发布脚本逐店调用本模块，把控制台写到
`site/shop/<tenant>/merchant/index.html`。
"""
from __future__ import annotations

import html

CSS = """
:root{--paper:#f4efe3;--ink:#1f1a16;--ink2:#5a524a;--rule:#cbbfae;--accent:#8e2b24;
--serif:"Source Han Serif SC","Noto Serif SC","Songti SC",STSong,SimSun,Georgia,serif;
--sans:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:400 15px/1.65 var(--sans)}
.wrap{max-width:920px;margin:0 auto;padding:28px 18px 64px}
header{border-bottom:1px solid var(--rule);padding-bottom:14px;margin-bottom:20px;
display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
h1{font:600 24px/1.2 var(--serif);margin:0}
h2{font:600 17px/1.3 var(--serif);margin:0 0 8px}
.card{border:1px solid var(--rule);border-radius:3px;background:#fffdf8;padding:16px 18px;margin:16px 0}
.hint{color:var(--ink2);font-size:13px}
label{display:block;margin:8px 0 4px;font-size:13px;color:var(--ink2)}
input,select{width:100%;padding:8px 10px;border:1px solid var(--rule);border-radius:2px;
font:inherit;font-size:14px;background:var(--paper);color:var(--ink)}
.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.row3{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
button{padding:8px 14px;border:1px solid var(--accent);border-radius:2px;background:var(--accent);
color:var(--paper);font:inherit;font-size:14px;cursor:pointer}
button.ghost{background:transparent;color:var(--accent)}
.timeline{margin:6px 0 0;padding-left:18px;font-size:12px;color:#5a524a}
.low{background:#fff7e0}
button.linklike,.linklike{background:none;border:0;padding:0;color:var(--accent);
text-decoration:underline;font-size:13px;cursor:pointer}
#who a{font-size:13px;color:var(--accent);margin-right:12px}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--rule)}
th{color:var(--ink2);font-weight:600}
td.num{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums}
tr.sel{background:#f1e9da}
#err{color:#8e2b24;font-size:13px;margin-top:8px;white-space:pre-wrap}
#msg{color:var(--ink2);font-size:13px;margin-top:8px;white-space:pre-wrap}
[hidden]{display:none!important}
.preview{border:1px solid var(--rule);border-radius:3px;padding:14px 16px;margin-top:10px}
.preview iframe{width:100%;height:280px;border:1px solid var(--rule);border-radius:2px;
background:#fff;margin-top:8px;display:block}
.preview .p-price{font-family:var(--mono);font-size:22px;color:var(--preview-accent)}
.preview .p-btn{display:inline-block;margin-top:8px;padding:6px 12px;background:var(--preview-accent);
color:var(--preview-paper);border-radius:2px;font-size:13px}
.recent li{margin:4px 0}
@media (max-width:520px){.row,.row3{grid-template-columns:1fr}}
"""

SCRIPT = r"""
<script>
(function () {
  var API = (document.body.dataset.api || "").replace(/\/+$/, "");
  var tenant = document.body.dataset.tenant || "";
  var TOKEN_KEY = "shop:" + tenant + ":merchant-token";
  var $ = function (id) { return document.getElementById(id); };
  var token = "";
  try { token = sessionStorage.getItem(TOKEN_KEY) || ""; } catch (e) { token = ""; }
  var current = null, currentOrder = null;
  var catalog = {};   // 商品编码 → 名称（来自匿名读面，仅用于展示）

  function err(text) { $("err").textContent = text || ""; }
  function msg(text) { $("msg").textContent = text || ""; }

  function api(path, opts) {
    opts = opts || {};
    var headers = { "X-ERP-Merchant-Token": token,
                    "X-ERP-Tenant": tenant };
    if (opts.body) headers["content-type"] = "application/json";
    return fetch(API + "/shop/" + encodeURIComponent(tenant) + path, {
      method: opts.method || "GET",
      headers: headers,
      credentials: "omit",
      body: opts.body ? JSON.stringify(opts.body) : undefined
    }).then(function (res) {
      return res.json().then(function (b) { return [res, b]; });
    }).then(function (pair) {
      if (pair[0].status === 401) { logout(true); throw new Error("UNAUTHORIZED"); }
      return pair;
    });
  }

  function show(loggedIn) {
    $("login").hidden = loggedIn;
    $("console").hidden = !loggedIn;
    $("who").hidden = !loggedIn;
  }

  function logout(expired) {
    token = "";
    try { sessionStorage.removeItem(TOKEN_KEY); } catch (e) {}
    show(false);
    $("orders-body").textContent = "";
    $("order-detail").hidden = true;
    $("theme-form").hidden = true;
    err(expired ? "令牌无效或已过期，请重新粘贴。" : "");
  }

  var allOrders = [], page = 0, PAGE_SIZE = 20;
  function orderMatches(r, q, filter) {
    if (q && r.order_ref.toLowerCase().indexOf(q) === -1
        && String(r.buyer || "").toLowerCase().indexOf(q) === -1
        && String(r.phone || "").indexOf(q) === -1) return false;
    var from = $("orders-from").value, to = $("orders-to").value;
    if (from && (r.ordered_at || "") < from) return false;
    if (to && (r.ordered_at || "") > to) return false;
    if (filter === "awaiting") return r.payment_state !== "received";
    if (filter === "received") return r.payment_state === "received";
    if (filter === "unshipped") return r.fulfillment_state !== "handed_off";
    if (filter === "shipped") return r.fulfillment_state === "handed_off";
    return true;
  }
  function renderOrders() {
    var tbody = $("orders-body");
    var q = ($("orders-q").value || "").trim().toLowerCase();
    var filter = $("orders-filter").value;
    var matched = allOrders.filter(function (r) { return orderMatches(r, q, filter); });
    var pages = Math.max(1, Math.ceil(matched.length / PAGE_SIZE));
    if (page >= pages) page = pages - 1;
    if (page < 0) page = 0;
    tbody.textContent = "";
    var shown = 0;
    matched.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).forEach(function (r) {
      shown += 1;
      var tr = document.createElement("tr");
      var pick = document.createElement("td");
      var box = document.createElement("input");
      box.type = "checkbox"; box.value = r.order_ref;
      box.setAttribute("aria-label", "选择订单 " + r.order_ref);
      box.addEventListener("click", function (ev) { ev.stopPropagation(); });
      pick.appendChild(box); tr.appendChild(pick);
      [r.order_ref, r.ordered_at || "",
       r.amount_total + " " + r.currency +
         (r.refunded_total && r.refunded_total !== "0" ? "（已退 " + r.refunded_total + "）" : ""),
       (r.status === "cancelled" ? "已取消"
         : (r.payment_state === "received" ? "已到账" : "待付款")),
       (r.status === "cancelled" ? "—"
         : (r.fulfillment_state === "handed_off" ? "已移交履约" : "未发货"))].forEach(function (v, i) {
        var td = document.createElement("td");
        td.textContent = String(v);
        if (i === 2) td.className = "num";
        tr.appendChild(td);
      });
      tr.addEventListener("click", function () { openOrder(r.order_ref, tr); });
      tbody.appendChild(tr);
    });
    $("orders-count").textContent = shown + " / " + matched.length + "（共 " + allOrders.length + "）";
    var sum = { awaiting: 0, received_unshipped: 0, shipped: 0, canceled: 0 };
    allOrders.forEach(function (r) {
      if (r.status === "cancelled") { sum.canceled += 1; return; }
      if (r.payment_state !== "received") sum.awaiting += 1;
      else if (r.fulfillment_state === "handed_off") sum.shipped += 1;
      else sum.received_unshipped += 1;
    });
    $("orders-summary").textContent =
      "待付款 " + sum.awaiting + " · 已到账未发货 " + sum.received_unshipped +
      " · 已发货 " + sum.shipped + " · 已取消 " + sum.canceled;
    $("orders-page").textContent = "第 " + (page + 1) + " / " + pages + " 页";
    renderTrend();
    if (!allOrders.length) msg("暂无订单。");
  }
  function loadCatalog() {
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/products?limit=500")
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (body) {
        var rows = (body && body.data) || [];
        rows.forEach(function (p) { catalog[p.productId] = p.title || p.productId; });
        initContentEditor();
      }).catch(function () {});
  }
  function loadOrders() {
    err("");
    allOrders = [];
    function fetchPage(offset) {
      api("/merchant/orders?limit=500&offset=" + offset).then(function (pair) {
        var body = pair[1];
        if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
        allOrders = allOrders.concat(body.data || []);
        if (body.truncated && allOrders.length < 2000) { fetchPage(offset + 500); return; }
        page = 0; renderOrders();
      }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
    }
    fetchPage(0);
  }

  function openOrder(ref, tr) {
    err("");
    [].slice.call(document.querySelectorAll("#orders-body tr")).forEach(function (x) {
      x.classList.remove("sel");
    });
    if (tr) tr.classList.add("sel");
    current = ref;
    api("/orders/" + encodeURIComponent(ref)).then(function (pair) {
      var body = pair[1];
      if (!body.ok) { err(body.error && body.error.message); return; }
      var d = body.data;
      currentOrder = d;
      $("order-detail").hidden = false;
      $("det-ref").textContent = d.order_ref;
      $("det-state").textContent = (d.payment_state === "received" ? "已到账" : "待付款") +
        " / " + (d.status === "confirmed" ? "已确认履约" : "待确认") +
        "；金额 " + d.amount_total + " " + d.currency;
      $("pay-amount").value = d.amount_total;
      var shipEl = $("det-shipment");
      if (shipEl) {
        var st2 = d.shipment
          ? "物流：" + (d.shipment.carrier || "") + " · " + (d.shipment.tracking_no || "")
          : (d.status === "confirmed" ? "物流：待发货" : "物流：确认后可发货");
        if (Array.isArray(d.timeline) && d.timeline.length) {
          var tl = document.createElement("ul"); tl.className = "timeline";
          d.timeline.forEach(function (it) {
            var li = document.createElement("li");
            li.textContent = it.kind + " · " + (it.status || "") +
              (it.by ? " · " + it.by : "") +
              (it.amount ? " · " + it.amount : "") +
              (it.carrier ? " · " + it.carrier + " " + (it.tracking_no || "") : "") +
              (it.reason ? " · " + it.reason : "");
            tl.appendChild(li);
          });
          shipEl.parentNode.appendChild(tl);
        }
        if (d.receipt_state === "received") st2 += " · 买家已收货";
        if (d.return_state === "requested") st2 += " · 退货申请：" + (d.return_reason || "");
        if (d.return_state === "approved") st2 += " · 退货已批准" + (d.return_reason ? "：" + d.return_reason : "");
        if (d.return_state === "rejected") st2 += " · 退货已驳回" + (d.return_reason ? "：" + d.return_reason : "");
        shipEl.textContent = st2;
        if (d.return_state === "requested") {
          function decideReturn(dec) {
            var why = window.prompt(dec === "approved" ? "批准理由（可空）" : "驳回理由", "");
            if (why === null) return;
            api("/merchant/orders/" + encodeURIComponent(d.order_ref) + "/return/decide",
                { method: "POST", body: { decision: dec, reason: why || "" } })
              .then(function () { openOrder(current, null); });
          }
          var wrap = document.createElement("p");
          var okb = document.createElement("button"); okb.type = "button"; okb.className = "ghost"; okb.textContent = "批准退货";
          okb.addEventListener("click", function () { decideReturn("approved"); });
          var nob = document.createElement("button"); nob.type = "button"; nob.className = "ghost"; nob.textContent = "驳回退货";
          nob.addEventListener("click", function () { decideReturn("rejected"); });
          wrap.appendChild(okb); wrap.appendChild(nob); shipEl.parentNode.appendChild(wrap);
        }
        if (d.return_state === "approved") {
          var rbtn = document.createElement("button"); rbtn.type = "button"; rbtn.className = "ghost";
          rbtn.textContent = "登记退款（按应付）";
          rbtn.addEventListener("click", function () {
            var remain = Math.max(0, (parseFloat(d.amount_total) || 0)
              - (parseFloat(d.refunded_total) || 0));
            if (remain <= 0) { msg("已全额退款"); return; }
            var proof = window.prompt("凭据引用（银行流水 / 转账回单号）", "");
            if (!proof) return;
            api("/merchant/orders/" + encodeURIComponent(d.order_ref) + "/refund",
                { method: "POST", body: { amount: String(Math.round(remain * 100) / 100),
                                          proofRef: proof } })
              .then(function (pair) {
                var b = pair[1];
                if (!b.ok) { err((b.error && b.error.message) || "退款失败"); return; }
                msg("已登记退款 " + b.data.amount);
                openOrder(d.order_ref, null);
              });
          });
          shipEl.parentNode.appendChild(rbtn);
        }
      }
      var lines = $("det-lines");
      lines.textContent = "";
      (d.lines || []).forEach(function (ln) {
        var tr2 = document.createElement("tr");
        [catalog[ln.product] || ln.product, String(ln.qty), ln.unit_price + " " + ln.currency,
         ln.line_total + " " + ln.currency].forEach(function (v, i) {
          var td = document.createElement("td");
          td.textContent = String(v);
          if (i > 1) td.className = "num";
          tr2.appendChild(td);
        });
        lines.appendChild(tr2);
      });
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") err(String(e)); });
  }

  function login() {
    var val = ($("token-input").value || "").trim();
    if (!val) { err("请粘贴商家令牌。"); return; }
    token = val;
    try { sessionStorage.setItem(TOKEN_KEY, token); } catch (e) {}
    api("/merchant/orders?limit=1").then(function (pair) {
      if (!pair[1].ok) { logout(true); return; }
      show(true); $("token-input").value = ""; loadCatalog(); loadOrders(); loadTheme(); loadChanges(); loadFunnel(); loadCoupons(); loadStock(); loadStockHistory(); loadPromos(); loadReviewsConsole(); loadShopCtl(); loadReports(); loadQuestionsConsole();
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") err(String(e)); });
  }

  // ---- 装修 ----
  var THEME = { preset: "wholesale", tokens: {}, source: "" };
  function applyPreview() {
    var frame = $("theme-preview");
    if (frame && frame.contentWindow) {
      try {
        frame.contentWindow.postMessage({ type: "shop-theme-preview", theme: collectTheme() },
                                        location.origin);
      } catch (e) {}
    }
    var root = document.documentElement.style;
    root.setProperty("--preview-paper", $("t-paper").value || "#f4efe3");
    root.setProperty("--preview-accent", $("t-accent").value || "#8e2b24");
    $("t-source").textContent = THEME.source === "file" ? "当前来自：控制台保存"
      : THEME.source === "env" ? "当前来自：部署配置" : "当前来自：系统默认";
  }
  function loadTheme() {
    api("/merchant/theme").then(function (pair) {
      var body = pair[1];
      if (!body.ok) { err(body.error && body.error.message); return; }
      var t = body.data.theme;
      THEME = { preset: t.preset, tokens: t.tokens, source: t.source };
      $("theme-form").hidden = false;
      $("t-preset").value = t.preset;
      $("t-paper").value = t.tokens.paper;
      $("t-ink").value = t.tokens.ink;
      $("t-accent").value = t.tokens.accent;
      $("t-font").value = t.tokens.font;
      $("t-density").value = t.tokens.density;
      applyPreview();
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") err(String(e)); });
  }
  function collectTheme() {
    return { preset: $("t-preset").value,
             tokens: { paper: $("t-paper").value.trim(),
                       ink: $("t-ink").value.trim(),
                       accent: $("t-accent").value.trim(),
                       font: $("t-font").value,
                       density: $("t-density").value } };
  }
  function resetTheme() {
    err(""); msg("恢复中…");
    api("/merchant/theme", { method: "DELETE" }).then(function (pair) {
      var body = pair[1];
      if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
      THEME.source = body.data.theme.source;
      loadTheme();
      msg(body.data.deleted ? "已删除本店保存的装修，回到部署主题。"
          : "本店没有保存过的装修，当前就是部署主题。");
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }
  function setRange(days) {
    var to = new Date();
    var pad = function (n) { return n < 10 ? "0" + n : "" + n; };
    var fmt = function (d) {
      return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
    };
    $("orders-to").value = fmt(to);
    if (days === 0) { $("orders-from").value = fmt(to); }
    else if (days > 0) {
      var from = new Date(to.getTime() - (days - 1) * 86400000);
      $("orders-from").value = fmt(from);
    } else { $("orders-from").value = ""; $("orders-to").value = ""; }
    page = 0; renderOrders();
  }
  function saveTheme() {
    err(""); msg("保存中…");
    api("/merchant/theme", { method: "PUT", body: collectTheme() }).then(function (pair) {
      var body = pair[1];
      if (!body.ok) {
        msg("");
        var problems = (body.error && body.error.detail && body.error.detail.problems) || [];
        err((body.error && body.error.message) + (problems.length ? "\n" + problems.join("\n") : ""));
        return;
      }
      THEME.source = body.data.theme.source;
      applyPreview();
      msg("已保存。店面刷新即生效（无需重新发布页面）。");
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }

  // ---- 到账与确认 ----
  function recordPayment() {
    if (!current) return;
    var amount = ($("pay-amount").value || "").trim();
    var proof = ($("pay-proof").value || "").trim();
    if (!proof) { err("登记到账必须填写凭据引用（银行流水/平台回单号）。"); return; }
    err(""); msg("登记中…");
    api("/merchant/orders/" + encodeURIComponent(current) + "/payment", {
      method: "POST", body: { amount: amount, proofRef: proof }
    }).then(function (pair) {
      var body = pair[1];
      if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
      msg(body.data.duplicate ? "该笔已登记过（幂等命中）。" : "已登记到账。");
      $("pay-proof").value = "";
      loadOrders(); openOrder(current, null);
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }
  function confirmOrder() {
    if (!current) return;
    err(""); msg("确认中…");
    api("/merchant/orders/" + encodeURIComponent(current) + "/confirm", { method: "POST" })
      .then(function (pair) {
        var body = pair[1];
        if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
        msg(body.data.duplicate ? "该单已确认（幂等命中）。"
            : ("已确认并移交履约：" + (body.data.handoff_ref || "")));
        loadOrders(); openOrder(current, null);
      }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }

  function recordShipment() {
    if (!current) return;
    var carrier = ($("ship-carrier").value || "").trim();
    var tracking = ($("ship-tracking").value || "").trim();
    var out = $("ship-result");
    if (!carrier || !tracking) { if (out) out.textContent = "需填承运商与运单号。"; return; }
    api("/merchant/orders/" + encodeURIComponent(current) + "/shipment", {
      method: "POST", body: { carrier: carrier, trackingNo: tracking }
    }).then(function (pair) {
      var body = pair[1];
      if (out) out.textContent = body.ok
        ? (body.data.duplicate ? "已登记过（幂等命中）。" : "已登记发货。")
        : ((body.error && body.error.message) || "登记失败");
      if (body.ok) { openOrder(current, null); }
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED" && out) out.textContent = String(e); });
  }

  // ---- 转化漏斗 ----
  function loadFunnel() {
    api("/merchant/analytics").then(function (pair) {
      var body = pair[1];
      var tb = $("funnel-body"), sum = $("funnel-summary");
      if (!tb) return;
      tb.textContent = "";
      if (!body.ok) { if (sum) sum.textContent = "漏斗不可用：" + ((body.error && body.error.message) || ""); return; }
      var f = body.data.funnel || {};
      var labels = { page_view: "浏览", product_view: "商品查看",
                     cart_add: "加入购物车", checkout_start: "开始结账" };
      Object.keys(labels).forEach(function (k) {
        var tr = document.createElement("tr");
        var a = document.createElement("td"); a.textContent = labels[k];
        var b = document.createElement("td"); b.className = "num";
        b.textContent = String((f.counts || {})[k] || 0);
        tr.appendChild(a); tr.appendChild(b); tb.appendChild(tr);
      });
      var tr2 = document.createElement("tr");
      var o1 = document.createElement("td"); o1.textContent = "下单";
      var o2 = document.createElement("td"); o2.className = "num"; o2.textContent = String(f.order_count || 0);
      tr2.appendChild(o1); tr2.appendChild(o2); tb.appendChild(tr2);
      if (sum) sum.textContent = f.has_data
        ? ("下单转化率（结账→浏览）：" + (f.conversion == null ? "—" : (f.conversion * 100).toFixed(1) + "%"))
        : "今日暂无流量事件。";
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { var s = $("funnel-summary"); if (s) s.textContent = String(e); } });
  }

  // ---- 营收/订单趋势（近 14 天，按下单日期聚合；无数据如实 0）----
  function renderTrend() {
    var tb = $("trend-body"), sum = $("trend-summary");
    if (!tb) return;
    var byDay = {}, cur = "";
    allOrders.forEach(function (o) {
      var d = String(o.ordered_at || "").slice(0, 10);
      if (!d) return;
      var b = byDay[d] || { n: 0, amt: 0 };
      b.n += 1; b.amt += parseFloat(o.amount_total) || 0;
      byDay[d] = b; cur = o.currency || cur;
    });
    var days = [];
    var now = new Date();
    for (var i = 13; i >= 0; i--) {
      var t = new Date(now.getTime() - i * 86400000);
      days.push(t.toISOString().slice(0, 10));
    }
    tb.textContent = "";
    var totalN = 0, totalAmt = 0;
    days.forEach(function (d) {
      var b = byDay[d] || { n: 0, amt: 0 };
      totalN += b.n; totalAmt += b.amt;
      var tr = document.createElement("tr");
      var c1 = document.createElement("td"); c1.textContent = d;
      var c2 = document.createElement("td"); c2.className = "num"; c2.textContent = String(b.n);
      var c3 = document.createElement("td"); c3.className = "num";
      c3.textContent = (Math.round(b.amt * 100) / 100) + " " + cur;
      tr.appendChild(c1); tr.appendChild(c2); tr.appendChild(c3); tb.appendChild(tr);
    });
    if (sum) {
      sum.textContent = totalN
        ? ("近 14 天：" + totalN + " 单 / " + (Math.round(totalAmt * 100) / 100) + " " + cur)
        : "近 14 天无订单。";
    }
  }

  // ---- 优惠券管理 ----
  function loadCoupons() {
    api("/merchant/coupons").then(function (pair) {
      var body = pair[1], tb = $("cp-body"), res = $("cp-result");
      if (!tb) return;
      tb.textContent = "";
      if (!body.ok) { if (res) res.textContent = "券不可用：" + ((body.error && body.error.message) || ""); return; }
      (body.data.coupons || []).forEach(function (c) {
        var tr = document.createElement("tr");
        [c.code, c.kind, c.value, c.min_total || "0", c.valid_to || "—",
         (c.used_count || 0) + "/" + (c.max_uses || "∞"),
         c.active ? "启用" : "停用"].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = String(v); tr.appendChild(td);
        });
        var td = document.createElement("td"), b = document.createElement("button");
        b.type = "button"; b.className = "ghost"; b.textContent = c.active ? "停用" : "启用";
        b.addEventListener("click", function () { toggleCoupon(c.code, !c.active); });
        td.appendChild(b); tr.appendChild(td); tb.appendChild(tr);
      });
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { var r = $("cp-result"); if (r) r.textContent = String(e); } });
  }
  function toggleCoupon(code, active) {
    api("/merchant/coupons/" + encodeURIComponent(code) + "/active",
        { method: "POST", body: { active: active } }).then(function (pair) {
      var b = pair[1], r = $("cp-result");
      if (r) r.textContent = b.ok ? "已更新" : ((b.error && b.error.message) || "失败");
      if (b.ok) loadCoupons();
    });
  }
  function createCoupon() {
    var code = ($("cp-code").value || "").trim();
    var value = ($("cp-value").value || "").trim();
    var r = $("cp-result");
    if (!code || !value) { if (r) r.textContent = "需填码与值"; return; }
    var body = { code: code, kind: $("cp-kind").value, value: value };
    var mt = ($("cp-min").value || "").trim(); if (mt) body.min_total = mt;
    var vt = ($("cp-valid").value || "").trim(); if (vt) body.valid_to = vt;
    var mx = ($("cp-max").value || "").trim(); if (mx) body.max_uses = parseInt(mx, 10) || 0;
    api("/merchant/coupons", { method: "POST", body: body }).then(function (pair) {
      var b = pair[1];
      if (r) r.textContent = b.ok ? ("已建 " + b.data.code) : ((b.error && b.error.message) || "失败");
      if (b.ok) {
        ["cp-code", "cp-value", "cp-min", "cp-valid", "cp-max"].forEach(function (id) { $(id).value = ""; });
        loadCoupons();
      }
    });
  }

  // ---- 商品内容编辑器 ----
  function initContentEditor() {
    var sel = $("ct-product"); if (!sel) return;
    sel.textContent = "";
    Object.keys(catalog).forEach(function (id) {
      var o = document.createElement("option"); o.value = id;
      o.textContent = id + " " + catalog[id]; sel.appendChild(o);
    });
    sel.addEventListener("change", function () { fillContent(sel.value); });
    if (sel.value) fillContent(sel.value);
  }
  function fillContent(code) {
    if (!code) return;
    api("/products/" + encodeURIComponent(code)).then(function (pair) {
      var b = pair[1]; if (!b.ok) return; var d = b.data;
      $("ct-name").value = d.title || "";
      $("ct-desc").value = d.description || "";
      var specs = d.specs || {};
      $("ct-specs").value = Object.keys(specs).map(function (k) { return k + "=" + specs[k]; }).join("\n");
      $("ct-variants").value = (d.variants && d.variants.length)
        ? JSON.stringify(d.variants.map(function (v) { return { id: v.id, label: v.label, price: v.price }; }), null, 1) : "";
      $("ct-images").value = (d.images || []).join("\n");
    });
  }
  function stageContent() {
    var code = $("ct-product").value, r = $("ct-result");
    if (!code) { if (r) r.textContent = "先选商品"; return; }
    var it = { product_code: code, name: ($("ct-name").value || "").trim(),
               description: $("ct-desc").value || "" };
    var specs = {};
    ($("ct-specs").value || "").split("\n").forEach(function (line) {
      var i = line.indexOf("="); if (i > 0) { specs[line.slice(0, i).trim()] = line.slice(i + 1).trim(); }
    });
    it.specs = specs;
    var vt = ($("ct-variants").value || "").trim();
    if (vt) { try { it.variants = JSON.parse(vt); } catch (e) { if (r) r.textContent = "变体 JSON 不合法"; return; } }
    else { it.variants = []; }
    it.images = ($("ct-images").value || "").split("\n").map(function (s) { return s.trim(); }).filter(Boolean);
    api("/merchant/changes", { method: "POST", body: { kind: "content", items: [it], note: "内容编辑" } })
      .then(function (pair) {
        var b = pair[1];
        if (r) r.textContent = b.ok ? ("已暂存 " + (b.data.id || "") + "，请到「变更审批」应用")
                                     : ((b.error && b.error.message) || "暂存失败");
        if (b.ok) loadChanges();
      });
  }

  function uploadImage(file) {
    var msg = $("ct-upmsg");
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) { if (msg) msg.textContent = "超过 2MiB"; return; }
    var rd = new FileReader();
    rd.onload = function () {
      var s = String(rd.result || ""), i = s.indexOf(",");
      if (i < 0) { if (msg) msg.textContent = "读取失败"; return; }
      api("/merchant/media", { method: "POST", body: { filename: file.name, dataBase64: s.slice(i + 1) } })
        .then(function (pair) {
          var b = pair[1];
          if (msg) msg.textContent = b.ok ? ("已上传 " + b.data.name) : ((b.error && b.error.message) || "上传失败");
          if (b.ok) { var ta = $("ct-images"); ta.value = (ta.value ? ta.value + "\n" : "") + b.data.url; }
        });
    };
    rd.readAsDataURL(file);
  }

  // ---- 库存 ----
  function loadStock() {
    var tb = $("stock-body"); if (!tb) return;
    Promise.all([
      api("/merchant/stock"),
      api("/products?limit=500")
    ]).then(function (pairs) {
      var smap = (pairs[0][1].ok && pairs[0][1].data.stock) || {};
      var prods = (pairs[1][1].ok && pairs[1][1].data) || [];
      tb.textContent = "";
      function row(code, vid, label) {
        var tr = document.createElement("tr");
        var c1 = document.createElement("td"); c1.textContent = code;
        var c2 = document.createElement("td"); c2.textContent = label || "（基础）";
        var c3 = document.createElement("td");
        var inp = document.createElement("input"); inp.type = "number"; inp.min = "0";
        var key = vid ? code + "::" + vid : code;
        inp.dataset.code = code; if (vid) inp.dataset.variant = vid;
        if (smap[key] != null) inp.value = String(smap[key]);
        if (smap[key] != null && smap[key] <= 5) tr.className = "low";
        inp.placeholder = "不跟踪";
        c3.appendChild(inp);
        tr.appendChild(c1); tr.appendChild(c2); tr.appendChild(c3); tb.appendChild(tr);
      }
      prods.forEach(function (p) {
        row(p.productId, null, "");
        (p.variants || []).forEach(function (v) { row(p.productId, v.id, v.label); });
      });
    }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { var m = $("stock-msg"); if (m) m.textContent = String(e); } });
  }
  function saveStock() {
    var tb = $("stock-body"), msg = $("stock-msg");
    if (!tb) return;
    var items = [];
    [].slice.call(tb.querySelectorAll("input")).forEach(function (inp) {
      var v = (inp.value || "").trim();
      var it = { code: inp.dataset.code };
      if (inp.dataset.variant) it.variant_id = inp.dataset.variant;
      if (v === "") { it.qty = null; }
      else {
        var n = parseInt(v, 10);
        if (isNaN(n) || n < 0) return;
        it.qty = n;
      }
      items.push(it);
    });
    api("/merchant/stock", { method: "PUT", body: { items: items } }).then(function (pair) {
      var b = pair[1];
      if (msg) msg.textContent = b.ok ? "已保存" : ((b.error && b.error.message) || "保存失败");
      if (b.ok) loadStock();
    });
  }

  // ---- 自动满减 ----
  function loadPromos() {
    api("/merchant/promos").then(function (pair) {
      var b = pair[1], tb = $("pr-body"); if (!tb) return;
      tb.textContent = "";
      if (!b.ok) { var r = $("pr-result"); if (r) r.textContent = (b.error && b.error.message) || "读取失败"; return; }
      (b.data.promos || []).forEach(function (p) {
        var tr = document.createElement("tr");
        if (p.active) {} 
        [p.threshold, p.reduce, p.valid_to || "—", p.active ? "启用" : "停用"].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = String(v); tr.appendChild(td);
        });
        var td = document.createElement("td"), btn = document.createElement("button");
        btn.type = "button"; btn.className = "ghost"; btn.textContent = p.active ? "停用" : "启用";
        btn.addEventListener("click", function () { togglePromo(p.id, !p.active); });
        td.appendChild(btn); tr.appendChild(td); tb.appendChild(tr);
      });
    }).catch(function () {});
  }
  function togglePromo(id, active) {
    api("/merchant/promos/" + encodeURIComponent(id) + "/active",
        { method: "POST", body: { active: active } }).then(function (pair) {
      var b = pair[1]; var r = $("pr-result");
      if (r) r.textContent = b.ok ? "已更新" : ((b.error && b.error.message) || "失败");
      if (b.ok) loadPromos();
    });
  }
  function createPromo() {
    var th = ($("pr-th").value || "").trim(), red = ($("pr-red").value || "").trim();
    var r = $("pr-result");
    if (!th || !red) { if (r) r.textContent = "需填满与减"; return; }
    var body = { threshold: th, reduce: red };
    var vt = ($("pr-valid").value || "").trim(); if (vt) body.valid_to = vt;
    api("/merchant/promos", { method: "POST", body: body }).then(function (pair) {
      var b = pair[1];
      if (r) r.textContent = b.ok ? ("已建 " + (b.data.id || "")) : ((b.error && b.error.message) || "失败");
      if (b.ok) { $("pr-th").value = ""; $("pr-red").value = ""; loadPromos(); }
    });
  }

  // ---- 评价管理 ----
  function loadReviewsConsole() {
    api("/merchant/reviews").then(function (pair) {
      var b = pair[1], tb = $("rv-body"); if (!tb) return;
      tb.textContent = "";
      if (!b.ok) return;
      (b.data.reviews || []).slice(-50).reverse().forEach(function (r) {
        var tr = document.createElement("tr");
        [r.product_code, "★" + r.rating, r.text || "", String(r.created_at).slice(0, 10), r.status || "approved"].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = String(v); tr.appendChild(td);
        });
        var td = document.createElement("td");
        if ((r.status || "approved") !== "approved") {
          var ok = document.createElement("button"); ok.type = "button"; ok.className = "ghost"; ok.textContent = "批准";
          ok.addEventListener("click", function () {
            api("/merchant/reviews/" + encodeURIComponent(r.id) + "/approve", { method: "POST" })
              .then(function () { loadReviewsConsole(); });
          });
          td.appendChild(ok);
          var no = document.createElement("button"); no.type = "button"; no.className = "ghost"; no.textContent = "驳回";
          no.addEventListener("click", function () {
            api("/merchant/reviews/" + encodeURIComponent(r.id) + "/reject", { method: "POST" })
              .then(function () { loadReviewsConsole(); });
          });
          td.appendChild(no);
        }
        if ((r.status || "approved") === "approved") {
          var rp = document.createElement("button"); rp.type = "button"; rp.className = "ghost"; rp.textContent = "回复";
          rp.addEventListener("click", function () {
            var t = window.prompt("回复内容", r.merchant_reply || "");
            if (t === null) return;
            api("/merchant/reviews/" + encodeURIComponent(r.id) + "/reply",
                { method: "POST", body: { text: t } }).then(function () { loadReviewsConsole(); });
          });
          td.appendChild(rp);
        }
        var del = document.createElement("button"); del.type = "button"; del.className = "ghost"; del.textContent = "删除";
        del.addEventListener("click", function () {
          api("/merchant/reviews/" + encodeURIComponent(r.id), { method: "DELETE" })
            .then(function () { loadReviewsConsole(); });
        });
        td.appendChild(del); tr.appendChild(td); tb.appendChild(tr);
      });
    }).catch(function () {});
  }

  // ---- 营业开关/公告 ----
  function loadShopCtl() {
    api("/merchant/profile").then(function (pair) {
      var b = pair[1]; if (!b.ok) return;
      $("sc-open").checked = !!b.data.open;
      $("sc-ann").value = b.data.announcement || "";
      var h = b.data.hours || null;
      $("sc-fee").value = b.data.shipping_fee || "0";
      $("sc-free").value = b.data.free_shipping_over || "";
      $("sc-about").value = b.data.about || "";
      $("sc-ship").value = b.data.shipping_policy || "";
      $("sc-return").value = b.data.returns_policy || "";
      $("sc-days").value = h ? (h.days || []).join(",") : "";
      $("sc-start").value = h ? h.start : "";
      $("sc-end").value = h ? h.end : "";
    }).catch(function () {});
  }
  function saveShopCtl() {
    var body = { open: $("sc-open").checked, announcement: $("sc-ann").value || "",
                 about: $("sc-about").value || "",
                 shipping_policy: $("sc-ship").value || "",
                 returns_policy: $("sc-return").value || "",
                 shipping_fee: ($("sc-fee").value || "0"),
                 free_shipping_over: ($("sc-free").value || "") };
    var days = ($("sc-days").value || "").trim();
    if (days) {
      body.hours = { days: days.split(",").map(function (x) { return parseInt(x.trim(), 10); }),
                     start: $("sc-start").value, end: $("sc-end").value };
    } else { body.hours = {}; }
    api("/merchant/profile", { method: "PUT", body: body }).then(function (pair) {
      var b = pair[1], m = $("sc-msg");
      if (m) m.textContent = b.ok ? "已保存" : ((b.error && b.error.message) || "失败");
    });
  }

  // ---- 经营报表 ----
  function loadReports() {
    api("/merchant/reports").then(function (pair) {
      var b = pair[1]; if (!b.ok) return;
      var top = $("rep-top"), low = $("rep-low");
      if (top) {
        top.textContent = "";
        (b.data.top_products || []).forEach(function (r) {
          var tr = document.createElement("tr");
          [r.product, String(r.qty), String(Math.round(r.revenue * 100) / 100)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          });
          top.appendChild(tr);
        });
      }
      var ls = $("rep-low-summary");
      if (ls) {
        var lowN = (b.data.low_stock || []).length;
        if (lowN) { ls.hidden = false; ls.textContent = "⚠ 低库存 " + lowN + " 项，尽快补货"; }
        else { ls.hidden = true; ls.textContent = ""; }
      }
      var canTb = $("rep-cancel");
      if (canTb) {
        canTb.textContent = "";
        (b.data.cancellations || []).forEach(function (x) {
          var tr = document.createElement("tr");
          [x.reason, String(x.count)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          }); canTb.appendChild(tr);
        });
      }
      var cpnTb = $("rep-cpn");
      if (cpnTb) {
        cpnTb.textContent = "";
        (b.data.coupons || []).forEach(function (x) {
          var tr = document.createElement("tr");
          ["券", x.code, String(x.count)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          }); cpnTb.appendChild(tr);
        });
        (b.data.promos || []).forEach(function (x) {
          var tr = document.createElement("tr");
          ["满减", x.id, String(x.count)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          }); cpnTb.appendChild(tr);
        });
      }
      var srcTb = $("rep-src");
      if (srcTb) {
        srcTb.textContent = "";
        (b.data.sources || []).forEach(function (x) {
          var tr = document.createElement("tr");
          [x.src, String(x.views)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          });
          srcTb.appendChild(tr);
        });
      }
      if (low) {
        low.textContent = "";
        (b.data.low_stock || []).forEach(function (r) {
          var tr = document.createElement("tr");
          [r.code, String(r.qty)].forEach(function (v) {
            var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
          });
          low.appendChild(tr);
        });
      }
    }).catch(function () {});
  }

  // ---- 商品问答 ----
  function loadQuestionsConsole() {
    api("/merchant/questions").then(function (pair) {
      var b = pair[1], tb = $("qa-body"); if (!tb || !b.ok) return;
      tb.textContent = "";
      (b.data.questions || []).slice(-50).reverse().forEach(function (q) {
        var tr = document.createElement("tr");
        [q.product_code, q.question, q.answer || "", q.status || "approved"].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = String(v); tr.appendChild(td);
        });
        var td = document.createElement("td");
        if ((q.status || "approved") !== "approved") {
          var okb = document.createElement("button"); okb.type = "button"; okb.className = "ghost"; okb.textContent = "批准";
          okb.addEventListener("click", function () { api("/merchant/questions/" + encodeURIComponent(q.id) + "/approve", { method: "POST" }).then(loadQuestionsConsole); });
          var nob = document.createElement("button"); nob.type = "button"; nob.className = "ghost"; nob.textContent = "驳回";
          nob.addEventListener("click", function () { api("/merchant/questions/" + encodeURIComponent(q.id) + "/reject", { method: "POST" }).then(loadQuestionsConsole); });
          td.appendChild(okb); td.appendChild(nob);
        }
        var ab = document.createElement("button"); ab.type = "button"; ab.className = "ghost"; ab.textContent = "回答";
        ab.addEventListener("click", function () {
          var t = window.prompt("回答内容", q.answer || "");
          if (t === null || !t.trim()) return;
          api("/merchant/questions/" + encodeURIComponent(q.id) + "/answer", { method: "POST", body: { answer: t } }).then(loadQuestionsConsole);
        });
        td.appendChild(ab); tr.appendChild(td); tb.appendChild(tr);
      });
    }).catch(function () {});
  }
  // ---- 拣货单 ----
  function printPicklist() {
    var q = ($("orders-q").value || "").trim().toLowerCase();
    var filter = $("orders-filter").value;
    var rows = allOrders.filter(function (r) { return orderMatches(r, q, filter); });
    if (!rows.length) { msg("当前筛选无订单"); return; }
    var picked = rows.slice(0, 100);
    Promise.all(picked.map(function (r) {
      return api("/orders/" + encodeURIComponent(r.order_ref))
        .then(function (pair) { return { ref: r.order_ref, d: pair[1].ok ? pair[1].data : null }; })
        .catch(function () { return { ref: r.order_ref, d: null }; });
    })).then(function (items) {
      var w = window.open("", "_blank");
      if (!w) { msg("弹窗被拦截"); return; }
      var html = "<html><head><meta charset='utf-8'><title>拣货单</title>" +
        "<style>body{font:13px/1.5 sans-serif;padding:20px}table{width:100%;border-collapse:collapse}" +
        "th,td{border-bottom:1px solid #ccc;padding:6px 8px;text-align:left}</style></head><body>" +
        "<h2>拣货单（" + items.length + " 单）</h2><table><thead><tr>" +
        "<th>单号</th><th>收货人</th><th>电话</th><th>商品行</th></tr></thead><tbody>";
      items.forEach(function (x) {
        var d = x.d || {};
        var ship = d.shipped_to || {};
        var lines = (d.lines || []).map(function (l) { return l.product + "x" + l.qty; }).join("; ");
        html += "<tr><td>" + x.ref + "</td><td>" + (ship.name || "") + "</td><td>" +
          ((d.shipped_to || {}).phone || "") + "</td><td>" + lines + "</td></tr>";
      });
      html += "</tbody></table><script>window.onload=function(){window.print()}<\/script></body></html>";
      w.document.write(html); w.document.close();
    });
  }

  function exportAllCsv() {
    var headers = { "X-ERP-Merchant-Token": token, "X-ERP-Tenant": tenant };
    fetch(API + "/shop/" + encodeURIComponent(tenant) + "/merchant/orders.csv",
          { headers: headers, credentials: "omit" })
      .then(function (r) { return r.ok ? r.blob() : null; })
      .then(function (blob) {
        if (!blob) { msg("导出失败"); return; }
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "orders-" + tenant + ".csv";
        a.click();
      }).catch(function () { msg("导出失败"); });
  }

  function importStock() {
    var txt = ($("stock-import").value || "").trim(), msg = $("stock-import-msg");
    if (!txt) { if (msg) msg.textContent = "粘贴 code,qty 行"; return; }
    var items = [];
    txt.split("\n").forEach(function (ln) {
      var parts = ln.split(",");
      if (parts.length < 2) return;
      var code = parts[0].trim(), q = parseInt(parts[1].trim(), 10);
      if (code && !isNaN(q) && q >= 0) items.push({ code: code, qty: q });
    });
    if (!items.length) { if (msg) msg.textContent = "没有可解析的行"; return; }
    api("/merchant/stock", { method: "PUT", body: { items: items } }).then(function (pair) {
      var b = pair[1];
      if (msg) msg.textContent = b.ok ? ("已导入 " + items.length + " 条") : ((b.error && b.error.message) || "失败");
      if (b.ok) { $("stock-import").value = ""; loadStock(); loadStockHistory(); }
    });
  }

  function loadStockHistory() {
    api("/merchant/stock/history?limit=20").then(function (pair) {
      var b = pair[1], tb = $("stock-hist"); if (!tb || !b.ok) return;
      tb.textContent = "";
      (b.data.history || []).slice().reverse().forEach(function (e) {
        var tr = document.createElement("tr");
        [String(e.at || "").slice(0, 19), e.kind || "", e.key || "",
         (e.delta != null ? String(e.delta) : (e.qty != null ? String(e.qty) : ""))].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
        });
        tb.appendChild(tr);
      });
    }).catch(function () {});
  }
  function exportProducts() {
    api("/products?limit=500").then(function (pair) {
      var b = pair[1]; if (!b.ok) return;
      var head = ["code", "title", "category", "price", "currency", "stock", "rating_avg", "rating_count"];
      var lines = [head.join(",")];
      (b.data || []).forEach(function (p) {
        var r = p.rating || {};
        var row = [p.productId, p.title, p.category || "", p.unit_price, p.currency,
                   (p.stock == null ? "" : p.stock), r.avg == null ? "" : r.avg,
                   r.count == null ? "" : r.count];
        lines.push(row.map(function (v) {
          var s2 = String(v == null ? "" : v);
          return /[",\n]/.test(s2) ? '"' + s2.replace(/"/g, '""') + '"' : s2;
        }).join(","));
      });
      var blob = new Blob([lines.join("\n")], { type: "text/csv" });
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "products-" + tenant + ".csv";
      a.click();
    }).catch(function () {});
  }

  function exportCsv() {
    var q = ($("orders-q").value || "").trim().toLowerCase();
    var filter = $("orders-filter").value;
    var rows = allOrders.filter(function (r) { return orderMatches(r, q, filter); });
    var head = ["order_ref", "ordered_at", "amount_total", "currency",
                "payment_state", "fulfillment_state"];
    var lines = [head.join(",")];
    rows.forEach(function (r) {
      lines.push([r.order_ref, r.ordered_at || "", r.amount_total, r.currency,
                  r.payment_state, r.fulfillment_state].map(function (v) {
        var s = String(v === undefined || v === null ? "" : v);
        return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
      }).join(","));
    });
    var blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "orders-" + tenant + "-" + new Date().toISOString().slice(0, 10) + ".csv";
    document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 0);
    msg("已导出 " + rows.length + " 行 CSV。");
  }
  function batchConfirm() {
    var picked = [].slice.call(document.querySelectorAll("#orders-body input[type=checkbox]:checked"))
      .map(function (b) { return b.value; });
    if (!picked.length) { msg("先勾选要确认的订单。"); return; }
    var okCount = 0, fails = [];
    $("batch-result").textContent = "处理中…";
    picked.reduce(function (chain, ref) {
      return chain.then(function () {
        return api("/merchant/orders/" + encodeURIComponent(ref) + "/confirm", { method: "POST" })
          .then(function (pair) {
            if (pair[1].ok) { okCount += 1; }
            else { fails.push(ref + "：" + ((pair[1].error || {}).message || "失败")); }
          }).catch(function (e) { if (e.message !== "UNAUTHORIZED") fails.push(ref + "：" + e.message); });
      });
    }, Promise.resolve()).then(function () {
      $("batch-result").textContent = "成功 " + okCount + " 单" +
        (fails.length ? "；失败 " + fails.length + "：" + fails.join("；") : "");
      loadOrders();
    });
  }
  $("login-btn").addEventListener("click", login);
  $("batch-confirm").addEventListener("click", batchConfirm);
  $("batch-cancel").addEventListener("click", batchCancel);
  $("export-csv").addEventListener("click", exportCsv);
  $("export-all-csv").addEventListener("click", exportAllCsv);
  $("print-picklist").addEventListener("click", printPicklist);
  $("theme-reset").addEventListener("click", resetTheme);
  $("range-today").addEventListener("click", function () { setRange(0); });
  $("range-7d").addEventListener("click", function () { setRange(7); });
  $("range-all").addEventListener("click", function () { setRange(-1); });
  $("orders-q").addEventListener("input", function () { page = 0; renderOrders(); });
  $("orders-filter").addEventListener("change", function () { page = 0; renderOrders(); });
  $("orders-from").addEventListener("change", function () { page = 0; renderOrders(); });
  $("orders-to").addEventListener("change", function () { page = 0; renderOrders(); });
  $("orders-prev").addEventListener("click", function () { if (page > 0) { page -= 1; renderOrders(); } });
  $("orders-next").addEventListener("click", function () { page += 1; renderOrders(); });
  $("theme-preview").addEventListener("load", applyPreview);
  $("logout-btn").addEventListener("click", function () { logout(false); });
  $("theme-save").addEventListener("click", saveTheme);
  ["t-paper", "t-accent"].forEach(function (id) {
    $(id).addEventListener("input", applyPreview);
  });
  $("print-order").addEventListener("click", function () {
    if (!current) return;
    var node = document.getElementById("order-detail").cloneNode(true);
    [].slice.call(node.querySelectorAll("button")).forEach(function (b) { b.remove(); });
    var win = window.open("", "_blank");
    if (!win) { msg("浏览器拦截了新窗口，请允许弹窗后重试。"); return; }
    win.document.write("<html><head><title>订单 " + current + "</title>" +
      "<style>body{font:14px/1.6 system-ui,sans-serif;padding:24px}" +
      "table{width:100%;border-collapse:collapse;margin-top:10px}" +
      "th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #ccc}" +
      "td:nth-child(n+3){text-align:right;font-variant-numeric:tabular-nums}</style>" +
      "</head><body>" + node.innerHTML + "</body></html>");
    win.document.close();
    win.focus();
    win.print();
  });
  $("copy-ref").addEventListener("click", function () {
    if (!current) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(current).then(function () { msg("已复制单号：" + current); },
        function () { window.prompt("复制单号", current); });
    } else { window.prompt("复制单号", current); }
  });
  $("pay-btn").addEventListener("click", recordPayment);
  function loadChanges() {
    api("/merchant/changes").then(function (pair) {
      if (!pair[1].ok) return;
      var tbody = $("changes-body");
      tbody.textContent = "";
      (pair[1].data || []).slice(-20).reverse().forEach(function (ch) {
        var tr = document.createElement("tr");
        var desc = (ch.items || []).map(function (it) {
          return it.product_code + "→" + (it.price || it.state);
        }).join("；");
        [ch.id, ch.kind, desc, ch.status].forEach(function (v) {
          var td = document.createElement("td"); td.textContent = String(v); tr.appendChild(td);
        });
        var ops = document.createElement("td");
        if (ch.status === "staged") {
          var apply = document.createElement("button");
          apply.type = "button"; apply.className = "linklike"; apply.textContent = "应用";
          apply.addEventListener("click", function () { changeOp(ch.id, "apply"); });
          var disc = document.createElement("button");
          disc.type = "button"; disc.className = "linklike"; disc.textContent = "丢弃";
          disc.style.marginLeft = "8px";
          disc.addEventListener("click", function () { changeOp(ch.id, "discard"); });
          ops.appendChild(apply); ops.appendChild(disc);
        }
        tr.appendChild(ops);
        tbody.appendChild(tr);
      });
      $("changes-section").hidden = false;
    }).catch(function () {});
  }
  function changeOp(id, op) {
    var body = { decidedBy: "merchant_console" };
    if (op === "discard") {
      var r = window.prompt("驳回理由（可空）", "");
      if (r === null) return;                 // 取消
      if (r) body.reason = r;
    }
    api("/merchant/changes/" + encodeURIComponent(id) + "/" + op,
        { method: "POST", body: body })
      .then(function (pair) {
        $("ch-msg").textContent = pair[1].ok ? ("已" + (op === "apply" ? "应用" : "驳回"))
          : ((pair[1].error || {}).message || "失败");
        loadChanges();
      }).catch(function (e) { $("ch-msg").textContent = String(e); });
  }
  function stageChange() {
    var kind = $("ch-kind").value;
    var code = ($("ch-code").value || "").trim();
    var val = ($("ch-value").value || "").trim();
    if (!code || !val) { $("ch-msg").textContent = "商品编码与值都要填。"; return; }
    var item = kind === "price"
      ? { product_code: code, price: val }
      : { product_code: code, state: val };
    api("/merchant/changes", { method: "POST", body: {
      kind: kind, items: [item], note: ($("ch-note").value || "").trim() || null } })
      .then(function (pair) {
        $("ch-msg").textContent = pair[1].ok ? "已暂存（待应用）"
          : ((pair[1].error || {}).message || "失败");
        loadChanges();
      }).catch(function (e) { $("ch-msg").textContent = String(e); });
  }
  function recordRefund() {
    if (!current) return;
    var remain = "";
    if (currentOrder && currentOrder.amount_total != null) {
      var r = (parseFloat(currentOrder.amount_total) || 0)
        - (parseFloat(currentOrder.refunded_total) || 0);
      remain = String(Math.max(0, Math.round(r * 100) / 100));
    }
    var amount = window.prompt("退款金额（已线下退回给买家）", remain);
    if (!amount) return;
    var proof = window.prompt("凭据引用（银行流水 / 转账回单号）", "");
    if (!proof) { err("退款登记必须填写凭据引用。"); return; }
    err(""); msg("登记中…");
    api("/merchant/orders/" + encodeURIComponent(current) + "/refund",
        { method: "POST", body: { amount: amount, proofRef: proof } })
      .then(function (pair) {
        var body = pair[1];
        if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
        msg("已登记退款 " + body.data.amount + "（累计 " + body.data.refunded_total + "）。");
        openOrder(current, null);
      }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }
  function batchCancel() {
    var picked = [].slice.call(document.querySelectorAll("#orders-body input[type=checkbox]:checked"))
      .map(function (b) { return b.value; });
    if (!picked.length) { msg("先勾选要取消的订单。"); return; }
    if (!window.confirm("取消 " + picked.length + " 笔订单？仅未付款、未确认的可取消。")) return;
    var okCount = 0, fails = [];
    $("batch-result").textContent = "处理中…";
    picked.reduce(function (chain, ref) {
      return chain.then(function () {
        return api("/merchant/orders/" + encodeURIComponent(ref) + "/cancel",
                   { method: "POST", body: { reason: "batch_console" } })
          .then(function (pair) {
            if (pair[1].ok) okCount += 1;
            else fails.push(ref + "：" + ((pair[1].error || {}).message || "失败"));
          }).catch(function (e) { if (e.message !== "UNAUTHORIZED") fails.push(ref + "：" + e.message); });
      });
    }, Promise.resolve()).then(function () {
      $("batch-result").textContent = "成功 " + okCount + " 单" +
        (fails.length ? "；失败 " + fails.length + "：" + fails.join("；") : "");
      loadOrders();
    });
  }
  function cancelOrder() {
    if (!current) return;
    if (!window.confirm("取消订单 " + current + "？仅未付款、未确认的单可取消。")) return;
    err(""); msg("取消中…");
    api("/merchant/orders/" + encodeURIComponent(current) + "/cancel",
        { method: "POST", body: { reason: "merchant_console" } })
      .then(function (pair) {
        var body = pair[1];
        if (!body.ok) { msg(""); err(body.error && body.error.message); return; }
        msg(body.data.duplicate ? "该单已取消（幂等命中）。" : "已取消（仅留痕，不退款）。");
        loadOrders(); openOrder(current, null);
      }).catch(function (e) { if (e.message !== "UNAUTHORIZED") { msg(""); err(String(e)); } });
  }
  $("confirm-btn").addEventListener("click", confirmOrder);
  $("cancel-btn").addEventListener("click", cancelOrder);
  $("refund-btn").addEventListener("click", recordRefund);
  $("ship-btn").addEventListener("click", recordShipment);
  $("cp-create").addEventListener("click", createCoupon);
  $("ct-stage").addEventListener("click", stageContent);
  $("ct-file").addEventListener("change", function () { uploadImage(this.files && this.files[0]); });
  $("stock-save").addEventListener("click", saveStock);
  $("export-products").addEventListener("click", exportProducts);
  $("stock-import-btn").addEventListener("click", importStock);
  $("pr-create").addEventListener("click", createPromo);
  $("sc-save").addEventListener("click", saveShopCtl);
  $("ch-stage").addEventListener("click", stageChange);
  if (token) { show(true); loadCatalog(); loadOrders(); loadTheme(); loadChanges(); } else { show(false); }
})();
</script>
"""


def render(tenant: str, api_base: str, title: str) -> str:
    esc = lambda v: html.escape(str(v or ""))  # noqa: E731
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="cache-control" content="no-store">
<meta http-equiv="Content-Security-Policy" content="frame-ancestors 'none'">
<meta name="referrer" content="no-referrer">
<title>{esc(title)} · 商家控制台</title><style>{CSS}</style></head>
<body data-api="{esc(api_base)}" data-tenant="{esc(tenant)}"><div class="wrap">
<header>
  <h1>{esc(title)} · 商家控制台</h1>
  <span id="who" hidden>
    <a id="store-link" href="/shop/{esc(tenant)}/" target="_blank" rel="noopener">看店面</a>
    <button type="button" class="ghost" id="logout-btn">退出</button>
  </span>
</header>

<section class="card" id="login">
  <h2>商家登录</h2>
  <p class="hint">粘贴本店的商家令牌。令牌只保存在本标签页，关闭即失效；不会写入网址或 cookie。</p>
  <label for="token-input">商家令牌</label>
  <input id="token-input" type="password" autocomplete="off">
  <p><button type="button" id="login-btn">进入</button></p>
</section>

<section id="console" hidden>
  <section class="card">
    <h2>订单</h2>
    <p class="hint">点击一行查看明细；登记到账需要凭据引用。</p>
    <p class="hint" id="orders-summary"></p>
    <div class="row3" id="orders-tools">
      <div><label for="orders-q">搜索单号/收货人/电话</label><input id="orders-q" autocomplete="off"></div>
      <div><label for="orders-filter">筛选</label><select id="orders-filter">
        <option value="all">全部</option>
        <option value="awaiting">待付款</option>
        <option value="received">已到账</option>
        <option value="unshipped">未移交履约</option>
        <option value="shipped">已移交履约</option></select></div>
      <div><label>日期从</label><input id="orders-from" type="date"></div>
      <div><label>日期到</label><input id="orders-to" type="date"></div>
      <div><label>快捷</label><span>
        <button type="button" class="ghost" id="range-today">今日</button>
        <button type="button" class="ghost" id="range-7d">近 7 天</button>
        <button type="button" class="ghost" id="range-all">全部</button></span></div>
    </div>
    <div class="row3">
      <div><label>数量</label><span class="hint" id="orders-count"></span></div>
      <div><label>&nbsp;</label><span><button type="button" class="ghost" id="orders-prev">上一页</button>
        <button type="button" class="ghost" id="orders-next">下一页</button></span></div>
      <div><label>&nbsp;</label><span class="hint" id="orders-page"></span></div>
    </div>
    <p><button type="button" class="ghost" id="batch-confirm">批量确认所选（仅已到账）</button>
       <button type="button" class="ghost" id="batch-cancel">批量取消所选（仅未付款）</button>
       <button type="button" class="ghost" id="export-csv">导出 CSV（当前筛选）</button>
       <button type="button" class="ghost" id="export-all-csv">导出全部 CSV</button>
       <button type="button" class="ghost" id="print-picklist">打印拣货单</button>
       <span class="hint" id="batch-result"></span></p>
    <table><thead><tr><th scope="col">选</th><th scope="col">订单号</th><th scope="col">日期</th>
      <th scope="col">金额</th><th scope="col">到账</th><th scope="col">履约</th></tr></thead>
      <tbody id="orders-body"></tbody></table>
  </section>

  <section class="card" id="funnel-card">
    <h2>转化漏斗（今日）</h2>
    <p class="hint">由真实浏览/加购/下单事件派生（匿名、无 cookie，仅短期会话去重）；无数据如实空，不虚构。</p>
    <p class="hint" id="funnel-summary"></p>
    <table><thead><tr><th scope="col">阶段</th><th scope="col">会话数</th></tr></thead>
      <tbody id="funnel-body"></tbody></table>
  </section>

  <section class="card" id="trend-card">
    <h2>营收 / 订单趋势（近 14 天）</h2>
    <p class="hint">口径：按订单日期聚合下单金额（非到账）；无数据显示 0，不虚构。</p>
    <p class="hint" id="trend-summary"></p>
    <table><thead><tr><th scope="col">日期</th><th scope="col">订单数</th>
      <th scope="col">下单金额</th></tr></thead><tbody id="trend-body"></tbody></table>
  </section>

  <section class="card" id="coupons-card">
    <h2>优惠券</h2>
    <p class="hint">匿名零售券：一单限用一张，服务端权威校验（存在/启用/期内/次数/门槛）。</p>
    <div class="row3">
      <div><label for="cp-code">码</label><input id="cp-code" placeholder="如 SAVE10" autocomplete="off"></div>
      <div><label for="cp-kind">类型</label><select id="cp-kind">
        <option value="percent">percent（百分比）</option>
        <option value="amount">amount（立减）</option></select></div>
      <div><label for="cp-value">值</label><input id="cp-value" placeholder="10 或 5"></div>
      <div><label for="cp-min">门槛（小计≥，可空）</label><input id="cp-min" placeholder="0"></div>
      <div><label for="cp-valid">有效期至（可空）</label><input id="cp-valid" type="date"></div>
      <div><label for="cp-max">可用次数（0=不限）</label><input id="cp-max" placeholder="0"></div>
    </div>
    <p><button type="button" id="cp-create">建券</button> <span class="hint" id="cp-result"></span></p>
    <table><thead><tr><th scope="col">码</th><th scope="col">类型</th><th scope="col">值</th>
      <th scope="col">门槛</th><th scope="col">有效期至</th><th scope="col">已用/上限</th>
      <th scope="col">状态</th><th scope="col">操作</th></tr></thead><tbody id="cp-body"></tbody></table>
  </section>

  <section class="card" id="content-card">
    <h2>商品内容编辑</h2>
    <p class="hint">改标题/详情/规格/变体/图片（图片填 http(s) URL 或站内 / 路径）。暂存后在「变更审批」应用。</p>
    <label for="ct-product">商品</label><select id="ct-product"></select>
    <label for="ct-name">标题</label><input id="ct-name">
    <label for="ct-desc">详情</label><textarea id="ct-desc" rows="3"></textarea>
    <label for="ct-specs">规格（每行 k=v）</label><textarea id="ct-specs" rows="2"></textarea>
    <label for="ct-variants">变体（JSON 数组，可空）</label><textarea id="ct-variants" rows="2"></textarea>
    <label for="ct-images">图片（每行一个 URL）</label><textarea id="ct-images" rows="2"></textarea>
    <label for="ct-file">上传图片（png/jpg/webp/gif，≤2MiB）</label>
    <input type="file" id="ct-file" accept="image/png,image/jpeg,image/webp,image/gif">
    <span class="hint" id="ct-upmsg"></span>
    <p><button type="button" id="ct-stage">暂存内容变更</button>
       <span class="hint" id="ct-result"></span></p>
  </section>

  <section class="card" id="stock-card">
    <h2>库存</h2>
    <p class="hint">数字=跟踪可售（下单原子扣减，0=售罄）；留空=不跟踪（未知，仍可售但 unverified）。</p>
    <table><thead><tr><th scope="col">商品</th><th scope="col">变体</th>
      <th scope="col">可售</th></tr></thead><tbody id="stock-body"></tbody></table>
    <p><button type="button" id="stock-save">保存库存</button>
       <button type="button" class="ghost" id="export-products">导出商品 CSV</button>
       <span class="hint" id="stock-msg"></span></p>
    <label for="stock-import">批量导入库存（每行 code,qty）</label>
    <textarea id="stock-import" rows="3" placeholder="SKU-1,10&#10;SKU-2,5"></textarea>
    <p><button type="button" class="ghost" id="stock-import-btn">导入</button>
       <span class="hint" id="stock-import-msg"></span></p>
    <h3>最近库存变更</h3>
    <table><thead><tr><th scope="col">时间</th><th scope="col">动作</th>
      <th scope="col">商品/变体</th><th scope="col">数量</th></tr></thead>
      <tbody id="stock-hist"></tbody></table>
  </section>

  <section class="card" id="promo-card">
    <h2>自动满减</h2>
    <p class="hint">满 N 减 M；下单自动选满足门槛且立减最大的一档（先于券）。</p>
    <div class="row3">
      <div><label for="pr-th">满（小计≥）</label><input id="pr-th" placeholder="100"></div>
      <div><label for="pr-red">减</label><input id="pr-red" placeholder="10"></div>
      <div><label for="pr-valid">有效期至（可空）</label><input id="pr-valid" type="date"></div>
    </div>
    <p><button type="button" id="pr-create">建满减</button>
       <span class="hint" id="pr-result"></span></p>
    <table><thead><tr><th scope="col">满</th><th scope="col">减</th>
      <th scope="col">有效期至</th><th scope="col">状态</th><th scope="col">操作</th></tr></thead>
      <tbody id="pr-body"></tbody></table>
  </section>

  <section class="card" id="reviews-card">
    <h2>评价</h2>
    <p class="hint">买家评价自动通过；可删除不当评价。</p>
    <table><thead><tr><th scope="col">商品</th><th scope="col">评分</th>
      <th scope="col">内容</th><th scope="col">时间</th><th scope="col">操作</th></tr></thead>
      <tbody id="rv-body"></tbody></table>
  </section>

  <section class="card" id="shopctl-card">
    <h2>营业</h2>
    <p class="hint">关闭后停止接单（下单被拒），店面显示暂停提示。</p>
    <p><label style="display:inline"><input type="checkbox" id="sc-open"> 营业中（可接单）</label></p>
    <div class="row3">
      <div><label for="sc-days">营业星期（0-6，逗号分隔，空=不限）</label><input id="sc-days" placeholder="1,2,3,4,5"></div>
      <div><label for="sc-start">开始</label><input id="sc-start" type="time"></div>
      <div><label for="sc-end">结束</label><input id="sc-end" type="time"></div>
    </div>
    <label for="sc-ann">公告（可空）</label><textarea id="sc-ann" rows="2" maxlength="500"></textarea>
    <div class="row3">
      <div><label for="sc-fee">运费（元，0=包邮）</label><input id="sc-fee" placeholder="0"></div>
      <div><label for="sc-free">满额包邮（元，空=不设）</label><input id="sc-free" placeholder="99"></div>
    </div>
    <label for="sc-about">关于本店（可空）</label><textarea id="sc-about" rows="2" maxlength="2000"></textarea>
    <label for="sc-ship">配送说明（可空）</label><textarea id="sc-ship" rows="2" maxlength="2000"></textarea>
    <label for="sc-return">退换政策（可空）</label><textarea id="sc-return" rows="2" maxlength="2000"></textarea>
    <p><button type="button" id="sc-save">保存</button> <span class="hint" id="sc-msg"></span></p>
  </section>

  <section class="card" id="reports-card">
    <h2>经营报表（近 30 天）</h2>
    <p class="hint" id="rep-low-summary" hidden></p>
    <div class="row">
      <div><h3>热销商品</h3>
        <table><thead><tr><th scope="col">商品</th><th scope="col">数量</th>
          <th scope="col">金额</th></tr></thead><tbody id="rep-top"></tbody></table></div>
      <div><h3>流量来源（30 天浏览）</h3>
        <table><thead><tr><th scope="col">来源</th><th scope="col">浏览</th></tr></thead>
          <tbody id="rep-src"></tbody></table></div>
      <div><h3>取消原因（30 天）</h3>
        <table><thead><tr><th scope="col">原因</th><th scope="col">次数</th></tr></thead>
          <tbody id="rep-cancel"></tbody></table></div>
      <div><h3>券/满减使用（30 天）</h3>
        <table><thead><tr><th scope="col">类型</th><th scope="col">名称</th>
          <th scope="col">次数</th></tr></thead><tbody id="rep-cpn"></tbody></table></div>
      <div><h3>低库存（≤5）</h3>
        <table><thead><tr><th scope="col">商品/变体</th>
          <th scope="col">可售</th></tr></thead><tbody id="rep-low"></tbody></table></div>
    </div>
  </section>

  <section class="card" id="qa-card">
    <h2>商品问答</h2>
    <p class="hint">买家提问待审；批准/回答后公开展示。</p>
    <table><thead><tr><th scope="col">商品</th><th scope="col">问题</th><th scope="col">回答</th>
      <th scope="col">状态</th><th scope="col">操作</th></tr></thead><tbody id="qa-body"></tbody></table>
  </section>

  <section class="card" id="order-detail" hidden>
    <h2>订单 <span id="det-ref"></span>
      <button type="button" class="linklike" id="copy-ref">复制单号</button>
      <button type="button" class="linklike" id="print-order">打印 / 存 PDF</button></h2>
    <p class="hint" id="det-state"></p>
    <table><thead><tr><th scope="col">商品</th><th scope="col">数量</th>
      <th scope="col">单价</th><th scope="col">小计</th></tr></thead>
      <tbody id="det-lines"></tbody></table>
    <div class="row" style="margin-top:12px">
      <div><label for="pay-amount">实收金额</label><input id="pay-amount"></div>
      <div><label for="pay-proof">凭据引用（必填）</label><input id="pay-proof"
        placeholder="银行流水号 / 平台回单号"></div>
    </div>
    <p><button type="button" id="pay-btn">登记到账</button>
       <button type="button" class="ghost" id="confirm-btn">确认发货</button>
       <button type="button" class="ghost" id="cancel-btn">取消订单（仅未付款）</button>
       <button type="button" class="ghost" id="refund-btn">登记退款（线下已退）</button></p>
    <p class="hint" id="det-shipment"></p>
    <div class="row">
      <div><label for="ship-carrier">承运商</label><input id="ship-carrier" placeholder="如 顺丰 / 中通"></div>
      <div><label for="ship-tracking">运单号</label><input id="ship-tracking"></div>
    </div>
    <p><button type="button" class="ghost" id="ship-btn">登记发货</button>
       <span class="hint" id="ship-result"></span></p>
  </section>

  <section class="card" id="changes-section" hidden>
    <h2>变更审批</h2>
    <p class="hint">支持零售价与商品上下架：先暂存，人工核对后再应用（应用才写线上）。</p>
    <div class="row3">
      <div><label for="ch-kind">类型</label><select id="ch-kind">
        <option value="price">零售价</option>
        <option value="listing">上下架</option></select></div>
      <div><label for="ch-code">商品编码</label><input id="ch-code" autocomplete="off"></div>
      <div><label for="ch-value">值（价格 / active|stop_selling）</label>
        <input id="ch-value" autocomplete="off"></div>
    </div>
    <label for="ch-note">备注</label><input id="ch-note" autocomplete="off">
    <p><button type="button" class="ghost" id="ch-stage">暂存变更</button>
       <span class="hint" id="ch-msg"></span></p>
    <table><thead><tr><th scope="col">变更</th><th scope="col">类型</th>
      <th scope="col">内容</th><th scope="col">状态</th><th scope="col">操作</th></tr></thead>
      <tbody id="changes-body"></tbody></table>
  </section>

  <section class="card" id="theme-form" hidden>
    <h2>店面装修</h2>
    <p class="hint" id="t-source"></p>
    <div class="row3">
      <div><label for="t-preset">预设</label><select id="t-preset">
        <option value="wholesale">批发档口</option>
        <option value="corner-shop">街边小店</option>
        <option value="market">市集摊位</option></select></div>
      <div><label for="t-font">字体声音</label><select id="t-font">
        <option value="serif">宋体</option><option value="sans">黑体</option>
        <option value="mono">等宽</option></select></div>
      <div><label for="t-density">密度</label><select id="t-density">
        <option value="comfortable">宽松</option>
        <option value="compact">紧凑</option></select></div>
    </div>
    <div class="row3">
      <div><label for="t-paper">纸色</label><input id="t-paper" placeholder="#f4efe3"></div>
      <div><label for="t-ink">墨色</label><input id="t-ink" placeholder="#1f1a16"></div>
      <div><label for="t-accent">主色</label><input id="t-accent" placeholder="#8e2b24"></div>
    </div>
    <div class="preview"><strong>整页预览</strong>
      <iframe id="theme-preview" src="/shop/{esc(tenant)}/" title="店面预览" loading="lazy"></iframe>
    </div>
    <p><button type="button" id="theme-save">保存装修</button>
      <button type="button" class="ghost" id="theme-reset">恢复部署主题</button>
      <span class="hint">保存后店面刷新即生效，无需重新发布页面。</span></p>
  </section>
  <p id="msg"></p><p id="err"></p>
</section>
<p class="hint">本页不缓存、不可被外部页面嵌入；不做跨店操作。</p>
</div>{SCRIPT}</body></html>
"""
