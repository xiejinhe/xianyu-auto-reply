# 客服 Agent 与 Workflow 路线分析（2026-12-08）

> 给老板的一句话结论：**现在的闲鱼客服不是 Agent，是「固定 workflow + 单点 LLM 润色」；起点也不是 Agent，而是「本地关键词判意图 → 调一次大模型生成整句 → 发出」，比「润色后发出」还更简单。豆姐说不一定非做 Agent，我同意：当前瓶颈是「事实/槽位/数据缺口」，不是「缺自主规划」。建议保持 workflow 骨架，只在不确定回合加最多一轮受限工具调用，价格/日期/位置闸门永远在模型外面。**

---

## 0. 阅读须知（证据边界）

- 本报告只读业务代码、`git` 历史、仓库文档和上游 GitHub 页面；**未改业务代码、未改数据库、未起服务、未发任何消息、未 git commit**。
- 闲鱼仓库是 **shallow clone**：`.git/shallow` 里只有 `5bd9bfd6e69031d0b0d2f350d1e16b870052a325`，本地 `git cat-file -t 63cb00a…`（远端显示的父提交）返回 `could not get object info`。所以**本地历史只到 5bd9bfd（2026-10-29，整仓导入）**，更早的 `xiejinhe/xianyu-auto-reply` 提交本地无法确认；远端确有更早父提交，本报告不做未经验证的推断。
- token 数**未实测**（没有起服务、没有真实调用）。报告只给代码可证的结构性事实与测量方法，所有"倍率/人天"均标注为**估算**。

---

## 1. 起点溯源：原始开源版本 vs 现在

### 1.1 git 证据

| 证据 | 结果 |
|---|---|
| `git remote -v`（闲鱼仓） | `https://github.com/xiejinhe/xianyu-auto-reply.git` |
| `git log --reverse --oneline`（闲鱼仓） | 共 34 条，第一条 `5bd9bfd docs: 补 2026-10-29 已读失效/互聊左右实时错位/重启误禁账号 三处修复记录`；该提交一次性带入完整项目（README/LICENSE/CHANGELOG/backend-web/websocket/frontend 等） |
| `.git/shallow` | 仅 `5bd9bfd…`；本地无法看更早历史 |
| 远端 GitHub API `xiejinhe/xianyu-auto-reply/commits` | `5bd9bfd` 的 parent 是 `63cb00a…`（2026-10-29 02:14:33Z），本地无此对象 → **本地历史不足** |
| `git log --reverse`（票务仓 `wx-cli-ticket`） | 第一条 `6a758ef Initial commit`，共 45 条；与闲鱼仓不同源 |
| 首个含 AI 润色的提交 | `b41099b feat(ai): DeepSeek润色接入 + 票务桥真发前AI润色 + 自有票/话术模板/AI规则书/防风控档位` |
| 票务桥提交 | `9df382d feat(ticket-bridge): 闲鱼问价台页面 + 测试号真发挡板`（在 `b41099b` 之前） |

### 1.2 起点形态：5bd9bfd 时的 AI 是什么样

`git show 5bd9bfd:websocket/app/services/xianyu/ai_reply_engine.py` 显示：

- 模块头写的是"AI 回复生成、意图识别、议价处理、对话上下文管理、议价次数控制"。
- `detect_intent()`（首个提交版本第 279 行）本地关键词判意图；`generate_reply()`（首个提交版本第 708 行）保存消息、取最近历史、拼 prompt、调一次 LLM、落库返回。
- `git show 5bd9bfd:websocket/app/services/xianyu/auto_reply_service.py` 的 `get_ai_reply()` 在第 2119 行，第 2232 行调用 `ai_engine.generate_reply(...)`，随后走发送链。
- 首个提交里**没有** `ticket_price_bridge.py`、`ai_playbook.py`、`global_ai.py`、`seat_policy.py` 或 `guard_ticket_reply()`（按 `git ls-tree -r --name-only 5bd9bfd | grep …` 核对）。

**结论：起点确实是"接大模型出话术"，但要精确说法——模型直接生成整句客服回复，不是"对已算好的报价做润色"；"票务算价 → AI 润色 → 闸门回退"是后来 `9df382d` / `b41099b` / `9246b20` / `f798cb7` / `9b7621a` / `703eb63` 等提交逐层叠出来的。**

### 1.3 另一个上游：XianyuAutoAgent 也"名为 Agent，实为 prompt router"

README 把项目叫"智能闲鱼客服机器人系统…多专家协同决策"，但代码（`XianyuAgent.py`，可访问到的最早提交 `7dfb09c`，2025-03-14，以及 main 分支）结构是：

- `XianyuReplyBot.generate_reply()` 固定 4 步：`router.detect()` → `agent = self.agents[intent]` → 提取议价次数 → `agent.generate()`。
- `IntentRouter.detect()` 关键词/正则优先，兜底再让 `classify_agent.generate()` 分类。
- `BaseAgent._call_llm()` 只有一次 `client.chat.completions.create(...)`；**没有 tools/function_call 定义、没有 observe-act 循环、没有目标达成判定**。`_safe_filter()` 是字符串黑名单，不是校验回路。
- 本仓库 `docs/行业调研-票务客服与数据统计-2026-12-07.md:44` 也明确只借鉴其"意图分类 → 专家分发；价格层与润色层分开"，且 GPL 风险不集成（同文件 `:54`）。

**所以"豆姐说的 Agent"和上游 XianyuAutoAgent 的"Agent"是不同语义：前者是严格 Agent 定义，后者是营销命名下的提示词路由。真正引入工具调用闭环（哪怕一层）反而会是本项目的新能力，不是"恢复开源原貌"。**

### 1.4 现在的项目形态（一句话）

现在的链路（见 `docs/新手入门-AI客服是怎么工作的.md:27-50`）：
`websocket 收消息 → 本地意图/槽位 → 票务 /api/ask + 自有票 → 事实卡片 → DeepSeek 组织句子 → 六道闸门 → 真发 + quote_id 落库`。
相对起点的关键变化：**价格事实从模型手里拿走了**（`ticket_price_bridge.py:216-315`）、**模型输出外面加了确定性闸门**（`ai_reply_engine.py:448-640`）、**配置分层为全局总控/账号微调/账号设置**（`common/services/global_ai.py:1-5,25-38`）。

---

## 2. 现在到底是 Agent 还是 workflow（逐条判定）

严格判定口径：能否自主规划/分解任务；能否调用工具并观察结果再决定下一步；是否有"循环直到目标达成"；是否有工作记忆与反思。

| 判定项 | 结论 | 代码证据 |
|---|---|---|
| 自主规划 / 任务分解 | ❌ 否。所有分支是硬编码 if/else，模型不拆任务 | `auto_reply_service.py:1160-1312`（灰度挡板、档位、票务桥优先、主流程兜底固定顺序）；`auto_reply_service.py:828-1153`（查价、风控、冷却、限频、延迟、润色、发送固定流水） |
| 调用工具并观察结果再决定下一步 | ⚠️ 工具**有**，但由程序调用，观察后决策也是程序做 | `ticket_price_bridge.py:216-315` 固定 POST `/api/ask`；`auto_reply_service.py:956-959` 拿 ticket 后全是 if；`:991-999` 让位给 AI 是代码条件，不是模型决策 |
| 循环直到目标达成 | ❌ 否。一条客户消息 → 一次 `generate_reply()` → 一次 LLM 调用 | `ai_reply_engine.py:1936-2286`，模型调用点 `:2241-2248`，`messages` 在 `:2217-2220` 一次性构造；无 agent loop / step budget |
| 工作记忆 | ⚠️ 部分有，但不是 Agent 的 working memory | 槽位 TTL 1800s 进程内缓存 `:1099-1102,1190-1230`；DB 最近 20 条取 6 条给票务模式 `:2074-2088,2185` |
| 反思 / 自我纠错 | ❌ 否。纠错来自确定性闸门，不是模型反省 | `guard_ticket_reply()` `:448-640`；触发后回退票务原文 `:2257-2265`；日志实测 `websocket/logs/websocket.log:30656`（`invented_day:20` 回退）、`:36000`（`forbidden_word:就这一张` 回退） |
| 是否"用了大模型" | ✅ 是，但只做文本组织/润色 | `auto_reply_service.py:676-826` 明确写"把票务算好的确定性报价交给 AI 润色成顺口的话术"；`:707-716` 非报价回合直接跳过 AI 省 token |

**明确结论：这是 workflow（带 LLM 节点的确定性流水线），不是 Agent。用 LLM 写一句话 ≠ Agent；哪怕流程里"查了工具"，只要工具调用由代码固定编排、模型看不到工具结果也不能决定下一步，就仍是 workflow。**

补充：现有 `docs/新手入门-AI客服是怎么工作的.md:60-70` 已把豆姐的 5 步对照过——"①判断意图有、②工具调用部分有、③RAG 轻量有、④提示词有、⑤整合有"，并强调"AI 只负责第 ⑤ 步"（`:49`）。这份内部文档与本报告判定一致。

---

## 3. 做成 Agent vs 优化 workflow 对比

### 3.1 总览

| 维度 | 优化 workflow（推荐） | 做成严格 Agent |
|---|---|---|
| 改动范围 | 主要在 `ai_reply_engine.py` / `ticket_price_bridge.py` / `auto_reply_service.py` / `ai_playbook.py`，复用现有闸门与发送链 | 新增 agent loop、工具注册表 + JSON Schema、结果校验器、步数/超时预算、状态持久化、前端调试面板；必须改 `generate_reply()` 与发送链 |
| 是否碰价格闸门 | **不碰**，闸门仍在模型输出之后（`ai_reply_engine.py:448-640`） | 高风险：若 Agent 自己调工具后直接 `_send_text_with_separator()`，会绕过闸门；必须把闸门改造成"Agent 最终输出唯一出口" |
| 回归影响 | 现有 `tests/ai_regression.py`、`tests/test_api_contract.py`、`tests/seat_rules_regression.py` 可继续跑 | 多轮路径不确定，回归用例要从"一问一答"改成"轨迹断言"，现有用例大部分失效 |
| 人天量级（**估算**，未排期） | 小改 1-3 人天；含槽位 validator + 低置信兜底 + 回归 3-5 人天 | MVP 5-10 人天；生产级（权限、预算、灰度、审计、回滚）10-20 人天 |
| 回滚难度 | 低：按 commit/配置回滚，关掉新开关即回旧路径 | 高：多入口可发消息，需同时回滚代码、配置、提示词和发送权限 |
| 适用问题 | 事实/槽位/数据质量问题（当前主要痛点） | 目标不明确、需要多轮探索才能定的任务（当前不是主要痛点） |

### 3.2 token 成本（只给结构与倍数估算，不给编造的绝对数）

**当前一回合的结构性事实：**

- 调用次数：1 次客户消息 → 1 次 LLM 调用（`ai_reply_engine.py:2217-2248`）；某些分支 0 次——FAQ 命中（`:2041-2050`）、纯问位置（`:2061-2072`）、非报价回合跳过润色（`auto_reply_service.py:707-716`）。
- 输入长度有上界，非无限增长：商品描述截 800 字（`:717`）、票务模式历史只取 6 条（`:2185`）、规则书字段有硬上限（`ai_playbook.py:18-25`：identity≤1200、style≤600、extra_rules≤30×200、banned≤50×12）。
- 输出短：规则书默认 `max_chars=40`（`ai_playbook.py:193`），硬规则要求 1-2 句、40 字以内（`ai_reply_engine.py:218-221,224-238`）；OpenAI 兼容调用默认 `max_tokens=8192`（`:1690`），但有输出截断重试（`:1725-1734`）。**注意：默认上限不等于实际消耗，不能用 8192 当成本。**
- 缓存已在省调用：问价结果 45s TTL + 500 条上限（`ticket_price_bridge.py:36-38,241-245,308-311`），模板列表 30s（`:32-34,112-128`）。
- **可实测入口**：沙盒 `preview_reply()` 把 `system_prompt` / `user_prompt` 原文一并返回（`ai_reply_engine.py:2447-2448`）。用沙盒跑 20 条真实问法，把这两段字符数除以模型 tokenizer 得 token 数，再乘以线上调用次数，就是当前基线。本次只读未做实测，报告不填数字。

**Agent 后的增量（估算）：**

- 每多一步工具调用，就要把 tool schema + 上一步 thought/action/observation 重新塞回上下文；N 步输入近似 `system + 累积历史 × N`，输出多一份 thought/action JSON。常见 2-4 倍输入、2-3 倍输出是**量级估算，不是本项目实测**。
- 更隐蔽的成本：失败重试。现在问价失败直接吞掉回退（`ticket_price_bridge.py:313-315`），Agent 若"自己再试一次"会叠加 prompt + 工具延迟。
- 结论：token 不是决定性因素（单轮绝对量不大），但**每轮多 2-4 倍 × 全量消息**，加上闲鱼侧限频/随机延迟（`auto_reply_service.py:1041-1055`），延迟和风控暴露比 token 账单更值得担心。

### 3.3 "客户千变万化、数据拿不全"时，固定流程哪里会卡

当前已有兜底（都不是 Agent 能力，是确定性分支）：

| 兜底 | 解决的问题 | 位置 |
|---|---|---|
| 槽位继承 + 话题切换词 | "20号980多少钱" → "那21号呢"；取票/发货等话题不带旧槽位 | `ai_reply_engine.py:1099-1109,1134-1164,1190-1230` |
| 反问 / 位置追问 | 客户只问位置时不许承诺排位，先反问 | `ai_reply_engine.py:957-1023,2061-2072` |
| 票务 level=maybe/catalog/vague/no | 没确价就不报数字，回清单或反问 | `ai_playbook.py:481-540`；`ai_reply_engine.py:517-532` |
| 六道闸门回退 | 改价、编日期、承诺排位、红线词 → 退回票务原文 | `ai_reply_engine.py:448-640` |
| FAQ / 政策 KB | 命中固定问答不调模型；政策按关键词加权轻量 RAG | `ai_reply_engine.py:2038-2050`；`docs/新手入门-AI客服是怎么工作的.md:80-100` |
| 自有票优先 + 代拍价目表 | 票务查不到时先报自有票；代拍不查群，自带价目表 | `ticket_price_bridge.py:188-213`；`auto_reply_service.py:934-953` |
| AI 失败兜底 | 模型无输出/超时 → 直接发票务确定性话术 | `ai_reply_engine.py:2250-2254`；`auto_reply_service.py:824-826` |

**固定分支处理不了的场景（诚实列）：**

1. **多值冲突**：客户同时给多日期/多票面/多区域时，`extract_slots()` 会收集多个（`ai_reply_engine.py:1080-1096`），但事实卡片和票务问句可能被压成单一选择；现有行业调研已把"多日期、多票面、艺人冲突时反问，不静默取一"列为待办（`docs/行业调研-票务客服与数据统计-2026-12-07.md:64-65`）。
2. **低置信群消息**：票务 `parse.js` 正则剔掉的可疑报价只留原文待人工核对，LangExtract 二次抽取是 P2-4，**未做**（`docs/票务系统与AI话术优化规划-2026-12-07.md:107-108,219`）。Agent 自己"再查一次"也拿不到被正则剔掉的事实。
3. **跨话题/隐含指代**：`SLOT_TOPIC_SWITCH_WORDS` 是硬切（`ai_reply_engine.py:1104-1109`），"那个改成周六的吧"这类改写句可能落入默认分支。
4. **未成交原因**：P2-5 未做（同规划文档 `:108,220`）；系统不知道客户为什么走，Agent 也无法凭空补这段数据。
5. **外部系统缺口**：没有订单、物流、改期系统接口；豆姐举的"改车票时间"链路起点在本项目不存在（`docs/新手入门-AI客服是怎么工作的.md:68-70`）。**Agent 不能凭空补数，只能补"已有接口的组合查询"**。

**Agent 能补什么、不能补什么：**

- 能补：在已有只读工具集合内（`/api/ask` 换问法重试一次、自有票库存、政策 KB、商品档案）由模型选择查询顺序，减少"问句被压成一个错误槽位"导致的错价；把上面的 1/3 类场景转成"先反问澄清再查"。
- 不能补：群聊里根本没有的报价、票务没配模板的场次、订单/物流数据、客户没说出口的预算。
- **红线不可绕**：价格、日期、位置事实必须只来自票务/自有票/商品档案；Agent 只能调用**只读白名单工具**，禁止自己写价、禁止直接调用发送接口；最终文本仍必须过 `guard_ticket_reply()`，`guards.price` / `guards.seat_promise` 不允许关（`ai_reply_engine.py:468-470,607-624`）。

### 3.4 风险清单

| 风险 | 触发方式 | 现有防线 / 需要的加固 |
|---|---|---|
| Agent 编价 | 工具返回被截断或 Agent 自己"算一下" | 现：`guard_ticket_reply()` 数字白名单（`:556-611`）；加：工具结果结构化 schema，模型不许输出价格字段 |
| 承诺位置 | Agent 看到群报价里的排位就直接说 | 现：位置承诺闸 + 区域披露闸（`:613-638`）；加：闸门放在 Agent 之后、发送之前，唯一出口 |
| 绕过闸门误发 | Agent 自己调发送接口 | 现：真发统一走 `_send_text_with_separator()`（`auto_reply_service.py:1103-1108`）；加：发送接口只接受"已过闸门"的 token，Agent 无发送权限 |
| 闲鱼风控 | 多轮工具+多轮回复导致消息变长/变快 | 现：限频、随机延迟、重复报价冷却 20s、安全问卷识别（`auto_reply_service.py:1001-1008,1026-1055`）；加：Agent 步数预算 + 每会话最多 1 次额外工具调用 |
| 回归被破坏 | 改 prompt/工具顺序后旧用例失败 | 现：`tests/ai_regression.py` + 沙盒回归用例；加：把闸门触发原因纳入断言 |

---

## 4. Recommendation 与分阶段路线

**推荐：保持 workflow 骨架；在"不确定回合"引入最多一轮受限工具调用（agentic step），不做完整 Agent loop。** 理由：现有痛点是可枚举的事实/槽位问题，已经有一层事实源和一层闸门；完整 Agent 增加成本和绕闸风险，却不增加任何新数据源。

| 阶段 | 内容 | 主要文件 | 验收信号 |
|---|---|---|---|
| P0 先量再改（1-2 人天估） | 用沙盒导出 `system_prompt`/`user_prompt` 长度与调用次数；给 `guard_ticket_reply()` 的 `reason` 和 FAQ/位置/跳过润色的分支打点；统计一周 | `ai_reply_engine.py:2447-2448`、`auto_reply_service.py:707-716,1096` | 有基线：闸门回退率、无价回退率、平均 prompt 长度、平均调用次数 |
| P1 修 workflow（2-4 人天估） | 槽位 validator：多日期/多票面/艺人冲突 → `maybe/askBack` + `quote=null`；扩 FAQ/政策 KB；把 `P2-4/P2-5` 的"未做"按优先级挑一个落地 | `ai_reply_engine.py:1075-1097,1190-1230`、`ai_playbook.py`、`docs/票务系统与AI话术优化规划-2026-12-07.md:219-220` | 沙盒回归里"多值冲突"用例不再静默取一；错价投诉为 0 |
| P2 受限工具调用（3-5 人天估） | 模型只输出结构化 `need_tool`（工具名 + 参数），程序执行**只读白名单**工具并回填事实卡片，最多 1 轮；之后照旧走闸门和发送链；只在白名单测试号灰度 | `auto_reply_service.py:676-826,828-1153`、`ai_reply_engine.py:1936-2286`、`ticket_price_bridge.py:216-315` | 灰度会话中"答非所问/无价回退"下降，且闸门回退不升；token 增幅在预算内 |
| P3 完整 Agent（**2026-12-08 老板确认不做**） | 多轮规划 + 工具观察 + 目标达成判定；状态持久化；发送权限收口 | 新模块 + 全链路改造 | 已决定不做，除非第 5 节触发条件出现后重新立项 |
| P2 受限工具调用（**2026-12-08 挂起，等 P0 数据**） | 模型输出结构化 need_tool，程序执行只读白名单工具，最多 1 轮 | `auto_reply_service.py` / `ai_reply_engine.py` / `ticket_price_bridge.py` | 先跑 P0 基线：仅当「多轮组合查询」会话占比 > 20%（第 5 节触发条件 2）才启动；否则取消 |
| 替代方向（**建议优先**） | 票务规划里的 P2-4 LangExtract 低置信群消息二次抽取——才是「数据拿不全」的正解，离线批处理不碰线上闸门 | 票务仓 `parse.js` + 夜间批处理 | 低置信报价被正确捡回，且不增加线上 token / 绕闸风险 |

**回滚设计**：P1/P2 每个新能力都做成配置项（沿用 `guards.*` / `seat_rules` 风格，`ai_reply_engine.py:642-657`），关掉即回旧路径；不允许在 Agent 路径里新建第二个发送入口。

---

## 5. 什么情况下才该升级成 Agent（触发条件）

以下为**建议阈值**，需用 P0 的真实基线校准；满足其中至少两条再评估 P3：

1. **事实缺失成为主要失败原因**：闸门回退中 `facts_missing` / `unquoted_price` / `invented_day` 合计 > 5%，且人工补查后能成交的样本 > 30%。
2. **多轮组合查询成为刚需**：> 20% 的会话需要"查 A → 根据结果查 B"才能回答，且现有 `ask_ticket()` 单次调用无法表达。
3. **外部只读接口就绪**：订单/物流/改期政策等接口上线，且能把价格/日期/位置红线写成可执行的 validator（而不只是 prompt 文本）。
4. **新数据源不可枚举**：客户问题类型增长到 FAQ/意图分类维护不过来（新增意图每周 > 3 个），固定分支改动成本明显超过写 tool schema。
5. **成本与风控预算允许**：单会话 token 成本低于单笔毛利的可接受比例，且多轮消息不会触发闲鱼限频/风控（现有 `reply_policy` 限频和 20s 冷却仍有效）。
6. **治理就绪**：有轨迹日志、步数预算、发送权限收口、灰度与一键回滚；否则不上。

**反向触发（立即停止 Agent 化）**：出现 1 起 Agent 编价/承诺位置导致的纠纷，或闸门被绕过 1 次，或灰度期闸门回退率上升。

---

## 6. 独立判断（回应豆姐"不一定非得做成 Agent"）

同意豆姐。三点依据：

1. **语义错位**：上游 XianyuAutoAgent 和我们现在系统里叫"Agent"的东西，都是"提示词路由 + 一次生成"；把它升级成严格 Agent 是从零加能力，不是"补齐开源原貌"。
2. **瓶颈错位**：项目现有能力已经覆盖豆姐说的 5 步中的 4.5 步（`docs/新手入门-AI客服是怎么工作的.md:60-70`）；真正让回答"驴唇不对马嘴"的是注释里写明的事实粗糙和闸门回退（`ai_reply_engine.py:2182-2188`、`auto_reply_service.py:717-720`），不是模型不会规划。日志里 `AI 输出与模板原文完全一致（空转）`（`websocket/logs/websocket.log:30658,36002`）也说明模型常常没创造出新信息，只是在复述事实卡片。
3. **红线不对称**：价格/日期/位置错了是资金和纠纷损失，而 Agent 的收益是"少几次人工追问"。在闸门之外再放一个能自主调用工具的模型，收益/风险比不划算。先把 validator 和受限工具调用做好，等第 5 节信号出现再谈 Agent。

---

## 7. 证据来源清单

### 本地代码（路径:行号）

- `websocket/app/services/xianyu/auto_reply_service.py:676-826`：票务回复 AI 润色入口、跳过规则、失败回退。
- 同上 `:828-1153`：票务桥真发流程（查价、风控、冷却、限频、延迟、润色、发送）。
- 同上 `:1160-1312`：消息主入口固定分支顺序、灰度挡板、三档开关。
- `websocket/app/services/xianyu/ticket_price_bridge.py:32-38,112-128,188-213,216-315`：缓存、模板识别、自有票、`/api/ask` 调用。
- `websocket/app/services/xianyu/ai_reply_engine.py:158-185,194-238`：引擎初始化、默认提示词、硬规则。
- 同上 `:313-446`：事实卡片与 system prompt 组装（全局规则→账号→商品→底线→报价→介入深度）。
- 同上 `:448-657`：六道闸门、开关、回退逻辑。
- 同上 `:1075-1097,1099-1164,1190-1330`：槽位抽取、TTL 继承、冲突话题、问句补全。
- 同上 `:1936-2286`：单次 LLM 调用主流程、FAQ/位置分支、闸门后处理。
- 同上 `:2310-2487`：沙盒试聊与 prompt 原文返回。
- `common/services/global_ai.py:1-5,25-38,57-75`：三层 AI 配置与全局 Key/规则书/FAQ/确认开关。
- `common/services/ai_playbook.py:18-25,188-200,481-540`：提示词长度上限、默认规则书、报价事实渲染。
- `websocket/logs/websocket.log:30656,30658,36000,36002`：闸门回退与 AI 空转的实测日志证据。

### git 证据

- `.git/shallow` = `5bd9bfd6e69031d0b0d2f350d1e16b870052a325`（本地历史边界）。
- `git remote -v`：闲鱼仓 origin = `xiejinhe/xianyu-auto-reply`；票务仓 origin = `xiejinhe/wx-cli-ticket`。
- `git log --reverse --oneline`：闲鱼 34 条，票务 45 条；`git show --stat` 于 `9df382d` / `b41099b`。
- `git show 5bd9bfd:websocket/app/services/xianyu/ai_reply_engine.py`（detect_intent 第 279 行、generate_reply 第 708 行）；`git show 5bd9bfd:websocket/app/services/xianyu/auto_reply_service.py`（get_ai_reply 第 2119 行、generate_reply 调用第 2232 行）。
- GitHub API：`https://api.github.com/repos/xiejinhe/xianyu-auto-reply/commits?per_page=5`（远端父提交 63cb00a… 存在，本地缺失）。

### 文档

- `docs/交接文档-2026-12-02.md:1-25`：两套系统关系、闲鱼不查价不加价、AI 未接时期的历史状态。
- `docs/新手入门-AI客服是怎么工作的.md:27-50,54-70`：七步链路、"AI 只负责第⑤步"、豆姐 5 步对照。
- `docs/行业调研-票务客服与数据统计-2026-12-07.md:11-12,41-44,51-54,64-65`：只借鉴不引入、Parlant/Rudder/XianyuAutoAgent、不引入重型平台、多值冲突方案。
- `docs/票务系统与AI话术优化规划-2026-12-07.md:107-108,219-220`：P2-4 LangExtract 低置信兜底、P2-5 未成交原因打标均未做。
- `tests/ai_regression.py`、`tests/test_api_contract.py`、`tests/seat_rules_regression.py`：现有回归入口。

### 上游网络来源（本次在线只读核实）

- `https://github.com/xiejinhe/xianyu-auto-reply`：AGPL-3.0 且声明禁商用。
- `https://github.com/shaxiu/XianyuAutoAgent`：README 的"多专家协同决策"描述及 `XianyuAgent.py`（可访问最早提交 `7dfb09c`，2025-03-14；main 分支同构）——`XianyuReplyBot.generate_reply()` 四步固定路由、`BaseAgent._call_llm()` 单次调用、无 tools/function_call/循环。
