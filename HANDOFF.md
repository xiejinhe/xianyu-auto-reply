# 闲鱼自动回复 + 票务查价 · 工作交接

> **🚨 2026-12-11 23:39 分支变更（其他账号/AI 接手必读）**：新开分支 `feature/ai-config-home` 做「AI 配置首页 + 配置导出导入」，**当前工作分支已切到它**。`dev` 分支停在 `c61250a`（设计文档已上云），是稳定版，**不要动**。接手时先 `git branch --show-current` 确认在哪个分支；要回稳定版 `git checkout dev`。回滚点 tag `rollback-20261211-before-ai-config-home`（= `7b015b1`，改动前）。设计定稿见 `docs/AI客服配置-产品决策与最终建议v7.html`（已提交）。**新功能只在这个分支开发，dev 保持原样。**
>
> **⚠️ 2026-12-11 15:15 更新（最新）**：代拍支持**演出场次差异定价**（闲鱼 `e44721f`，tag `rollback-20261211-before-session-pricing`=改前）。老板需求：张杰普通场看台150/内场200、跨年场看台400/内场600，客户说哪个场次报哪场价。**新增**：档案 `show_sessions`=`[{name, aliases, dates}]`（跨年场/普通场，别名「跨年/元旦/年底那场」，日期「12-31/1-1/一月一号」）；价目表每行加 `session` 字段（与开票批次 `round` 正交）。**识别**：客户说名称/别名/日期（`12月31号`/`一月一号`/`2027-01-02`）都命中同一场；多场次客户没说清 → `level=clarify` 反问哪一场，**绝不猜价**（不同场次差几百块）。**CSV 批量导入**改按「场次+区域+票面+批次+座位」逐行合并（不再整表覆盖，修掉"看台/内场互相冲掉"的抱怨），并自动收集 CSV 里的场次名。**老档案无场次字段零迁移、行为不变**；`@ COLUMN_MIGRATIONS` 幂等加 `show_sessions` 列。真实 HTTP 实测：跨年场内场¥600、12月31号看台¥400、普通场看台¥150、只说"看台"反问，三基准价不变；回归 68/68 + ai 15/15 + seat 39/39 + date 8/8 全绿。**测试脚本** `tests/session_pricing_regression.py`（tests/ 被 gitignore，本地脚本不入库）。细节见 `.workbuddy/memory/2026-12-11.md`。
>
> 交接时间：2026-12-03 14:45
> 交接原因：换 WorkBuddy 账号，新账号没有旧的会话记忆
> 接手顺序：先读本文 → 再读 `.workbuddy/memory/MEMORY.md` → 需要细节再看当天日志（`.workbuddy/memory/2026-12-09.md` 为最新）

> **⚠️ 2026-12-09 15:10 更新（最新）**：自有票单一真相源落地。闲鱼新增内部读写接口 `GET/PUT/DELETE /api/v1/internal/owned-tickets`（`X-Internal-Token` 鉴权、白名单字段、软删、审计日志）；票务彻底删除 Mongo `ownedTickets` 副本与 CRUD，改为代理闲鱼接口 + 比价接口 `/api/owned-tickets/price-check`；模板页「闲鱼自有票」面板可勾选比价、改价/卖掉/删除并直接回写闲鱼。商品档案勾选区补明星名标签、搜索、全选筛出结果。**比价公式**：`建议售价 = 向上取整(max(群价×(1+percent%)+extra, 群价+模板加价) + 群加价)`，当前配置下 = 群价+模板加价（如 3400+200=3600）；±5% 或 ±¥50 内算合理。**大坑**：闲鱼内部令牌以 DB `xy_system_settings.security.internal_api_token` 为准并覆盖 .env，票务 `XIANYU_INTERNAL_TOKEN` 必须同步为 DB 值否则 401。回归全绿（票务 45/45+5/5+契约6/6，闲鱼 AI15/15+seat39/39+契约6/6），三基准价不变。回滚 tag `rollback-20261209-before-owned-retire`。细节见 `2026-12-09.md`。
>
> **⚠️ 2026-12-09 14:10 更新**：日期范围识别（票务 `f447235`，tag `date-ranges-20261209`）。支持 `12-18~21`、跨月跨年 `2027-01-02 ~ 05、01-07 ~ 10`、点分隔 `12.18.19.20` 展开；完整日期 key 优先防跨月串价。回归 44/44 + 5/5，三基准价 HTTP 实测通过。**踩坑**：第一版动了 `extractShowDays` 导致 20号980 从 ¥1400 掉线（表头识别被打乱），已修复——改日期逻辑后必须重启 4000 真实 HTTP 验基准，光跑 npm test 不够（脚本 HTTP 用例可能打旧进程）。细节见 `2026-12-09.md`。
>
> **⚠️ 2026-12-09 13:50 更新**：三件事——①自有票表格批量导入 `f00dba1`（tag `owned-import-20261209`）；②票务前端鉴权报错修复（仅重建 dist）；③QQ 推送现状调查（只读未改）。细节见 `2026-12-09.md`。
> - **自有票导入**：`/owned-tickets/import-preview`（只解析不写库）+ `/import-commit`（replace 只改 status='removed' 软删除）；解析在 `common/services/owned_ticket_import.py`（xlsx/csv、合并日期向下填充、cat2-1318→1318、已售→sold 价格置0、座位进 note）。售价直接进 sale_price 不加价。前端 OwnedTickets 页「批量导入表格」按钮。**不支持老 .xls**，存成 .xlsx/.csv。
> - **票务 4000 鉴权报错**：P0 改了 src 没重建 dist，浏览器跑旧 JS 不带 token → 报「缺少 X-Ticket-Admin-Token」。`cd client && npm run build` 后强刷即可。
> - **QQ 推送**：真做了（`d28dbf0`），付款自动推，但两处 .env 都关着、没填 QQ 号，所以收不到。要启用：装 NapCat/go-cqhttp + 填 `QQ_NOTIFY_ENABLED/API_URL/GROUP_ID`。**文档旧变量名 `QQ_NOTIFY_BASE_URL/TARGET_QQ` 是错的**。
> - **没做**：日期范围识别（`12-18~21` 只认到 18）、截图 AI 识别（没配 Key）、Windows OCR 上服务器会挂。

> **⚠️ 2026-12-09 13:14 更新**：修复「商品档案选择列表仍显示已下架商品」（小米9 两台）。闲鱼 `a2b5579`，tag `offline-filter-20261209`，改前 = `239299b`。
> - 根因：本地缓存表 `xy_catalog_items` 只增量 upsert、从不回收平台下架商品；`item_options` 又全量返回无过滤。metadata 里的 `item_status_desc` 是旧快照，不能用。
> - 改动：`XYCatalogItem.is_offline`（Boolean，迁移幂等加列）→ 完整翻页同步时 `_mark_absent_items_offline()` 打标缺席商品（**不删数据**；增量/截断/出错不回收，防误杀）→ options 接口 SQL 层只返回在售 + 已绑档案的下架商品补回（带 `offline=true`）→ 前端下架项置灰禁用勾选。
> - 手工 SQL：`UPDATE xy_catalog_items SET is_offline=1 WHERE item_id IN ('1101584966869','1103380334935');`（两条手机商品，未绑档案，已执行）
> - 验证：`tests/test_offline_item_options.py` 8 用例 7 通过 0 失败 1 跳过（tests/ 被 gitignore）。接口 19→17 条，手机消失，档案 16/17 完好。7 个端口全在跑。
> - **注意**：日常定时同步是增量（`stop_when_page_all_existing=True`），不会自动回收下架商品；偶尔需在商品管理页做一次完整同步（不设 max_pages）才会自动打标。

> **⚠️ 2026-12-08 14:50 更新**：三票源融合 + 配置化落地。闲鱼 `bec8b34`、票务 `eadd104`；回滚点 `rollback-20261208-before-routing`（闲鱼）/ `rollback-20261208-before-ownedonly`（票务）。
> - **三票源路由**（`common/services/quote_route.py`）：商品档案新增 `ticket_template_id`（显式绑定票务模板，替代靠标题猜）+ `quote_route`（auto/group_only/owned_only）。优先级 **自有票命中 > 群票 > 没有**；代拍仍走自带价目表、不查票务。纸质票可标 owned_only 不查群。线上与沙盒共用 `resolve_quote_route()`。
> - **票务** `/api/ask` 新增 `allowOwnedOnly`：模板没关联群但有自有票时也能报价（命中报 salePrice、不匹配 level=no 不编价），群票行为不变。
> - **逐档报价配置化**：识别词表（含老板明确的「加多少=卖价」）、无日期反问话术、汇总格式、含糊词检测，全部搬到 `/seat-rules`「逐档报价」配置组（`ai.seat_rules.face_breakdown`），改话术不用改代码。
> - **沙盒试聊**：模板ID/商品ID 改为下拉选名字，不用手填 ID。
> - **踩坑**：沙盒 `route_info` 初始化时 template_id 为空，会把显式传入的模板ID冲掉 → 基准价掉线；已改为用 `request.template_id` 初始化。线上链路靠商品标题猜模板，未受影响。
> - 验收：闲鱼 seat 39/39 + ai 15/15 + 同步 3/3 + 契约 6/6；票务 32/32 + 5/5。基准 ¥1400 / 21号没有 / 多日期反问 / 逐档 ¥1200+¥1400 全通过。章程见 `docs/项目章程-2026-12-08.md`。

> **⚠️ 2026-12-08 更新（以此为准）**：同日三批落地——①硬编码整改 `a01f40e`；②AI 总控「同步到所有账号」按钮 + P0 基线统计 `dbe848c`；③P1 多日期/票面冲突反问确认 `54fda31`（tag `p1-slot-validator-20261208`，`/seat-rules` 第 7 个开关 `slot_conflict_clarify` 可一键关）。**P2 受限工具调用挂起**（P0 数据显示多轮组合查询仅 10%，未到 20% 触发线）、**P3 完整 Agent 不做**。硬编码整改明细：`a01f40e`（tag `hardcode-fix-20261208`，改前 `rollback-20261208-before-hardcode-fix`）。VIP/SVIP 从 `area_words` 剔除并做存量迁移（问「VIP多少钱」不再误报区域）；提示词/默认规则书/问价台常量/代拍成功率里的明星名与硬编码话术全部清掉；问价台透传 `seatRules`。全量回归绿（闲鱼 seat 28/28 + ai 15/15 + 契约 6/6；票务 27/27 + 契约）。**待老板决策**：`websocket/.env:41` 的 `TICKET_BRIDGE_TEMPLATE_NAME=蔡徐坤` 要不要清空（backend-web 不读 .env，问价台兜底为空，两边行为不一致）。另产出 `docs/客服Agent与Workflow路线分析-2026-12-08.md`：当前是 workflow 不是 Agent，建议保持骨架 + 最多一轮受限只读工具调用。细节见 `.workbuddy/memory/2026-12-08.md`。

> **⚠️ 2026-12-07 更新**：新增「沙盒试聊」——AI 总控页最下面，填账号ID、自己当客户打字，AI 走真实链路（票务报价 → 提示词 → 模型 → 闸门）回话，但**不发消息不写库**。已提交 `9b7621a`（tag `ai-preview-sandbox-20261207`，改前 `rollback-20261207-before-preview`）。
> 今天开机后 MySQL/Mongo/4000/8089/8090/9000 全部没起；**Mongo 必须用 `--dbpath D:\develop\Code\wx-cli-ticket\data\db`**，用 `D:\develop\MongoDB\mongod.cfg` 会得到空库（模板 0 个、AI 拿不到价）。
> 细节、验收记录、恢复顺序见 `.workbuddy/memory/2026-12-07.md`。

> **⚠️ 2026-12-04 更新**：第 10 节「8 个文件未提交 / 服务已停」已过时。
> 上一版改动已入库 `c929af3`；AI 拟人化改造已入库 `9246b20`（回滚点 tag `rollback-20261204-before-ai-humanfix`）。
> 8090 websocket 已启动（`/health` 200）；8089/4000/9000 在跑，8091 scheduler 未启。
> 细节与验收见 `.workbuddy/memory/2026-12-04.md`。

---

## 0. 一句话现状

两套系统都在本机跑着：闲鱼自动回复（Python）负责收消息、发回复，票务查价（Node）负责算价。
**当前这一轮「AI 主规则书搬到总控」的代码已经改完、编译通过，但服务停着、接口没实测、代码没提交。**
接手后第一件事是：起服务 → 按第 10 节验证 → 提交。

---

## 1. 接手后按这个顺序做

1. 确认基础服务在跑：MySQL 3306、Redis 6379、Mongo 27017。
2. 起两个 Python 服务（8089、8090），命令见第 3 节。
3. 确认票务 4000、闲鱼前端 9000 还在（当前在跑）。
4. 按第 10 节的 6 步验证这一轮改动。
5. 验证通过后提交两个仓库的 dev 分支。
6. 把验证结果补写进 `.workbuddy/memory/2026-12-03.md`。

---

## 2. 系统全貌

```
闲鱼买家发消息
   ↓  websocket 8090（登录的闲鱼账号）
ticket_price_bridge.py
   ↓  拉 /api/templates 选模板 → 调票务 /api/ask
票务 4000（Node）算价、加价
   ↓  返回 reply / quote / level / knowledge
闲鱼侧 AI 润色（DeepSeek，只改说法不改价）
   ↓  价格闸门 guard_ticket_reply() 复核
发回买家
```

- 闲鱼仓库：`D:/develop/Code/xianyu-auto-reply`（dev 分支）
- 票务仓库：`D:/develop/Code/wx-cli-ticket`（dev 分支）
- 两个仓库都已建 `dev`，所有改动提交到 `dev`。

---

## 3. 服务与端口

| 端口 | 服务 | 启动命令（在对应目录下） |
|---|---|---|
| 3306 | MySQL | 系统服务，常驻 |
| 6379 | Redis | 系统服务，常驻 |
| 27017 | MongoDB | `mongod --dbpath D:/develop/Code/wx-cli-ticket/data/db` |
| 4000 | 票务后端 + 前端静态 | `cd D:/develop/Code/wx-cli-ticket && node server/src/index.js` |
| 5173 | 票务前端 dev（可选） | `cd D:/develop/Code/wx-cli-ticket/client && npm run dev` |
| 8089 | 闲鱼后台 API | `cd D:/develop/Code/xianyu-auto-reply/backend-web && <PY> -u main.py` |
| 8090 | 闲鱼 websocket | `cd D:/develop/Code/xianyu-auto-reply/websocket && <PY> -u main.py` |
| 8091 | 闲鱼 scheduler（可选） | `cd D:/develop/Code/xianyu-auto-reply/scheduler && <PY> -u main.py` |
| 9000 | 闲鱼前端 preview | `cd D:/develop/Code/xianyu-auto-reply/frontend && npx vite preview --port 9000` |

`<PY>` 统一用：

```
C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe
```

后台登录：`admin / 123456`。

---

## 4. 起服务铁律（都是踩过的坑）

1. **Mongo 必须指对 dbpath**：`D:/develop/Code/wx-cli-ticket/data/db`。用默认目录会连到一个空库，票务模板显示 0 个。
2. **4000 起不来先查端口**：多半是旧进程没退，`EADDRINUSE`。先 kill 占用 4000 的进程再起。
3. **Python 必须用上面那个完整路径**，直接敲 `python` 可能指向别的版本或不存在。
4. **改了票务前端必须重建**：`cd D:/develop/Code/wx-cli-ticket/client && npm run build`，然后浏览器强刷。
5. **改了闲鱼前端必须重建**：`cd D:/develop/Code/xianyu-auto-reply/frontend && npx tsc --noEmit && npx vite build --emptyOutDir false`。不要让它清空 dist（有历史构建产物），所以带 `--emptyOutDir false`。
6. 后台密码试错太多会把 admin 锁住，解锁 SQL：
   ```sql
   update xy_users set login_fail_count=0, login_locked_until=NULL where username='admin';
   ```
7. 停服务后重启，要等 2-3 秒端口释放；刚停就起会失败。

---

## 5. 关键目录与文件

### 闲鱼 `D:/develop/Code/xianyu-auto-reply`

| 文件 | 作用 |
|---|---|
| `websocket/app/services/xianyu/xianyu_async.py` | 闲鱼消息主流程、订单检测、成交钩子 |
| `websocket/app/services/xianyu/auto_reply_service.py` | 自动回复、票务桥真发、AI 润色入口 |
| `websocket/app/services/xianyu/ai_reply_engine.py` | AI 提示词拼装（`compose_system_prompt`）、调模型 |
| `websocket/app/services/xianyu/ticket_price_bridge.py` | 闲鱼 → 票务 `/api/ask`，自动选模板 |
| `common/services/ai_playbook.py` | 规则书结构、底线规则、`render_ticket_quote` |
| `common/services/global_ai.py` | **本轮重点**：全局 Key/主规则书、合并、diff |
| `common/services/qq_notifier.py` | QQ 成交通知（OneBot11 / NapCat） |
| `backend-web/app/api/routes/ai_global.py` | AI 总控接口 |
| `backend-web/app/api/routes/ai_playbook.py` | 规则书接口（本轮改成"继承 + 微调"） |
| `backend-web/app/api/routes/ticket_bridge.py` | 问价台后端接口 |
| `frontend/src/pages/aiGlobal/AIGlobal.tsx` | AI 总控页面（本轮加了主规则书编辑） |
| `frontend/src/pages/aiPlaybook/AIPlaybook.tsx` | AI 规则书页面（本轮改成账号微调） |
| `frontend/src/pages/ticketBridge/TicketBridge.tsx` | 闲鱼问价台页面 |
| `frontend/src/pages/accounts/Accounts.tsx` | 账号管理、AI 设置弹窗（本轮折叠了 API 配置） |

### 票务 `D:/develop/Code/wx-cli-ticket`

| 文件 | 作用 |
|---|---|
| `server/src/ask.js` | 查价主逻辑、候选筛选、`buildReply`、票面清单模式 |
| `server/src/facts.js` | 从问题里抽日期、票面、票档、区域 |
| `server/src/quotesByDate.js` | 按日期聚合各票档最低靠谱报价 |
| `server/src/tierCatalog.js` | 票档常识（票面/区域/票档） |
| `server/src/shows.js` | 场次识别，过滤别的艺人 |
| `server/src/parse.js` | 群消息解析、`sanitizeForPrice` 清洗脏价 |
| `server/src/routes.js` | `/api/ask`、`/api/templates` 等路由 |

---

## 6. 业务规则（老板红线，不能改）

1. **群里价格 = 拿货价，绝不能直接发客户，必须加价。**
2. 加价唯一入口：
   - 全局：票务「客服问答 → 报价规则」，`percent / minMargin / extra=200`
   - 模板级：`template.markup`，替代全局，不叠加
   - 闲鱼侧没有加价代码，别去那边找。
3. **自有票优先**：`ownedTickets` 命中直接报 `salePrice`（markup=0）；sold 或票档不符才回落群票。
4. **客户报了什么日期，就按那个日期报**；对不上宁可说没有，绝不拿别天/别档的价糊弄。
5. 票面数字（1688/988/788/980/680）是**面值不是售价**；内场/看台/VIP/SVIP 是区域或票档。
6. 不承诺"保证有票/百分百真票/绝对能进场"，不承诺发货时间。
7. 只接待客户，不做发货/售后功能。
8. 测试阶段真发只允许：樱花飞舞（1620778109）→ 保证有票（2207900297890），单向，避免死循环。别对真实客户压测。

---

## 7. AI 架构（本轮改动核心）

### 三层，从上到下

```
AI 总控（全局一份）
  ├─ Key / 服务商 / 模型
  ├─ 主规则书：身份、语气、字数、行为准则、额外要求、禁词
  └─ 补充说明：票面常识、话术底线等自由文本（Word 上传或页面录入）

AI 规则书（按账号，可留空）
  └─ 只存「和总控主规则不一样的那几条」= ai_playbook_override

账号 AI 设置（按账号）
  ├─ AI 开不开
  ├─ 介入档位：off / quote_only / quote_guide / full
  ├─ 本账号补充规则 ai_account_notes
  ├─ 回复时间段
  └─ 高级（默认收起）：单独指定 Key / 模型
```

### 存储位置

- 全局：`xy_system_settings` 表，键前缀 `ai.global_*`
  - `ai.global_api_key` / `ai.global_provider_type` / `ai.global_base_url` / `ai.global_model_name`
  - `ai.global_rules`（补充说明纯文本）/ `ai.global_rules_filename`
  - `ai.global_enabled`
  - `ai.global_playbook`（**本轮新增**，主规则书 JSON）
- 账号：`xy_accounts.metadata_json.ai_reply_settings`
  - `ai_playbook_override`（**本轮新增**，只存微调差异）
  - `ai_playbook`（老字段，兼容用：没存过 override 的老账号，把它整本当微调，行为不变）
  - `ai_account_notes` / `ai_chat_mode` / `ai_enabled` / `ai_time_range_*`

### 合并顺序（必须保持一致）

`common/services/global_ai.py`：

```
merge_global_into_settings(账号设置, 全局设置)
  → 全局 Key/模型优先，全局没配才回退账号老配置
  → merged["global_playbook"] = 全局主规则书
  → merged["ai_playbook"] = merge_playbook(全局主规则书, 账号 override)
```

`ai_reply_engine.compose_system_prompt()` 拼 prompt 顺序：

```
全局规则块（补充说明）
→ render_playbook(合并后的 ai_playbook)
→ 本账号补充规则
→ 本次报价（唯一价格来源）
→ 介入档位规则
```

### 规则书保存逻辑（本轮改了）

- 前端提交的是"编辑后的完整规则书"。
- 后端 `diff_playbook(全局主规则书, 提交的)` 只把不一样的部分写进 `ai_playbook_override`，并 `pop("ai_playbook")`。
- 结果：账号页看到的是合成后的完整值，但库里只存差异；"跟随总控"按钮会把完整值填回全局值，保存后 diff 为空 = 清空微调。

### 价格锁死链路（不能动）

1. 价格只来自票务 `/api/ask` 返回的 `quote`。
2. `render_ticket_quote()` 明确告诉 AI：参考话术只供理解，必须用自己的话重写，数字/票面/日期/位置一字不能改。
3. AI 返回后 `guard_ticket_reply()` 复核价格，发现改价就回退票务原文。
4. 票档常识里的 1688/980 只是面值，禁止当售价。

### AI 不是训练出来的

DeepSeek Key 不等于训练。AI 只做最后润色，价格和事实由代码锁定。规则书/Word 是每次请求时随 prompt 递进去的"开卷小抄"，换模型、换服务器都有效。

---

## 8. 本机关键 ID

| 名称 | ID |
|---|---|
| 樱花飞舞（买家测试号） | `1620778109` |
| 保证有票（卖家自动回复号） | `2207900297890` |
| 容祖儿商品 | `1104839433994` |
| 容祖儿模板 | `a7c3764dac0eb27e7a8d90bd` |
| 蔡徐坤模板 | `fc3958be74439bdc4795a242` |
| 烧饼模板 | `86cb7361fdcf5b6a5ce209c0` |
| 边伯贤模板 | `f41d491b2cf8f7ebe736454e` |

---

## 9. 验收基准（回归用例）

| 场景 | 期望 |
|---|---|
| 容祖儿「20号980多少钱」 | 报价 ¥1,400（已加价） |
| 容祖儿「21号980」 | 如实说没有，不乱报 |
| 蔡徐坤「29号1988内场」 | 6 区 ¥3,800 |
| 「29号还有票吗」 | 罗列 29 号各票档，不只报一个最低价 |
| 「都有什么票面啊」 | 列票面 + 区域/票档，不报售价 |
| 「11」「还有票吗」 | 反问日期和票面，不乱报数字 |
| 群里 `1400出24号980连-529/532` | 不出现 ¥730（529/532 是区域编号，不是价） |

接口自测：

```bash
curl -s -X POST "http://127.0.0.1:4000/api/ask" \
  -H "Content-Type: application/json" \
  -d '{"templateId":"a7c3764dac0eb27e7a8d90bd","question":"20号980多少钱"}'
```

---

## 10. 本轮未完成（接手重点）

### 10.1 已改但未提交的文件（8 个）

```
backend-web/app/api/routes/ai_global.py
backend-web/app/api/routes/ai_playbook.py
common/services/global_ai.py
frontend/src/api/aiGlobal.ts
frontend/src/api/aiPlaybook.ts
frontend/src/pages/accounts/Accounts.tsx
frontend/src/pages/aiGlobal/AIGlobal.tsx
frontend/src/pages/aiPlaybook/AIPlaybook.tsx
```

已做：`py_compile` 通过、`npx tsc --noEmit` 通过、`vite build` 通过。
**未做：接口实测、服务重启、提交。**

### 10.2 当前服务状态

- 4000 票务：在跑（PID 2732）
- 9000 闲鱼前端：在跑（PID 33404）
- **8089 后台：已停**
- **8090 websocket：已停**

### 10.3 验证步骤（按顺序）

先起服务：

```bash
cd "D:/develop/Code/xianyu-auto-reply/backend-web" && "C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe" -u main.py
cd "D:/develop/Code/xianyu-auto-reply/websocket" && "C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe" -u main.py
```

（两条分开在两个终端/后台任务里跑。）

1. **总控读取**：`GET /api/v1/ai-global` 应返回 `playbook` 和 `catalog`。
2. **总控保存**：`PUT /api/v1/ai-global` 带 `playbook`，再 GET 确认 `ai.global_playbook` 已落库。
3. **账号继承**：`GET /api/v1/ai-playbook/1620778109`，应看到 `playbook` 是合成后的、`configured=false`、`override={}`。
4. **账号微调**：PUT 一份改过 `extra_rules` 的完整 playbook，再 GET，`override` 里应只有 `extra_rules`，`configured=true`。
5. **清空微调**：把 `global_playbook` 原样 PUT 回去，`configured` 应变回 `false`。
6. **前端**：浏览器强刷 `http://127.0.0.1:9000/ai-global`，确认主规则书能编辑；再开 `/ai-playbook`，确认顶部显示"完全继承总控"；账号管理里 AI 弹窗的 API 配置默认收起。

登录拿 token：

```bash
TOKEN=$(curl -s -X POST "http://127.0.0.1:8089/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"123456"}' \
  | "C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe" -c "import sys,json;print(json.load(sys.stdin)['token'])")
```

### 10.4 提交

```bash
git -C "D:/develop/Code/xianyu-auto-reply" add -A
git -C "D:/develop/Code/xianyu-auto-reply" commit -m "feat: 主规则书全局化，规则书改为账号微调，账号API配置折叠"
```

票务仓库本轮没改，不用提交。

### 10.5 本轮之后还能做的

- QQ 成交通知要老板装 NapCat（或 go-cqhttp），开 HTTP API（默认 3000），填 `QQ_NOTIFY_BASE_URL`、`QQ_NOTIFY_TARGET_QQ`，再把 `QQ_NOTIFY_ENABLED=true`。默认是关的。
- 票档常识（1688/988/788、VIP/SVIP）需要在票务模板的"票面档位"里填，代码不会写死。
- 多艺人模板路由目前靠"问题 + 商品标题"关键词打分，新艺人多了要补关键词。

---

## 11. 已知风险

1. **闲鱼风控**：会推"安全问卷"卡（引流_钓鱼欺诈）。别对真实客户高频压测；回复已有 3-15 秒随机延迟和话术轮换。
2. **AI 编价**：任何绕过 `render_ticket_quote` + `guard_ticket_reply` 的改动都会导致乱报价，赔真钱。
3. **Mongo 空库**：dbpath 指错会显示 0 个模板，先查这个再查代码。
4. **前端改了没生效**：90% 是没重建 dist 或没强刷。
5. **账号 403 / 登录弹窗**：cookie 过期，走扫码恢复；后台静默续期在 `cookie_renew_browser_service.py`。
6. **端口占用**：重启前先查 `Get-NetTCPConnection -State Listen -LocalPort 4000,8089,8090,9000`。

---

## 12. 常用命令速查

```bash
# 端口占用
Get-NetTCPConnection -State Listen -LocalPort 4000,8089,8090,9000 |
  Select-Object LocalPort,OwningProcess | Sort-Object LocalPort

# 杀进程
Stop-Process -Id <PID> -Force

# 闲鱼前端编译 + 构建
cd "D:/develop/Code/xianyu-auto-reply/frontend"
npx tsc --noEmit
npx vite build --emptyOutDir false

# 后端语法检查
"C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe" -m py_compile <文件>

# 票务模板列表
curl -s "http://127.0.0.1:4000/api/templates"

# 问价台
# http://127.0.0.1:9000/ticket-bridge
```

---

## 13. 交接检查清单

- [ ] 读完本文和 `.workbuddy/memory/MEMORY.md`
- [ ] MySQL / Redis / Mongo 都在
- [ ] 4000、9000 在跑
- [ ] 8089、8090 已重新启动
- [ ] 第 10.3 节 6 步验证通过
- [ ] 8 个文件已提交到 dev
- [ ] 验证结果补写进 `.workbuddy/memory/2026-12-03.md`

---

## 14. 最近提交基线

闲鱼 `dev`：

```
b4a9a3e feat: 代拍定价改为区域为主（内场/看台），票面作为资料库保留按票面定价口子
cf4a6e3 feat: 商品档案支持多商品共用，代拍禁说佣金
58f5a8a feat: 商品档案支持代拍与纸质票分流，代拍走自带价目表不查群
dccf04e feat: 主规则书全局化，规则书改为账号微调，账号API配置折叠
3c99236 feat: AI Key 与总规则全局化，账号只留开关与细节
d28dbf0 feat: AI 注入票档常识并接入 QQ 成交通知
b41099b feat(ai): DeepSeek润色接入 + 票务桥真发前AI润色 + 自有票/话术模板/AI规则书/防风控档位
```

票务 `dev`：

```
7392ab1 feat: 问价返回票档常识并支持票面清单问答
956896d feat(ask): /api/ask 支持传入自有票列表参与查价
4204d26 fix(ask): 挡住座位区号被当票价 + 模糊问价不再乱报数字
```

---

## 15. 商品档案：一份档案多商品（最新）

### 是什么
`/item-profiles` 页面已从「每商品一份档案」升级为「一份档案勾选多个商品共用」。
比如「汪苏泷代拍」填一份价目表 + 规则答案，勾选 A/B 两个账号上的三个商品即可，
三处报价完全一致，不用重复填。**一个商品只能属于一份档案**（后端有冲突检测）。

### 数据模型（重要）
`xy_item_profiles` 表：
- `targets` JSON = `[{account_id, item_id}, ...]` —— **唯一真相源**。
- `name` = 档案名；`account_id`/`item_id` 只是 targets[0] 的镜像，兼容旧查询，别当主数据用。
- 已去掉旧唯一键 `uk_item_profile_account_item`；`init_database.migrate_columns` 会自动 drop 它并补 name/targets 列。
- 反查入口统一走 `item_profile_service.normalize_targets()` 和 `load_item_profile(session, account_id, item_id)`。

后端路由：`GET/DELETE /api/v1/item-profiles/by-id/{id}` 按档案操作；
`GET /{account_id}/{item_id}` 保留按商品反查；PUT body 用 `id` 更新、`targets` 传多商品；
旧客户端只传 `account_id/item_id` 仍可用（自动包成单元素 targets）。

### 代拍话术红线（补充）
- 闸门新增 `DAIPAI_FORBIDDEN_WORDS=("佣金","后台")`，只对代拍票生效。
- **不要禁「本金」**：标准话术「票面本金我做链接时一起放进去」里就有，禁了会误伤正确报价。

### 验收状态
全量自动化测试 **53 PASS / 0 FAIL**（脚本 `%TEMP%/xy_full_test.py`，测试数据 TEST_ACC_* 跑完已删）：
多选保存/反查/冲突/更新移除、权限、CSV 模板、服务层多账号读同一档案、prompt 分层、
闸门（报上限/让下限/区间内放行、破下限/甩区间/身份证/佣金拦截）、纸质票老链路、
票务三回归（¥1,400 / 如实说没有 / 6区¥3,800）、5 个前端页面。

测试脚本坑：从仓库根目录跑必须显式注入 `MYSQL_HOST=127.0.0.1` +
`MYSQL_USER=xianyu/MYSQL_PASSWORD=xianyu@2026/MYSQL_DATABASE=xianyu_data`，
否则 `.env` 不加载、`load_item_profile` 的 `except` 把连接失败吞成 None。服务本身不受影响。

---

## 16. 商品档案：代拍定价维度改为「区域为主、票面为辅」

### 为什么改
业务文档写的是「看台（680/980/看台随机）、内场（必须清楚）」「内场 > 看台」，
说明老板实际是按**区域**定价的，不是按票面。但少数演出（如徐良内场≈200、看台≈300）
和少数按票面分档的商品，仍需票面维度——所以**两个维度都留，区域为主**。

### 数据结构（`common/services/item_profile_service.py`）
- `price_table[]` 行：`{area, face, round, seat_type, min, max}`，`area` 新增且为主维度。
  老数据只有 `face` 的照常工作（`area` 读成空串）。
- `face_values[]` 从纯数字数组升级为**票面资料库** `[{value, area}]`。
  老格式 `[980, "VIP"]` 由 `normalize_face_values()` 自动兼容，不用手工迁移。

### 匹配逻辑（核心）
`_row_score(row, area, rnd, seat, faces, famap)`，`famap = face_area_map(face_values)`：

1. **双向互推**：行填了 `area` 就按区域匹配；行只填 `face` 就用资料库反查它属于哪个区域。
   客户说「980」→ 资料库把它翻译成「看台」；客户说「看台」→ 该区域内所有票面都算命中。
2. **不匹配直接淘汰**（返回 0），不再只是「不加分」：客户明确说了区域/票面/批次/座位，
   而行上填的值对不上 → 直接不报，让 AI 反问。原来靠加分蒙混会报错档价。
3. **票面意图过滤**：客户问题里的数字只有出现在资料库或价目表 `face` 里才算「票面」，
   避免客户随口说的价格/张数被误当票面导致整表淘汰。
4. 客户什么都没说清 → 返回 `level=list` 清单，让 AI 罗列后反问，仍不编单一价。

### 前端（`frontend/src/pages/itemProfiles/ItemProfiles.tsx`）
- 价目表列：**区域 | 票面 | 批次 | 座位 | 下限 | 上限**；票面占位符写「可空」。
- 区域输入用 `datalist`（内场/看台/VIP/SVIP），可自由输入其它（如「6区」）。
- 票面清单从逗号串改成**逐行「票面 + 区域」**，并提示「填了 AI 才能听懂客户报的票面数字」。
- CSV 模板/导入新增 `area` 列，列序：`account_id,item_id,area,face,round,seat_type,min,max`。

### 验收状态
`%TEMP%/xy_area_test.py`：**73 PASS / 0 FAIL**。含区域矩阵 9 例、票面定价 5 例、
混合档案 3 例、CSV 导入保 area、闸门 7 例、prompt/报价块、纸质票回归、票务三回归、5 个前端页面。
测完 4 份 TEST_AREA_* 档案已删，线上档案数保持 0。

### 配置口径（告诉老板）
- 按区域定价：填 `区域`，`票面` 留空。
- 按票面定价：`区域` 留空，填 `票面`。
- **票面资料库一定要填区域**，否则客户只报票面时 AI 无法判断内场/看台，会反问。
