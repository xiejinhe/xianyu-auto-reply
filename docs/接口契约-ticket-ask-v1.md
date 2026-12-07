# 接口契约：ticket ask v1（冻结版）

- **契约版本**：`ticket-ask-v1`
- **状态**：冻结。两个仓库共同遵守：`wx-cli-ticket`（提供方）、`xianyu-auto-reply`（消费方）。
- **唯一跨系统接口**：`POST /api/ask`；配套只读接口 `GET /api/templates`。
- **端口**：票务 `http://127.0.0.1:4000`；闲鱼后台 `http://127.0.0.1:8089`；闲鱼 websocket `http://127.0.0.1:8090`。
- **守约测试**（两边都必须有，任何一边红了都算契约破坏）：
  - 票务仓：`wx-cli-ticket/tests/contract.mjs`（零依赖，Node 内置 fetch，失败 `exit 1`）
  - 闲鱼仓：`xianyu-auto-reply/tests/test_api_contract.py`（零依赖，标准库 urllib + unittest）

> 本文件只冻结「跨系统可读字段」。实现内部字段（`answer`、`sources`、`knowledge`、`stats.cheapest` 等）可以继续加，但不能删改下面列出的字段。

---

## 1. `POST /api/ask`

### 1.1 请求体

| 字段 | 必填 | 类型 | 约束 |
| --- | --- | --- | --- |
| `templateId` | 是 | string | 非空；来自 `GET /api/templates` 的 `_id` |
| `question` | 是 | string | 非空，`trim()` 后长度 `<= 500` |
| `limit` | 否 | number/string | 整数 `1..100`，默认 `15`；越界或非数字由服务端夹到 `[1,100]` |
| `ownedTickets` | 否 | array | 闲鱼侧自有票库存；元素字段见实现，缺省/null 表示不传 |

校验失败时返回 `{"ok": false, "error": "<原因>"}`（HTTP 200 或 4xx 均可），**不返回**下面的成功字段。

### 1.2 响应顶层必备字段（成功时全部必须有）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | boolean | 成功必须为 `true` |
| `level` | string | 档位：`yes` / `maybe` / `near` / `no` / `vague` / `catalog` / `list` |
| `quote` | object \| null | 仅 `level === 'yes'` 时为对象；其余档位必须为 `null` |
| `reply` | string | 可直接发给客户的一句话 |
| `quote_id` | string | 本次报价事件 ID，格式 `q_<32hex>`，正则 `^q_[0-9a-fA-F]{32}$` |
| `event` | object | 报价事件快照，见 1.4；**任何档位都必须返回** |
| `stats` | object | 统计信息，至少含 `matched` / `found` / `level` |

允许继续返回额外字段（如 `answer`、`model`、`intent`、`where`、`sources`），消费方不得依赖它们做价格判断。

### 1.3 `quote`（仅 `level === 'yes'`）

必备字段全部为 number：

`cost`、`unit`、`qty`、`total`、`costTotal`、`profit`、`marginPct`

且满足：

- `total === unit * qty`
- `costTotal === cost * qty`
- `profit === total - costTotal`
- `marginPct` 为对售价的毛利百分比（四舍五入到 1 位小数）

基准回归值（测试数据存在时）：容祖儿 `20号980多少钱` → `quote.unit === 1400`；蔡徐坤 `29号1988内场` → `quote.unit === 3800`。

**非确认档位**（`level !== 'yes'`）：`quote === null`，且 `reply` 不得出现价格标记。价格判定口径两边统一为：

```text
/[¥￥]/  或  /元/  或  /一张多少钱/  命中即视为「带价」
```

`reply` 里可以出现客户自己说的票面/日期数字（如「您问的980票面」），但不得出现带 `¥`/`元` 的金额。

> **v1 已知例外**：`level === 'list'`（当日票档罗列）当前 `quote=null` 但 `reply` 带价，价目在 `quotes[]` 里。契约测试**不覆盖** `list` 档位；若要把它纳入「非确认无价」约束，必须升 v2 并同时改两边测试。消费方现在也不要从 `list` 的 `reply` 里解析单价。

### 1.4 `event`（任何档位必备）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `template_id` | string | 与请求的 `templateId` 一致 |
| `question` | string | 客户原问句 |
| `facts` | object | 结构化事实，见下 |
| `level` | string | 必须与顶层 `level` 一致 |
| `hit_source` | string | 命中的票源/来源标识；没有时为空字符串 |
| `cost_price` | number \| null | 单张成本；`yes` 时必须是 number 且等于 `quote.cost` |
| `sale_price` | number \| null | 单张对客价；`yes` 时必须是 number 且等于 `quote.unit` |
| `qty` | number | 本次数量，整数 `>= 1`；`yes` 时等于 `quote.qty` |
| `total_price` | number \| null | 总价；`yes` 时必须是 number 且等于 `quote.total` |
| `markup_rule_id` | string | 加价规则标识；没有时为空字符串 |
| `rule_summary` | string | 加价规则摘要；没有时为空字符串 |
| `ask_at` | string | ISO-8601 时间字符串，`Date.parse` / `datetime.fromisoformat` 可解析 |

`event.facts` 必备子字段：

| 字段 | 类型 |
| --- | --- |
| `dates` | array |
| `faces` | array |
| `sections` | array |
| `qty` | number \| null |
| `budget` | number \| null |
| `artists` | array |

`quote_id` 与 `event` 在 `yes` / `no` / `maybe` / `vague` / `catalog` 等所有档位都要返回，闲鱼侧不得过滤掉。

---

## 2. `GET /api/templates`

返回：

```json
{ "ok": true, "templates": [ { "_id": "string", "name": "string", "keyword": "string|null", "...": "其他可选字段" } ] }
```

- `ok` 必须为 boolean `true`；`templates` 必须为 array。
- 每一项 `_id`、`name` 必须是 string（允许空 `keyword`）。
- 其余字段（`groupFreq`、`faceValues`、`showDates`、`markup` …）是可选扩展，消费方不得假设一定存在。

---

## 3. 兼容性规则

| 变更类型 | 例子 | 处理 |
| --- | --- | --- |
| 向后兼容 | 新增顶层字段、新增 `event` 子字段、新增 level 枚举值 | 可直接发，但建议同步更新本文档的「可选字段」清单 |
| **不兼容** | 删除/重命名任何上述字段；改类型或必填性；`quote_id` 格式变化；`quote` 字段增减；`yes` 判定语义变化；`q_<32hex>` 改算法；非确认档位开始带价 | **必须升版本号**（`ticket-ask-v1` → `ticket-ask-v2`），并**同时**改 `wx-cli-ticket/tests/contract.mjs` 和 `xianyu-auto-reply/tests/test_api_contract.py`，两边全绿才算完成 |

版本只升不改：同一天多次不兼容变更依次 v2、v3……；不允许「只改服务端、测试后补」。

---

## 4. 契约变更时怎么更新（两边都要做）

1. 先改本文档：升版本号，写明变更字段与兼容/不兼容结论，必要时保留旧版本段落说明迁移期。
2. 改 `wx-cli-ticket` 实现（`server/src/ask.js` / `server/src/quote.js` / `server/src/routes.js`），跑 `node tests/contract.mjs`（可选：在 `package.json` 里手动加 `"contract": "node tests/contract.mjs"`，**不要动原 `test` 脚本**；本契约工作不修改 `package.json`）。同时跑 `npm test` 确认 `regression.mjs` 未受影响。
3. 改 `xianyu-auto-reply` 实现（`websocket/app/services/xianyu/ticket_price_bridge.py`、`websocket/app/api/routes/internal.py`、`backend-web/app/api/routes/ai_global.py` 等转发处），跑 `python tests/test_api_contract.py`。**特别注意** `internal.py` 里组装 `result["ticket"]` 的地方必须把 `quote_id` / `event` 一起透传，只改票务侧不改这里，闲鱼侧守约测试仍会红。
4. 两边测试都绿 + 本文档版本号已更新，才算契约变更完成。只改一边视为破坏契约。

不重启服务直接跑测试时，若服务仍是旧代码，预期失败点见本文末「旧代码预期失败」。

---

## 5. 旧代码（未实现 quote_id/event）预期失败

用旧代码跑两份守约测试会出现：

- `wx-cli-ticket/tests/contract.mjs`：
  - `BASE-CONTRACT` 用例：顶层 `quote_id` 缺失、`event` 缺失（2 项失败）；`quote` 的 7 个字段、`level`/`quote.unit` 基准值仍通过。
  - `NO-PRICE-CONTRACT` 用例：非确认档位 `quote_id` / `event` 缺失（2 项失败）。
  - `TEMPLATES-CONTRACT` 通过。
- `xianyu-auto-reply/tests/test_api_contract.py`：
  - `test_ask_top_level_and_quote_id`：顶层 `quote_id` 缺失。
  - `test_event_fields`：`event` 缺失及其全部子字段。
  - `test_non_confirm_keeps_contract_fields`：非确认档位 `quote_id` / `event` 缺失。
  - `test_xianyu_preview_preserves_quote_id_event`（可用账号时）：`data.ticket.quote_id` / `data.ticket.event` 缺失（旧 preview 只回 `level/reply/template/daipai/has_quote`）。
  - `test_templates_contract`、`test_yes_quote_baseline` 通过。

主会话改完并重启 4000 / 8089 / 8090 后再跑，上述失败应全部转绿。
