# 票务系统只读测试报告

- 测试时间：2026-12-07；仓库 `D:/develop/Code/wx-cli-ticket`；服务 `http://127.0.0.1:4000`；前端 `http://localhost:5173`
- 全程只读：仅调用 GET/POST 只读语义接口，未改代码、未写库、未调用任何同步/新增/修改/删除接口。共 85 次请求，HTTP 500：**0 次**。
- 完整响应落盘：`D:/develop/Code/xianyu-auto-reply/.ticket-probe-tmp/full/*.json`（每个用例一个文件），汇总 `.../results.json`。

## 0. 接口契约（先读代码确认）

- `server/src/routes.js:398-448` `GET /api/templates` → `{ok, templates, presets, state, autoSeconds, autoLabel, autoPeriod, autoMinutes}`。
- `server/src/routes.js:953-961` `POST /api/ask`：body `{templateId(必填), question(必填), limit=15, ownedTickets?}`；缺参返回 400 `{ok:false,error}`。
- `server/src/ask.js:993-1021` 成功返回核心字段：`level, quote{cost,unit,qty,total,costTotal,profit,marginPct}, reply, answer, model, intent, where, faceValue, sources, stats, knowledge, qty, rule, showHit, isTable, suspicious, hasOwn, ownId`。目录/清单/抱怨分支会少部分字段。
- 统计类接口实际只有：`GET /api/analysis/:templateId`、`GET /api/trend/:templateId`、`GET /api/stream/state`、`POST /api/ai/summary`、`GET /api/settings`（内含 state）。`GET /api/stats|/api/dashboard|/api/analytics` 均 400 `Not Found`。

## 1. 模板列表

请求 `GET /api/templates`｜预期 4 个指定模板均在且字段完整｜实际 200，`templates.length=4`，4 个 ID 全部命中。

| ID | 名称 | 关键字段 |
|---|---|---|
| a7c3764dac0eb27e7a8d90bd | 容祖儿 | 4 群、faceValues [980,1280,1680]、showDates 6 个、recentHours=1 |
| fc3958be74439bdc4795a242 | 蔡徐坤 | 8 群、faceValues 6 档、showDates [28,29]、recentHours=1 |
| 86cb7361fdcf5b6a5ce209c0 | 烧饼Copterbank | 1 群、faceValues/showDates 空（自动识别）、recentHours=1 |
| f41d491b2cf8f7ebe736454e | 边伯贤 | 5 群、faceValues 3 档、showDates [28,29]、recentHours=100 |

每个模板均含 `name/_id/groupUsernames/groupDisplays/faceValues/showDates/recentHours/sourceMode/sinceDays/autoSync/wxid/lastSyncAt/groupFreq/missingCount/syncSeconds`；`groupFreq` 含 `username/display/markup/effectiveSeconds/effectiveLabel/missing`。**PASS**。配置瑕疵：边伯贤 `groupDisplays` 含 `"澳门梓渝梭哈🛫"` 和 2 个裸群号，与 `groupUsernames` 5 对 3 不齐（非接口 bug，但会污染主体识别）。

## 2. 正向用例（完整 JSON 见 `.ticket-probe-tmp/full/P0*.json`）

| 用例 | 请求 | 预期 | 实际 | 结论 |
|---|---|---|---|---|
| P01 | `{templateId:容祖儿,question:"20号980多少钱"}` | level=yes，quote.unit=¥1,400 | `{"level":"yes","quote":{"cost":1200,"unit":1400,"qty":1,"total":1400,"profit":200,"marginPct":14.3},"reply":"有的，980票面，¥1,400 一张，要的话我帮您留。"}` | 价格 **PASS**，字段 **FAIL**（`faceValue:680`） |
| P02 | 容祖儿 `"21号980"` | 无对应票、不报价 | `{"level":"no","quote":null,"reply":"这边暂时没看到对应的票…"}`，但 `stats.found=true/matched=15` | 价格 **PASS**，统计 **FAIL** |
| P03 | 蔡徐坤 `"29号1988内场"` | 6区 ¥3,800 | `{"level":"yes","quote":{"cost":3600,"unit":3800,...},"where":"6区","reply":"有的，6区，1988票面，¥3,800 一张…"}` | 价格/位置 **PASS**，字段 **FAIL**（`faceValue:2388`、`intent.sections:["988内场","内场"]`） |

## 3. 边界/异常用例

| 用例 | 请求 question | 预期 | 实际 | 结论 |
|---|---|---|---|---|
| E01/E02 | `""` / 无 question | 400 | 400 `请输入客户问题` | PASS |
| E03 | 无 templateId | 400 | 400 `请选择模板（如盆栽）` | PASS（文案仍写“盆栽”，与当前 4 模板不符） |
| E04 | `11` | 不报价 | level=maybe，quote=null，反问日期票面 | PASS |
| E05 | `980` | 只有票面无日期，应反问 | level=yes，¥1,400 | **FAIL** |
| E06 | `20` | 不报价 | maybe，quote=null | PASS |
| E07 | `29号` | 不报价/说明无货 | level=no，quote=null，但 `found=true/matched=15` | 价格 PASS，统计 FAIL |
| E08 | `内场` | 信息不足应反问 | level=yes，¥1,750 | **FAIL** |
| E09 | `有票吗` | 反问 | maybe，quote=null | PASS |
| E10 | `最便宜多少` | 反问哪天哪档 | level=yes，¥1,200 | **FAIL** |
| E11 | `预算800` | 不谎称预算内 | level=yes，¥1,200，回复“预算有点紧，最低 ¥1,200” | PASS |
| E12 | `980能便宜吗` | 议价/质疑不直接报价 | level=yes，¥1,400 | **FAIL** |
| E13 | `图片里的价能拍吗` | 不该给价 | level=yes，¥1,200 | **FAIL** |
| E14/E15 | 不存在/非法 templateId | 400 | 400 `模板不存在` | PASS |
| E16 | 3600 字超长文本 | 不 500 | 200，¥1,200，约 202ms，无长度上限/截断 | PASS（健壮但无输入长度防护） |
| E17 | `<script>…$where…` | 不 500/不注入 | 200，¥1,200；无特殊字符处理 | PASS（无 500），输入校验缺失 |
| E18 | `20号980和21号980多少钱` | 两日期应澄清/分别报 | 只报 20 号 ¥1,400，21 号被静默丢弃 | **FAIL** |
| E19 | `20号980和1288多少钱` | 多票面应澄清 | 只报 980 ¥1,400 | **FAIL** |
| E20 | `20号980内场` | 内场无此票应说无 | level=no，不报价 | PASS |
| E21 | 蔡徐坤 `29号1988 20号980 内场 看台 多少钱` | 多条件冲突应澄清 | 只报 29号1988 ¥3,800 | **FAIL** |
| E22 | `20号 980 多少钱？有没有票` | 正常解析 | ¥1,400 | PASS |
| E23/E24 | 边伯贤/烧饼 `20号980多少钱` | 不乱报价 | maybe，quote=null | PASS |
| X01/X02 | 容祖儿 `18号1380` / `12.18号1380` | 不报刘德华天价 | level=no | PASS |
| X03 | `20号980两张多少钱` | qty=2，total=¥2,800 | `intent.qty=null`、`quote.qty=1,total=1400`、回复“¥1,400 一张” | **FAIL（严重）** |
| X04/X05 | 蔡徐坤 `28号2388` / `29号1788` | 分别报 4,300 / 3,750 | 数字正确；但两者 `faceValue` 均为 2388（X05 回复 1788） | 价格 PASS，字段 FAIL |
| X06 | `29号1988内场前三排` | 内场前三排应命中或说无 | 报 6区 ¥3,800，`level=yes`；“前三排”被忽略 | **FAIL** |
| X07/X09/X10 | 边伯贤1988 / 烧饼980 / 容祖儿30号 | 不乱报 | 均不报价 | PASS |
| X08 | 边伯贤 `29号VIP多少钱` | maybe 不应带确价 | `level=maybe, quote=null`，但 reply=`看台，VIP票面这边有，¥2,400 一张，我确认下落单再回您，可以吗？` | **FAIL（严重）** |
| X11/X12 | 容祖儿多日期/多档 | 澄清 | 同 E18，只报 20 号 | FAIL |
| X13/X14 | `980有票吗` / `太贵了980能便宜吗` | 反问/不重复报价 | 均报 ¥1,400；sources 混入刘德华广告且 `showHit=容祖儿ID` | **FAIL** |
| X15/X16 | 容祖儿模板下问 `周杰伦20号980多少钱` / `边伯贤20号980多少钱` | 识别问句里的艺人不匹配并拒绝 | 仍报容祖儿 ¥1,400 | **FAIL（严重）** |
| Y01 | `有哪些票面` | 目录档字段完整 | level=catalog；缺 `hasOwn/ownId`，`stats` 仅 5 键（无 cheapest/overallCheapest） | **FAIL（字段）** |
| Y02 | `20号还有票吗` | 列 4 档 | level=list，quotes 4 条，quote=null | PASS |
| Y03 | `你报错了` | 反问 | level=vague，不报价；字段同 Y01 缺失 | 价格 PASS，字段 FAIL |

## 4. 数据统计/看板接口

| 接口 | 预期 | 实际 | 结论 |
|---|---|---|---|
| `GET /api/stream/state` | 200 | clients=0, templates=[]（当时无 SSE 连接） | PASS |
| `GET /api/settings` | 200 | 6 presets、108 groups、quote、state；无需鉴权 | 功能 PASS，安全 FAIL |
| `GET /api/contacts` | 应鉴权 | 200，7 条联系人；无 Authorization/Cookie，`Origin: http://evil.example` 仍返回 `Access-Control-Allow-Origin: *` | **FAIL（未授权访问）** |
| `GET /api/wx/accounts` | 应鉴权 | 200，2 个账号 + activeWxid，无鉴权 | **FAIL** |
| `GET /api/analysis/:id` ×4 ×sell/buy | 200 且非空 | 8 次全 200，数据非空；蔡徐坤/边伯贤 2.0~3.1s | PASS |
| `GET /api/trend/:id?range=7d` ×4 | 200，7 个点 | 全 200；7 天点位完整 | PASS |
| `GET /api/analysis/0000…` / `trend/0000…` | 404/400 | 均 200 `ok:true` + 空壳（`summary.total=0`，`face.values=[0]`，7 个空点） | **FAIL（静默成功）** |
| `POST /api/ai/summary` | 未配置 AI 时明确提示 | 400 `还没配置 AI…` | PASS |

数据合理性问题（真 bug）：

1. `summary.total` 同一模板不同 mode 含义不同：蔡徐坤 sell=1704、buy=15056，而 `sample.messageCount=16753`；`total` 在 sell 是“展开后的含价行”，buy 是“去重后全部消息”。（`analysis.js:276,377,482-486`）
2. `face.byFace.count` 合计与 `summary.total` 对不上：容祖儿 254 vs 130，蔡徐坤 4486 vs 1704；face 聚合在 `dedupeLatest` **之前**完成，且一条消息拆多档多行。（`analysis.js:234-274` vs `:377`）
3. 容祖儿 sell `summary.overall=500`，来源文本是 `+500出22号1680站票连坐` —— “+500 加价”被当成 1680 票面的绝对售价 500。（低于票面 45% 仍进统计）
4. 蔡徐坤 sell 最低 550 来自 `广州田嘉瑞（函）|1080×2…550`；边伯贤 buy 最高 4750 来自 `4750收一张广州周杰伦`；边伯贤 sell 最低 500 来自 `曼谷bts余票…VIP没有彩排便宜500`。多场混杂未过滤。
5. 容祖儿 `face.byCell["18|980"]` 的 items 中含刘德华广告 `9000出12.18号1380连…` 抽取的 2700，归入“18号980”格子。
6. trend 点内 `max` 达 16000、`best` 500、`avg` 2871；百分比 `change` 计算本身正确（如 (700-620)/620=12.9%），但基于上述脏数据。
7. `/api/ai/summary` 之外无任何鉴权层；`index.js:29-33` 硬编码 `Access-Control-Allow-Origin: *`，`index.js:81-87` 读 body 未设大小上限。

## 5. 幂等/并发

同一问句连发 5 次（顺序、无并发竞争）：

| 用例 | 请求 | 预期 | 实际 | 结论 |
|---|---|---|---|---|
| I01 | 容祖儿 `20号980多少钱` ×5 | 完全一致 | 5 份 JSON 逐字节相同（4216 字符），均 ¥1,400 | PASS |
| I02 | 蔡徐坤 `29号1988内场` ×5 | 完全一致 | 5 份逐字节相同（16243 字符），均 ¥3,800 | PASS |

当前 AI 未启用（`GET /api/ai/config: enabled=false`），`model=rule`，所以稳定；无随机缓存。AI 启用后 `ask.js:929-956` 会走模型润色，幂等性无法由规则层保证。

## 6. 真 bug 汇总（JSON 片段）

1. **票面字段与话术矛盾**（`ask.js:361-363` vs `:388-389,:1010`）
   `{"level":"yes","quote":{"unit":1400},"reply":"有的，980票面…","faceValue":680}`
2. **`stats.found` 与结果矛盾**（`ask.js:737-748,:974-991`）
   `{"level":"no","quote":null,"sources":[],"stats":{"found":true,"matched":15,"alternative":false,"cheapest":null}}`
   `matched` 恒为 `min(候选数, limit=15)`，不是真实匹配数。
3. **非确认档位仍带出价格**（`ask.js:398-408` vs `:923-924,:1007`）
   `{"level":"maybe","quote":null,"reply":"看台，VIP票面这边有，¥2,400 一张，我确认下落单再回您，可以吗？"}`
   代码刻意把 `quote` 置 null 防下游误报，但 `reply` 仍含确价，防线和实际行为相反。
4. **张数解析漏“两”**（`facts.js:184` 字符集 `[一二三四五六七八九十]` 无 `两`）
   `{"question":"20号980两张多少钱","intent":{"qty":null},"quote":{"qty":1,"total":1400},"reply":"…¥1,400 一张…"}`
5. **问题侧艺人完全不校验**（`ask.js:502-522` 只用 templateId 取数，question 里的艺人只当普通文本）
   `{"question":"周杰伦20号980多少钱","level":"yes","quote":{"unit":1400},"reply":"有的，980票面，¥1,400 一张…"}`
6. **区域正则截断 4 位票面**（`ask.js:29` `\d{1,3}`）
   `"29号1988内场" → intent.sections:["988内场","内场"]`，`level=yes` 报 6 区（非内场），“前三排”未参与判定。
7. **多日期/多票面静默取一**（`ask.js:485-499,805-816`）：`20号980和21号980` 只回 20 号价，21 号无货事实被掩盖。
8. **统计口径/脏数据**：见第 4 节 1~5 条；其中“+500 当成 500 元售价”“梁汉文/周杰伦报价进蔡徐坤/边伯贤看板”是会直接误导定价的事故级数据。
9. **无鉴权 + CORS 任意源**（`index.js:29-33`、`routes.js:921-923`）：`GET /api/contacts`、`/api/wx/accounts`、`/api/settings` 任意来源可读。

## 7. “写得简单、不严谨”的具体证据

- `ask.js:29` 用 `\d{1,3}` 匹配“数字+区/内场”，4 位票面 1988 被截成 988；`ask.js:43` 把 `VIP` 大写硬编码进 `BIG_SECTIONS`，大小写写法 `vip` 靠各处 `.toLowerCase()` 兜。
- `ask.js:900-905` 的“模糊问句”判断是固定关键词表 + `bareInput.length<=4`；漏掉“最便宜多少”“图片里的价能拍吗”“能便宜吗”“两张”，导致这些问法直接落到报价分支。
- `ask.js:877-882` 的 level 判定用 `some`/单点取 `best`，只要一条报价里任一区域/票面命中就升 `yes`；`X06` 问“内场前三排”仍报 6 区就是证据。
- `ask.js:1010` 顶层 `faceValue` 直接 `faceOf(best)` 取消息里第一个票面，而 `buildReply` 用 `q.faces[0]`；同一响应两个字段讲两件事。
- `ask.js:974-991` `stats` 在过滤/降级后不重算：`found/matched/cheapest` 三种含义混用；`alternative=!found` 在“无货”时仍是 false。
- `ask.js:398-408` 与 `:923-924`：一处把 maybe 当“可带价但留确认”，另一处把 maybe 当“不可带价”，同一 level 两套契约。
- `analysis.js:234-274` 多票档一条消息拆多行累加，`:377` 才去重；`faceInfo` 和 `summary` 用不同样本却放同一响应，业务方无法解释“总数 130、分档合计 254”。
- `shows.js:99-113` 场次归属靠“同群上一条提到谁”+10 分钟继承；`focusText` 虽有 `OTHER_SHOW_RE` 白名单补漏（`:133`），但只用于算价，`sources`/看板统计仍保留整条含别场艺人的原文。
- `routes.js:979-997` 路由分发用手写字符串表 + `RegExp` 逐条遍历；`index.js:106` 用 `result.ok ? 200 : 400` 表达所有错误，404 也返回 400。
- `index.js:81-87` 无 body 大小限制、无超时、无鉴权、无频率限制；`routes.js:953` 只检查两个字段非空，`limit` 未校验上限（可传极大值拉长查询）。

> 本报告基于线上当前数据快照；测试期间后台自动同步在跑（模板 lastSyncAt 会变），但所有问答/幂等结果在观测窗口内稳定。未做任何修复、未写入数据库。
