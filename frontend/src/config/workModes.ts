/**
 * 客服工作方式：把「两套并存的控制」收成一个下拉/一张卡。
 *
 * 以前老板要同时在两个地方配才能决定"客户来了怎么办"：
 *   - xy_accounts.reply_mode（auto/ticket_only/quote_only/off）→ 要不要发
 *   - metadata.ai_chat_mode（off/quote_only/quote_guide/full）→ AI 说不说
 * 两套都有 off / quote_only，但含义不同，最容易改错。
 *
 * 这里只做**展示层的映射**：选一张卡 = 同时写这两个字段，
 * 后端存储和判断逻辑一行不动，老账号配置零迁移。
 * 需要精细控制的场景（只查价盯盘、auto+AI关）仍然可以在「高级」里手选。
 */

export type ReplyMode = 'auto' | 'ticket_only' | 'quote_only' | 'off'
export type AiChatMode = 'off' | 'quote_only' | 'quote_guide' | 'full'

export interface WorkModeDef {
  key: string
  label: string
  desc: string
  reply_mode: ReplyMode
  ai_chat_mode: AiChatMode
  /** 这个档位要不要 AI 开着才有效 */
  needs_ai: boolean
  /** 报价话术从哪来——老板最容易被这个坑到 */
  script: string
  tone: 'slate' | 'emerald' | 'blue' | 'violet'
}

/** 主推的 5 档，按「越来越自动」排列 */
export const WORK_MODES: WorkModeDef[] = [
  {
    key: 'human',
    label: '全人工',
    desc: '什么都不自动做，你自己聊',
    reply_mode: 'off',
    ai_chat_mode: 'off',
    needs_ai: false,
    script: '不自动发消息，也不查价',
    tone: 'slate',
  },
  {
    key: 'template_only',
    label: '只报价，不接 AI',
    desc: '只回问价，模板话术；其他消息不回',
    reply_mode: 'ticket_only',
    ai_chat_mode: 'off',
    needs_ai: false,
    script: '用「话术模板」页的模板（多套轮换）',
    tone: 'emerald',
  },
  {
    key: 'ai_quote',
    label: 'AI 只报价',
    desc: 'AI 说人话报个价，不主动推销',
    reply_mode: 'auto',
    ai_chat_mode: 'quote_only',
    needs_ai: true,
    script: '用「位置与话术规则」里的 AI 话术',
    tone: 'blue',
  },
  {
    key: 'ai_guide',
    label: 'AI 报价 + 引导下单',
    desc: '报价之后顺势问张数、引导拍下（推荐）',
    reply_mode: 'auto',
    ai_chat_mode: 'quote_guide',
    needs_ai: true,
    script: '用「位置与话术规则」里的 AI 话术',
    tone: 'blue',
  },
  {
    key: 'ai_full',
    label: 'AI 全程接管',
    desc: '除问价外，闲聊/催单/售后话术也接',
    reply_mode: 'auto',
    ai_chat_mode: 'full',
    needs_ai: true,
    script: '用「位置与话术规则」里的 AI 话术',
    tone: 'violet',
  },
]

/** 当前账号落在哪一档；不在 5 档里返回 null（=自定义组合） */
export function detectWorkMode(
  reply_mode?: string | null,
  ai_chat_mode?: string | null,
): string | null {
  const rm = (reply_mode || 'auto') as ReplyMode
  const ai = (ai_chat_mode || 'quote_guide') as AiChatMode
  const hit = WORK_MODES.find(m => m.reply_mode === rm && m.ai_chat_mode === ai)
  return hit ? hit.key : null
}

/** 拿某一档的最新定义 */
export function workModeOf(key: string | null): WorkModeDef | undefined {
  return WORK_MODES.find(m => m.key === key)
}

/**
 * 用一句话说清"现在客户问价，话术从哪来"。
 * 老板的痛点是：以为改了 A 页，实际生效的是 B 页。
 */
export function describeActiveScript(
  reply_mode?: string | null,
  ai_chat_mode?: string | null,
): string {
  const rm = (reply_mode || 'auto') as ReplyMode
  const ai = (ai_chat_mode || 'quote_guide') as AiChatMode
  if (rm === 'off') return '当前不自动回复（人工接管）'
  if (rm === 'quote_only') return '当前只算价记日志，不发送'
  if (rm === 'ticket_only') return '当前报价走「话术模板」，AI 不参与'
  if (ai === 'off') return '当前报价走「话术模板」；AI 已关，关键词/默认回复照常'
  return '当前报价走「位置与话术规则」里的 AI 话术'
}
