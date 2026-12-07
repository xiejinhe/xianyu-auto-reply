# 项目长期记忆（闲鱼自动回复 + 票务查价）

> **换账号/换机器/新 AI 接手，先读仓库根目录 `HANDOFF.md`**，里面有完整交接、当前未完成状态、验证步骤和常用命令。

## 架构
- 两套系统：闲鱼 `D:/develop/Code/xianyu-auto-reply`（Python FastAPI + React），票务 `D:/develop/Code/wx-cli-ticket`（Node + React + MongoDB）。
- 链路：闲鱼 websocket(8090) 收买家消息 → ticket_price_bridge → 票务 `/api/ask`(4000) 查价 → 闲鱼用「保证有票」真发。
- 加价只在票务发生一次；闲鱼侧无加价代码。

## 端口
3306 MySQL / 6379 Redis / 27017 Mongo / 4000 票务后端+前端 / 5173 票务 dev / 8089 闲鱼 API / 8090 闲鱼 websocket / 8091 scheduler / 9000 闲鱼前端（问价台 `/ticket-bridge`）。
后台登录 `admin / 123456`。

## 起服务铁律
- Mongo 必须 `--dbpath D:/develop/Code/wx-cli-ticket/data/db`，用默认目录会显示 0 个模板。
- 4000 起不来先查 `EADDRINUSE`（旧进程占端口），kill 再起。
- 改票务前端必须 `npm run build` 重建 client/dist，浏览器强刷。
- Python 用 `C:/Users/sg183/AppData/Local/Programs/Python/Python313/python.exe`。

## 关键 ID
樱花飞舞 `1620778109`（买家测试号）、保证有票 `2207900297890`（卖家自动回复）。
容祖儿商品 `1104839433994`、容祖儿模板 `a7c3764dac0eb27e7a8d90bd`、蔡徐坤 `fc3958be74439bdc4795a242`、烧饼 `86cb7361fdcf5b6a5ce209c0`、边伯贤 `f41d491b2cf8f7ebe736454e`。

## 业务规则（老板明确要求）
- 群里价格 = 拿货价，**不能直接发客户**，必须加价。
- 加价唯一入口：票务「客服问答 → 报价规则」（全局 percent/minMargin/extra=200），或模板级 `template.markup`（替代全局，不叠加）。
- 自有票优先：`ownedTickets` 命中直接报 salePrice（markup=0），sold/不符才回落到群票。
- 客户报了日期就必须按该日期报价；对不上宁可说没有，绝不拿别天/别档的价糊弄。
- 只要接待客户，不需要发货/售后类功能。

## 验收基准
容祖儿「20号980多少钱」→ ¥1,400；「21号980」→ 如实说没有；蔡徐坤「29号1988内场」→ 6区 ¥3,800。

## 风险
- 闲鱼会推「安全问卷」风控卡（引流_钓鱼欺诈）。别对真实客户高频压测，回复加 3–15s 随机延迟、话术轮换。
- 闲鱼 AI 已接，只做润色/话术；票务报价必须注入 prompt，否则会自己编价。价格闸门 `guard_ticket_reply()` 会拦改价并回退票务原文。

## AI 配置架构（2026-12-03 起，三层）
- **总控（全局一份）**：Key/模型/主规则书/补充说明，存 `xy_system_settings` 的 `ai.global_*`。主规则书是新键 `ai.global_playbook`（身份/语气/字数/行为准则/额外要求/禁词 JSON）；`ai.global_rules` 只放票面常识、底线等自由文本（Word 上传写这里）。
- **规则书（按账号，可留空）**：只存和总控不一样的部分 `ai_playbook_override`；老字段 `ai_playbook` 仅兼容老账号（没存过 override 时整本当微调）。保存走 `diff_playbook()` 只存差异，"跟随总控"= diff 为空。
- **账号设置**：`ai_enabled`、`ai_chat_mode`、`ai_account_notes`、`ai_time_range_*`；高级里可单独指定 Key/模型（默认收起）。
- 合并入口：`common/services/global_ai.py::merge_global_into_settings()` → `merge_playbook()`，全局优先、账号老 Key 兜底；输出 `global_rules` + `ai_playbook`（已合成）。
- 页面：`/ai-global`「AI 总控」（主规则书编辑 + Word 上传 + 聊天改补充说明）；`/ai-playbook` 只做账号微调（顶部显示"完全继承总控/有微调"）。
- **本轮 8 个文件已验证并提交**（dev `dccf04e`，2026-12-03 14:56）；`HANDOFF.md` 已随提交入库。
- 账号显示名：后端 `/cookies/options` 与 details 的 `remark` 已兜底 `display_name`；前端下拉统一拼 `名称（ID）`，不许只显示 ID 数字。

## 商品档案（代拍 / 纸质票分流）
- 表 `xy_item_profiles`：一份档案可关联多个 `(account_id, item_id)`，真相源是 `targets` JSON；`account_id/item_id` 只是首目标镜像。页面 `/item-profiles`，接口 `/api/v1/item-profiles`。
- 类型 `business_type`：`paper` 走票务 /api/ask 查群；`daipai` 读自带价目表、**不查群不查票务**。
- 代拍定价**以区域为主**（内场/看台），`price_table` 行 `{area, face, round, seat_type, min, max}`；少数按票面分档的演出把 `area` 留空、填 `face`，两条路并存。
- `face_values` 是**票面资料库** `[{value, area}]`，只用来把客户说的「980」翻译成内场/看台，**不参与定价**。
- 报价规则：先报上限、可在 [min,max] 内让价、不甩区间；闸门拦破下限/甩区间/身份证/「佣金」（**不能禁「本金」**，标准话术里有）。
- 权限键 `item_profile.editable_users`：空=所有登录用户可改；管理员始终可改。
- 未配档案的商品一律走老逻辑（当纸质票查群），升级不影响线上。

## AI 拟人化改造（2026-12-04，dev `9246b20`，tag `ai-humanfix-20261204`）
- **票务报价保留对话记忆**：以前 `ticket_quote` 存在就清空历史，导致答非所问；现保留最近 6 条并声明「历史里的价格/日期作废」。
- **议价硬回绝只在非票务模式生效**：以前 cumulative 3 条就回「已经是最优惠的了」，日志实测盖掉了正确报价。
- **模糊回合不再跳 AI**：客户没给日期/票面也交给 AI 接话追问；只有「无确定报价的清单/没有回合」才省 token 发模板。
- **票档常识必须带给 AI**：票务桥润色时 quote 里补 `knowledge`/`where`，否则 AI 不知道有哪些档位。
- **闸门分两路**：带 ¥/元/一张 的价格严格校验；裸数字在问票面/无报价回合允许是常识票面（980/1280/…），不准当售价。
- 已知未修：账号 `ai_persona` 在全局规则书非空时不生效；话术模板自带「就这一张了」这类禁词，回退时仍会发出；票务（wx-cli-ticket）会把抱怨句里的数字当预算。
- 回滚点：`rollback-20261204-before-ai-humanfix`（改前）。

## AI 红线词上线（2026-12-04 第二轮）
- 红线词不再写死在代码里：`ai.global_banned_words`（默认 33 词），入口「AI 总控 · 红线词」，保存即生效，无需重启。
- 引擎 `guard_ticket_reply(..., extra_forbidden=...)` 老板词表优先，命中整句回退票务原文；规则书里旧的「不许出现的词」输入框已下线（两套合一）。
- 票务报价回合的 system prompt 增加 one-shot 思考示范（先判断意图→取事实→自己组句），示范里不含价格数字。
- 票务仓：预算 < 可出最低价时改用「最低就是 ¥X，再低做不了」，不降价。
- 提交：`f798cb7`（闲鱼，tag `ai-redline-20261204`，改前 `rollback-20261204-before-redline`）、`6ba89cd`（票务，tag `budget-floor-20261204`）。

## 沙盒试聊（2026-12-07）
- 入口：「AI 总控」页最下面「沙盒试聊（不发消息，随便试）」，填账号ID（默认 `2207900297890`）+ 可选模板ID/商品ID，打字当客户，看它最终会发什么。
- 链路：`POST /api/v1/ai-global/preview` → `POST /internal/ai/preview`(8090) → `ask_ticket(use_cache=False, ignore_enabled=True)` → `ai_reply_engine.preview_reply()`（同线上提示词 + 同闸门，**不写库不发消息**）。
- 返回带 `ticket{level, reply, template, daipai, has_quote}`，前端标「闸门：放行 / 拦下→回退模板」，还能展开看模型原话和意图。
- `ask_ticket()` 新参数：`template_id` / `use_cache` / `ignore_enabled`；指定模板会去列表认名字（自有票按模板名读库存）。
- Mongo 必须指向 `D:\develop\Code\wx-cli-ticket\data\db`，用默认 cfg 会空库 → 模板 0 个 → AI 拿不到报价（今天踩过）。
- 回滚点：`rollback-20261207-before-preview`（= `f798cb7`）。

## 多任务测试与修复（2026-12-07 17:30）
- 第三轮 `3a1b21a`（意图槽位/固定问答/回归收集/大额确认）已全量回归：两份脚本各 15/15 PASS，基准报价、FAQ、大额确认队列、鉴权均通过。
- 修 4 处：FAQ 话术也过价格闸门（`match_faq_guarded()`，`reason=faq_guard:*`）；待确认队列管理员鉴权 + approve/reject CAS；前端 `listPendingConfirm` 取 `.data`；主动已读回执传 `self.cookie_id` 且 `read_at` 用原消息时间。改前 tag `rollback-20261207-before-testfix`。
- **服务启动铁律补充**：子 Agent 里 `run_in_background` 起的服务会随 Agent 结束被杀，必须让主会话起；5173 加 `--host 127.0.0.1`。
- 模型偶发红线词「就这一张」会被闸门拦下回退，属生成抖动不是代码 bug。

## 话术诊断与票务优化规划（2026-12-07 17:40）
- 「说话像模板」根因：看到的多是票务 `/api/ask` 兜底原话（闸门回退/未走 AI），沙盒实测模型正常时会换句式；FAQ 只有取票 1 条，不是 FAQ 配多。**不要训练模型**，调主规则书/话术模板变体即可，价格/日期靠闸门锁死。
- 票务系统只读测试 85 次：基准价过、0 个 500，但非确认回合 reply 带价、faceValue 矛盾、「两张」漏解析、「1988内场」截断、多日期静默取一、艺人校验缺失、看板把 +500 加价当售价、全接口无鉴权 + CORS `*`。
- 规划文档：`docs/票务系统与AI话术优化规划-2026-12-07.md`（P0 止血/P1 数据严谨/P2 智能化）、行业调研、只读测试报告，已提交 `a4ce330`。

## 票务 P0 落地与合并评估（2026-12-07 18:25）
- 票务仓 P0 已做完：ask.js/facts.js 修报价猜测类 bug；index/routes/config 加 `X-Ticket-Admin-Token` + CORS 收紧 + 输入限制；client/src/api.js 统一带 token；新增 tests/regression.mjs（27 条）。改前 tag `rollback-20261207-before-p0`。回归：票务 27/27、闲鱼两份各 15/15。
- 坑：票务话术里出现「图片里的价」会撞闲鱼 `image_price_ack` 闸门，已改成「这个价我看不准…」。
- **P1/P2 均未做**（价格公式共享、facts 落库、quote_id 事件表、统计口径、缓存 TTL、闸门日志；槽位状态机、话术变体、成交漏斗等）。写进规划文档第 6 节。
- 两系统合并：A 契约统一 2-4 人天先做；B 单仓双服务 6-10 人天；C 真合并 45-80 人天暂缓。运行时只靠 `/api/ask` 与 `/api/templates` 两个接口耦合。
- 部署：`TICKET_ADMIN_TOKEN` 未配时用 `ticket-local-dev-20261207`，前后端必须一起改。

## P2 位置承诺规则与体验层（2026-12-07 19:40）
- **位置三档（老板硬约束）**：自有票且库存写明位置 → 可承诺区域/排/座位号；同行群票 → 只报区域，排位「随机，以实际出票为准」；代拍 → 只报票面档，位置随机，区域也不承诺。原因：报了拿不到的位置＝丢单+差评。
- 票务 `/api/ask` 新增 `seat{area,row_min,row_max,seat_no,fixed,source:owned|group|daipai|none,note}` 与 `seat_policy{can_promise_area,can_promise_row,can_promise_seat_no,note}`（只新增，不改旧字段）。`facts.js::seatFactsOf` 复用既有区域/排号正则。
- 闲鱼闸门：`common/services/seat_policy.py::check_seat_promise()` 纯函数，在 `guard_ticket_reply` **价格校验之后**调用；拦「X排/X号座/固定座位/保证位置」，`can_promise_row=false` 时改写为「区域+随机」；老数据（无 seat_policy）只拦号座/固定座位。reason `seat_promise:*`。
- P2-1 槽位继承：进程内缓存键 `(cookie_id, chat_id)`、TTL 1800s；换话题不继承；缺槽位只问缺的。
- P2-2 话术变体：报价/无票/澄清各 3 套开头骨架，同会话轮换。
- P2-3 漏斗 `GET /api/v1/funnel/stats`（基于 xy_quote_events，毛利仅按有成本价估算）；前端 `/funnel`。
- 政策知识库（轻量 RAG，**不上向量库**）：`xy_system_settings.ai.policy_kb` + `match_policy()`（关键词×priority + 字符重叠）；默认 7 条；接口 `/api/v1/policy-kb`；前端 `/policy-kb`。价格永远走精确查库，绝不走检索。
- 教学文档：`docs/新手入门-AI客服是怎么工作的.md`（7 步链路、豆包 5 步对照、RAG 三种类型、位置规则、自查方法）。
- 回归：票务 27/27 + 契约 6/6；闲鱼 15/15×2 + 契约 6/6。改前 tag `rollback-20261207-before-p2`。
- **未做**：LangExtract 低置信兜底、未成交原因打标、真实成交回写（order_no）、代拍真实群数据端到端。

## 位置口径与规则配置化（2026-12-07 20:40）
- **同行票默认不报区域**：只说「SVIP票面，位置随机」；客户问区域才报；追问位置只反问「大概想要什么区域/排，我看看能不能找到」，不承诺不报价；代拍连区域都不提。VIP/SVIP 是**票面档位不是区域**，已从 area_words 与回复侧区域识别移除。
- **配置单一来源**：`xy_system_settings.ai.seat_rules`（JSON）。闲鱼侧随 `/api/ask` 请求体 `seatRules` 把三档 `report_area` 传给票务，票务兜底文案用同一份；没传用票务默认（一致）。
- 配置内容：`sources.{owned,group,daipai}.{report_area,promise_row,promise_seat_no,search_position,note}`、`area_words`、`position_words`、`templates`（6 条）、`guards`（price/seat_promise/area_disclosure/image_price/invented_day/banned_words）。
- 接口 `/api/v1/seat-rules`（GET 登录 / save+reset 管理员），页面 `localhost:9000/seat-rules`「位置与话术规则」；改完最多 15 秒生效（seat_policy 缓存 TTL 15s）。
- 区域披露只对 `level=yes/list` 生效；catalog 介绍「位置分内场、看台」不算承诺，也别硬剥（会留「…680，和。」残句）。
- 仍写死在代码里（已在教学文档列明）：排位/号座识别正则、价格合法性校验、日期闸、意图五分类。
- **坑**：本仓鉴权失败返回 **HTTP 200 + body.code=401**，测试要判 body.code，不能只看 HTTP 状态。
- 回归：`tests/seat_rules_regression.py` 17 条；票务 27/27 + 契约 6/6；闲鱼 15/15×2 + 契约 6/6。改前 tag `rollback-20261207-before-seatask`。
