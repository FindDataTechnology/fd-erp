# 店面上线 runbook（change establish-ai-native-ecommerce-stack 0.16）

> 目标：一个商家从「有货」到「能匿名下单并被确认」，四步全部真发生。
> **四步链路 = 开张的判据**（spec `ecommerce-tenant-provisioning`「开张判据以真实读取为证」）；
> 只部署成功不算开张。

## 0. 开一家新店的唯一入口

```bash
cp tenants/example-shop.json tenants/<你的店>.json   # 改 tenant_id / shop_title / retail_channel
python3 fd-erp/tools/open_shop.py tenants/<你的店>.json --dry-run   # 先校验
python3 fd-erp/tools/open_shop.py tenants/<你的店>.json             # 建 schema + 数据根
```

脚本做四件事：校验清单 → 建租户 schema（内核侧，幂等）→ 建店面数据根 →
打印部署三件套（环境变量、快照命令、四步验收）。

**不改代码**。清单缺项逐条点名并拒绝，不产生任何 schema 或目录。

### 隔离靠进程边界，不靠同进程多租户

每个商家店是**一个绑定单一租户的进程** + 它自己的数据根。**不要**让同一进程服务两个租户：
`/shop/{tenant}` 的路径参数校验只是「这个进程是不是这个租户」的一道确认，
真正的隔离来自进程与数据根分离。第二家店 = 第二个进程。

（实测：甲店进程读 `/shop/shop_b/products` → 404，且响应不回显 `shop_b`。）

## 0.1 前置：这台机器能做什么

| 项 | 要求 | 怎么验 |
|---|---|---|
| API 进程 | `fd-erp-vertical-api` 在跑，`ERP_TENANT_ID` 已设 | `curl /health` → `{"ok":true,...}` |
| 零售渠道 | `ERP_RETAIL_CHANNEL` 已设（**不设 = 店面关闭**） | 见 §1 |
| 商家令牌 | `ERP_MERCHANT_TOKEN` 已设（**不设 = 商家路由 503**，change `close-the-storefront-loop` D1） | `POST .../merchant/orders` 无令牌 → 401 |
| 收款方式 | `ERP_STOREFRONT_SETTLEMENT` + `ERP_STOREFRONT_PAYEE` 已设（投影自租户清单，D4） | `GET /shop/$TENANT/payment-instructions` → 200 |
| 内核 | 已跑过 migration（含 `0022_retail_payment_event`） | `fd-erp-ledger-mcp schema-version` → 0022 |
| 静态托管 | 任意静态 HTTP 服务（nginx/Caddy/python -m http.server） | §4 |

## 1. 配零售渠道并上架第一个可售商品

零售价是取价引擎的**第四层**，作用域是 (租户, 零售渠道, 商品)。
**不配置零售价 = 该商品不可售**（不会回落 B2B 价或商品主档 base_price）。

```bash
# 1.1 设置渠道（进程级；pod 里是 env）
export ERP_RETAIL_CHANNEL=retail-online

# 1.2 商品必须：已建档(active) + 在零售渠道可见的商品池内 + 有 retail 层价目
#     三条缺任一，公开读面都不会出它（这是「只出零售渠道商品」的判据）
```

价目经 `PricingRuleBook` 的确认车道写入（`add_rule` → `confirm_rule`），
缺 `rate_source` 的规则会被拒（无出处规则拒绝参与取价）。

## 1.1 店面装修（change merchant-storefront-theming）

清单里的 `theme` 决定店面长相，部署时注入 env：

```json
{"preset": "wholesale",                 // wholesale | corner-shop | market
 "tokens": {"paper": "#f4efe3", "ink": "#1f1a16", "accent": "#8e2b24",
            "font": "serif",            // serif | sans | mono（系统栈三选）
            "density": "comfortable"}}  // comfortable | compact
```

- 清单闸（`open_shop.py`）比运行时严：未知预设、非白名单键、非法 hex、对比度不达标
  → **拒绝开张并逐条点名**。
- 运行时（`GET /shop/{t}/storefront-profile`）对坏令牌**丢弃并记 rejected**、回落预设
  默认——已开的店不因一次坏配置整页失败；店面产物只消费这个读面的已解析结果。
- 门店名与装修同源：`ERP_STOREFRONT_TITLE` / `ERP_STOREFRONT_THEME`。
- 回滚：删 `ERP_STOREFRONT_THEME` 重启 API → 回落默认预设 `wholesale`。

## 2. 四步链路验收（**全部真发生才算开张**）

**一条命令跑完**（推荐；它就是下面四步的可执行形态）：

```bash
python3 fd-erp/tools/verify_shop_opening.py --base "$BASE" --tenant "$TENANT"
# 退出码 0 = 开张成立 / 1 = 未开张（点名哪一步） / 2 = 判不出（连不上/缺参数）
```

判据不是 HTTP 200，是响应体里的字段：读面非空且不泄露内部口径、订单 `settlement_mode=prepaid`
且 `payment_state=awaiting_payment`、到账 `requires_posting=false`、订单显示 `payment_state=received`。
任一步不成立即判未开张，不会继续往下打。

以下是手工版（同一条链路，便于逐步排查）：



```bash
BASE=http://<api-host>          # 例：http://10.43.153.194
TENANT=<ERP_TENANT_ID>

# ── 步骤 1：读商品（匿名）─────────────────────────────────────────
curl -s "$BASE/shop/$TENANT/products" | python3 -m json.tool
# 判据：HTTP 200；data 非空；每件带 unit_price 与 price_source；
#       **不含** entity_id / supplier_id / base_price

# ── 步骤 2：下单（匿名，预付）─────────────────────────────────────
curl -s -X POST "$BASE/shop/$TENANT/orders" \
  -H 'Content-Type: application/json' \
  -H "Idempotency-Key: acceptance-$(date +%s)" \
  -d '{"lines":[{"productId":"<code>","qty":1}],
       "shipTo":{"name":"验收收货人","phone":"13800000000"}}' | python3 -m json.tool
# 判据：200；settlement_mode=prepaid；payment_state=awaiting_payment；
#       记下 order_ref（形如 SO-XXXXXXXXXX）
# 负例：去掉 shipTo → 400 且 detail.missing=shipTo

# ── 步骤 2b：买家读付款指引（匿名）───────────────────────────────
curl -s "$BASE/shop/$TENANT/payment-instructions" | python3 -m json.tool
# 判据：200；settlement/payee 来自租户声明；未声明 → 501 NOT_WIRED（不造默认账户）

# ── 步骤 3：确认到账（商家令牌）──────────────────────────────────
curl -s -X POST "$BASE/shop/$TENANT/merchant/orders/<order_ref>/payment" \
  -H "X-ERP-Tenant: $TENANT" -H "X-ERP-Merchant-Token: $ERP_MERCHANT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"amount":"<订单金额>","proofRef":"<银行流水号>"}' | python3 -m json.tool
# 判据：200；requires_posting=false（平台不落分录）；duplicate=false
# 负例：同参数再打一次 → duplicate=true，事件层不新增
# 负例：去掉商家令牌 / 只带 X-ERP-Tenant（值等于路径租户）→ 401
# 负例：进程未配 ERP_MERCHANT_TOKEN → 503 MERCHANT_NOT_CONFIGURED（不回落到租户头）

# 商家订单列表（发现新单，无需逐条知道单号）：
curl -s "$BASE/shop/$TENANT/merchant/orders" \
  -H "X-ERP-Tenant: $TENANT" -H "X-ERP-Merchant-Token: $ERP_MERCHANT_TOKEN"

# ── 步骤 4：进入履约（商家自助确认，不需要进主机）──────────────────
# 未到账时确认必须被拒（确认即放货）→ 409 WORKFLOW_STATE「预付单尚未到账」
curl -s -X POST "$BASE/shop/$TENANT/merchant/orders/<order_ref>/confirm" \
  -H "X-ERP-Tenant: $TENANT" -H "X-ERP-Merchant-Token: $ERP_MERCHANT_TOKEN"
# 判据：到账后 200，status=confirmed，handoff_ref 形如 FH-xxx；重复调用 duplicate=true
curl -s "$BASE/shop/$TENANT/orders/<order_ref>" | python3 -m json.tool
# 判据：status=confirmed；payment_state=received
```

## 2.1 多店发布（change storefront-multi-tenant-publishing）

每家店一个公开地址 `/shop/<tenant>/`；发布侧清单 `shared/storefront-tenants.json`
决定哪几家店上公网（业务声明仍以各租户开张清单为准）。

```bash
# 本地生成 + 店索引（不发布）
python3 fd-erp/tools/publish_storefront.py --no-publish
# 生成并同步到 cheap1:/opt/fd/erp/site/shop/
python3 fd-erp/tools/publish_storefront.py --publish
# 线上复核：每个地址是页面、商品读面 200
python3 fd-erp/tools/publish_storefront.py --check-index
```

- 默认店（`default: true`）额外复制到 `/shop/`，旧链接不断。
- 一家店采集失败：该店沿用上一版产物、不进 `shops.json`、脚本退出 1 并点名；
  其余店照常。索引只收「页面已生成且商品读面可达」的店。
- 第二家店要能下单，仍需它自己的 API 进程（一进程一租户）与开张流程。

## 2.2 商家控制台（change merchant-storefront-console）

地址：`https://<host>/shop/<tenant>/merchant/`（随发布脚本生成；Caddy 对该路径
加 `Cache-Control: no-store` 与 `X-Frame-Options: DENY`）。

- 登录：粘贴 `ERP_MERCHANT_TOKEN`，只存本标签页 sessionStorage；关闭标签页即失效。
- 订单：列表 → 明细 → 登记到账（凭据必填）→ 确认发货。
- 装修：读当前主题与来源（文件/部署/默认）→ 改预设与令牌 → 保存。
  保存写入 `<ERP_API_DATA_DIR>/storefront-theme.json`，**优先于部署 env**；
  店面页面已运行时跟随，刷新即生效，无需重启、无需重新生成页面。
- 回滚装修：删除该文件（或 PUT 合法默认主题），即回到部署 env 的主题。

## 2.3 店目录同步（shops.json → fd-shop-directory）

目录只存指针；同步脚本按 tenant 幂等 upsert，`--prune` 只撤回发布清单里有、本次索引里没有的店：

```bash
# 在能访问目录服务的 pod 内（目录是 ClusterIP；写入要 token）
kubectl -n fd-prod cp fd-erp/tools/sync_shop_directory.py <api-pod>:/tmp/
kubectl -n fd-prod cp fd-erp/site/shop/shops.json <api-pod>:/tmp/
kubectl -n fd-prod exec <api-pod> -- env \
  SHOP_DIRECTORY_URL=http://10.43.149.64 \
  SHOP_DIRECTORY_WRITE_TOKEN=<secret fd-shop-directory-secret> \
  python /tmp/sync_shop_directory.py --index /tmp/shops.json [--prune]
```

实测（2026-11-30）：两店 upsert 200；`/directory/search?category=饮品` 返回两条 pointer，
`public_base` 与 `shops.json` 一致。

**定时读者**：`frontdoor-shop-directory-sync`（fd-prod CronJob，每日 03:40 Asia/Shanghai）
从公开地址取 `shops.json` 并 upsert（`--prune`）；判据是 Job 退出 0 且日志
「目录读面：N 家；本次索引缺 无」。手动验证：
`kubectl -n fd-prod create job --from=cronjob/frontdoor-shop-directory-sync <name>`。

## 2.4 ACP 交易面（change acp-checkout-surface）

外部 AI 买家按 Agentic Commerce Protocol 交易；只实现并声明 checkout 子集，资金仍进商家账户。

```bash
# 发现文档
curl -s https://erp.finddatatech.cloud/.well-known/acp.json | python3 -m json.tool
# 建会话（= 预付单；金额服务端取价）
curl -s -X POST https://erp.finddatatech.cloud/shop/acme/acp/checkout_sessions \
  -H 'Content-Type: application/json' \
  -d '{"line_items":[{"item_id":"SKU-DEMO-001","quantity":1}],
       "buyer":{"name":"验收","phone":"13800000000"}}'
# complete 只回付款指引，不到账；到账仍走商家令牌登记
# 单店发现（多店同主机时用它拿正确基址）
curl -s https://erp.finddatatech.cloud/shop-api/shop/acme/acp | python3 -m json.tool
# 全链演练（建 → complete → 商家登记 → completed → 跨店 404）
python3 fd-erp/tools/acp_agent_probe.py --base https://erp.finddatatech.cloud \
  --tenant acme --merchant-token "$ERP_MERCHANT_TOKEN"
```

MCP：`POST /shop/{tenant}/acp/mcp` 支持 `initialize`/`tools/list`/`tools/call`
（三个工具：create/get/complete_checkout_session）。未实现的 carts/feed/update/cancel 不声明。
`initialize` 返回**标准 MCP 协议版本**（2025-11-25/06-18/03-26，按客户端请求挑选），
与 ACP 的 `2026-04-17` 相互独立——真实 MCP 客户端（`mcp` Python SDK / Claude Code）可直接连。

## 2.5 公开店目录页

`publish_storefront.py` 在发布时同时生成 `/shop/all/`（人类可读的店列表，只列可用店，
数据来自 `shops.json`，不含商品价格）。店面页脚有「全部商店」入口；
`shops.json` 仍是机读索引。

## 3. 店面静态产物

产物**只展示公开读面**，不含订单、买家、到账（那些不是公开数据）。

```bash
# 3.1 从运行中的 API 拉快照（只读公开面）
STOREFRONT_API_BASE="$BASE" STOREFRONT_TENANT="$TENANT" \
  python3 fd-erp/tools/collect_storefront_snapshot.py

# 3.2 生成静态页（零网络、零 npm）
python3 fd-erp/tools/gen_storefront.py

# 3.3 校验产物与快照一致
python3 fd-erp/tools/gen_storefront.py --check
```

快照三种状态如实区分（不要把它们当成一回事）：

| `available` | `products` | 页面显示 | 含义 |
|---|---|---|---|
| true | 非空 | 商品卡片 | 正常 |
| true | 空 | 「暂无在售商品 + 该渠道当前没有…」 | 店面开着但没货 |
| false | 空 | 「暂无在售商品 + 具体原因」 | **取数失败**（未配置地址/连不上/API 报错） |

## 4. 部署与回滚

```bash
# 部署：静态产物整目录同步（含任何子目录，别只传 index.html）
# 现役落点：cheap1:/opt/fd/erp/site/shop（Caddy 静态目录，与 ERP 独立站同根）
rsync -az fd-erp/site/shop/ cheap1:/opt/fd/erp/site/shop/

# 同源 API 反代（页面表单打 /shop-api/*）：cheap1 Caddy 的 erp.finddatatech.cloud 块
#   handle /shop-api/* { uri strip_prefix /shop-api; reverse_proxy 100.64.0.13:31918 }
# 源 fd-deploy 主机停机后该路曾整体 404；改指 cheap 集群 ERP API NodePort 31918。
# 域名 / TLS：与既有站点同法（边缘 WAF 终止 TLS，源站只提供 :80）

# 回滚 = 撤部署，不涉及数据删除：
#   1) 移除静态目录 / 改 nginx 指向 404 页
#   2) 若要把店面整个关掉：unset ERP_RETAIL_CHANNEL 并重启 API
#      → 公开读面立刻返回空集合（不是回落成全量商品可见）
```

## 5. 验收判据汇总（机器可核）

- [ ] `GET /shop/{tenant}/products` 匿名 200，且响应里**没有** `entity_id`/供应商/成本价
- [ ] 跨租户 `GET /shop/other-tenant/products` → 404，响应体不含请求里的租户名
- [ ] `POST /shop/{tenant}/orders` 缺 `shipTo` → 400 且 `detail.missing=shipTo`
- [ ] 预付单**不产生任何信用占用行**（占用明细零新增）
- [ ] 未到账确认 → 409；到账后确认 → confirmed + handoff
- [ ] 同一 `Idempotency-Key`/同一到账幂等键重复 → 返回首次，不新增事实
- [ ] 店面产物与快照一致（`gen_storefront.py --check` 退出 0）
- [ ] 无商品时页面写「暂无在售商品 + 原因」，无样例商品、无占位价

## 已知限制

- **限流是进程内的**（按来源地址滑动窗）。多副本时各进程各计，实际上限 = 副本数 × 120/分钟；
  正式接管方应是边缘层。见 `storefront.py` 的 `_RATE_BUCKETS` 注释。
- **下单幂等表也是进程内的**（`_ORDER_IDEMPOTENCY`）。多副本部署前必须换成共享存储。
- 在线支付通道仍为条件性：PayPal 需真实商户号（未接时 NOT_WIRED）；默认演示走
  租户声明的线下转账（`ERP_STOREFRONT_SETTLEMENT`/`ERP_STOREFRONT_PAYEE`）。
- 商家动作要商家令牌（`ERP_MERCHANT_TOKEN`）；未配置时商家路由 503（fail-closed）。
- 店面 UI 是单页静态（无购物车持久化、无会员）：下单靠页面直接 POST API。
