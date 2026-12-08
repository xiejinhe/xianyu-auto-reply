/**
 * 位置与话术规则接口（/api/v1/seat-rules）
 *
 * - `GET  /api/v1/seat-rules`       读规则（登录即可）
 * - `POST /api/v1/seat-rules/save`  管理员保存（body {rules:{...}}）
 * - `POST /api/v1/seat-rules/reset` 管理员恢复默认
 *
 * 注意：utils/request 的 `get` 只返回 response.data，所以这里还要再取一层 `.data.rules`。
 * 后端可能返回缺字段的老数据，一律用 normalizeSeatRules 补齐默认值，避免 undefined 崩页面。
 */
import { get, post } from '@/utils/request'

export type ReportArea = 'always' | 'on_request' | 'never'
export type SourceKey = 'owned' | 'group' | 'daipai' | 'none'
export type TemplateKey =
  | 'group_quote_no_area'
  | 'group_quote_with_area'
  | 'daipai_quote'
  | 'position_ask_searchable'
  | 'position_ask_locked'
  | 'seat_rewrite'
export type GuardKey =
  | 'price'
  | 'seat_promise'
  | 'area_disclosure'
  | 'image_price'
  | 'invented_day'
  | 'banned_words'
  | 'slot_conflict_clarify'
  | 'face_price_breakdown'
/** 话术开头骨架：报价 / 没票 / 需要澄清 三类，同会话轮换 */
export type VariantKey = 'quote' | 'none' | 'ask'

/** 逐档报价配置：问句词、价格词、反问/汇总话术、含糊词（都是配置，不写死在代码里） */
export interface FaceBreakdown {
  enabled: boolean
  question_keywords: string[]
  price_keywords: string[]
  ask_day_reply: string
  summary_header: string
  price_line: string
  missing_suffix: string
  vague_words: string[]
}

export interface SourceRule {
  report_area: ReportArea
  promise_row: boolean
  promise_seat_no: boolean
  search_position: boolean
  note: string
}

export interface SeatRules {
  enabled: boolean
  sources: Record<SourceKey, SourceRule>
  area_words: string[]
  position_words: string[]
  templates: Record<TemplateKey, string>
  guards: Record<GuardKey, boolean>
  /** 开头骨架：每类多套，同会话轮换；空串代表不带前缀 */
  variants: Record<VariantKey, string[]>
  /** 逐档报价：词表与话术全部可配 */
  face_breakdown: FaceBreakdown
  /** 后端会带 version，页面不改它，只负责原样回传 */
  version?: number
}

export const REPORT_AREA_VALUES: ReportArea[] = ['always', 'on_request', 'never']
export const SOURCE_KEYS: SourceKey[] = ['owned', 'group', 'daipai', 'none']
export const TEMPLATE_KEYS: TemplateKey[] = [
  'group_quote_no_area',
  'group_quote_with_area',
  'daipai_quote',
  'position_ask_searchable',
  'position_ask_locked',
  'seat_rewrite',
]
export const GUARD_KEYS: GuardKey[] = [
  'price',
  'seat_promise',
  'area_disclosure',
  'image_price',
  'invented_day',
  'banned_words',
  'slot_conflict_clarify',
  'face_price_breakdown',
]
export const VARIANT_KEYS: VariantKey[] = ['quote', 'none', 'ask']

const SEAT_RULES_PREFIX = '/api/v1/seat-rules'

/** 与后端 common/services/rule_config.py 的内置默认值保持一致，用于兜底渲染 */
export function createDefaultSeatRules(): SeatRules {
  return {
    version: 1,
    enabled: true,
    sources: {
      owned: { report_area: 'always', promise_row: true, promise_seat_no: true, search_position: true, note: '' },
      group: { report_area: 'on_request', promise_row: false, promise_seat_no: false, search_position: true, note: '位置随机，以实际出票为准' },
      daipai: { report_area: 'never', promise_row: false, promise_seat_no: false, search_position: false, note: '位置随机安排，按票面档位出票' },
      none: { report_area: 'never', promise_row: false, promise_seat_no: false, search_position: false, note: '' },
    },
    area_words: ['区', '内场', '看台', '排', '座位', '位置', '靠前', '前面', '前排', '中间', '边上'],
    position_words: ['位置', '座位', '几区', '哪个区', '前排', '靠前', '前面', '中间', '边上', '好点'],
    templates: {
      group_quote_no_area: '有的，{face}票面，{price}一张，位置随机，要的话我帮您留。',
      group_quote_with_area: '有的，{area}，{face}票面，{price}一张，位置随机，以实际出票为准，要的话我帮您留。',
      daipai_quote: '{face}票面，{price}一张，位置随机安排。',
      position_ask_searchable: '位置可以帮您留意，您大概想要什么区域或者什么排？我看看能不能找到。',
      position_ask_locked: '这个只能随机出票，位置挑不了，出票后看实际分到的。',
      seat_rewrite: '位置随机，以实际出票为准。',
    },
    guards: {
      price: true,
      seat_promise: true,
      area_disclosure: true,
      image_price: true,
      invented_day: true,
      banned_words: true,
      slot_conflict_clarify: true,
      face_price_breakdown: true,
    },
    variants: {
      quote: ['有的，', '这个有货，', ''],
      none: ['这个暂时没有，', '这边暂时没看到，', '说实话，这个暂时没有，'],
      ask: ['这样，', '跟你说下，', ''],
    },
    // 逐档报价：与后端 rule_config.default_seat_rules() 默认值逐字一致
    face_breakdown: {
      enabled: true,
      question_keywords: ['分别', '各自', '逐个', '逐档', '每档', '每一档', '各档', '各个', '各是', '都是', '都', '均', '加多少'],
      price_keywords: ['多少钱', '什么价', '什么价位', '价格', '报价', '几块', '几块钱', '加多少'],
      ask_day_reply: '具体是哪天的呀？告诉我日期，我按那天把每个档位的价格挨个报给你。',
      summary_header: '各档售价：',
      price_line: '{face}票面 ¥{price}',
      missing_suffix: '票面暂时没看到',
      vague_words: ['帮你确认下', '稍等', '回头看'],
    },
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const asBool = (value: unknown, fallback: boolean): boolean => {
  if (typeof value === 'boolean') return value
  if (typeof value === 'number') return value !== 0
  if (typeof value === 'string') {
    const text = value.trim().toLowerCase()
    if (['1', 'true', 'yes', 'on', '是', '开', '开启'].includes(text)) return true
    if (['0', 'false', 'no', 'off', '否', '关', '关闭'].includes(text)) return false
  }
  return fallback
}

const asReportArea = (value: unknown, source: SourceKey): ReportArea => {
  const text = String(value ?? '').trim().toLowerCase()
  if (text === 'always' || text === 'on_request' || text === 'never') return text
  return source === 'none' ? 'never' : 'on_request'
}

/** 词表：字符串按分隔符拆开，去空、去重（保存前也复用这个函数） */
export function normalizeWords(value: unknown, fallback: string[] = []): string[] {
  let source: unknown = value
  if (typeof source === 'string') source = source.split(/[,，、;；\n\r\s]+/)
  if (!Array.isArray(source)) return [...fallback]
  const result: string[] = []
  for (const item of source) {
    if (typeof item !== 'string' && typeof item !== 'number') continue
    const word = String(item).trim()
    if (word && !result.includes(word)) result.push(word)
  }
  return result
}

const asText = (value: unknown, fallback: string): string => {
  if (typeof value !== 'string') return fallback
  const text = value.trim()
  return text ? text : fallback
}

/**
 * 开头骨架：允许空串（代表不带前缀），所以不能复用 normalizeWords。
 * 字符串按行拆，逐行 trim，去重，最多 8 套；全空回落默认。
 */
export function normalizeVariants(value: unknown, fallback: string[]): string[] {
  let source: unknown = value
  if (typeof source === 'string') source = source.split('\n')
  if (!Array.isArray(source)) return [...fallback]
  const result: string[] = []
  for (const item of source) {
    if (typeof item !== 'string' && typeof item !== 'number') continue
    const text = String(item).trim().slice(0, 40)
    if (!result.includes(text)) result.push(text)
    if (result.length >= 8) break
  }
  return result.length ? result : [...fallback]
}

/** 任何输入都返回完整规则结构：缺字段补默认、非法值回落，不会出现 undefined */
export function normalizeSeatRules(raw: unknown): SeatRules {
  const defaults = createDefaultSeatRules()
  if (!isRecord(raw)) return defaults

  const rawSources = isRecord(raw.sources) ? raw.sources : {}
  const sources = {} as Record<SourceKey, SourceRule>
  for (const key of SOURCE_KEYS) {
    const item = isRecord(rawSources[key]) ? (rawSources[key] as Record<string, unknown>) : {}
    const base = defaults.sources[key]
    sources[key] = {
      report_area: asReportArea(item.report_area, key),
      promise_row: asBool(item.promise_row, base.promise_row),
      promise_seat_no: asBool(item.promise_seat_no, base.promise_seat_no),
      search_position: asBool(item.search_position, base.search_position),
      note: typeof item.note === 'string' ? item.note : base.note,
    }
  }

  const rawTemplates = isRecord(raw.templates) ? raw.templates : {}
  const templates = {} as Record<TemplateKey, string>
  for (const key of TEMPLATE_KEYS) {
    templates[key] = asText(rawTemplates[key], defaults.templates[key])
  }

  const rawGuards = isRecord(raw.guards) ? raw.guards : {}
  const guards = {} as Record<GuardKey, boolean>
  for (const key of GUARD_KEYS) {
    guards[key] = asBool(rawGuards[key], defaults.guards[key])
  }

  const versionNumber = Number(raw.version)

  const rawVariants = isRecord(raw.variants) ? raw.variants : {}
  const variants = {} as Record<VariantKey, string[]>
  for (const key of VARIANT_KEYS) {
    variants[key] = normalizeVariants(rawVariants[key], defaults.variants[key])
  }

  // 逐档报价：缺字段回落默认；词表按通用词表口径去空去重（显式空数组保留，等于关掉识别）
  const rawFb = isRecord(raw.face_breakdown) ? raw.face_breakdown : {}
  const fbBase = defaults.face_breakdown
  const face_breakdown: FaceBreakdown = {
    enabled: asBool(rawFb.enabled, fbBase.enabled),
    question_keywords: normalizeWords(rawFb.question_keywords, fbBase.question_keywords),
    price_keywords: normalizeWords(rawFb.price_keywords, fbBase.price_keywords),
    vague_words: normalizeWords(rawFb.vague_words, fbBase.vague_words),
    ask_day_reply: asText(rawFb.ask_day_reply, fbBase.ask_day_reply),
    summary_header: asText(rawFb.summary_header, fbBase.summary_header),
    price_line: asText(rawFb.price_line, fbBase.price_line),
    missing_suffix: asText(rawFb.missing_suffix, fbBase.missing_suffix),
  }

  return {
    version: Number.isFinite(versionNumber) && versionNumber >= 1 ? Math.floor(versionNumber) : defaults.version,
    enabled: asBool(raw.enabled, defaults.enabled),
    sources,
    area_words: normalizeWords(raw.area_words, defaults.area_words),
    position_words: normalizeWords(raw.position_words, defaults.position_words),
    templates,
    guards,
    variants,
    face_breakdown,
  }
}

interface SeatRulesEnvelope {
  success?: boolean
  code?: number
  message?: string
  data?: { rules?: unknown } | null
}

export async function getSeatRules(): Promise<SeatRules> {
  const result = await get<SeatRulesEnvelope>(SEAT_RULES_PREFIX)
  if (result && result.success === false) {
    throw new Error(result.message || '读取位置与话术规则失败')
  }
  return normalizeSeatRules(result?.data?.rules)
}

/** 保存并返回后端规整后的规则（以它为准刷新页面，避免本地校验口径和后端不一致） */
export async function saveSeatRules(rules: SeatRules): Promise<SeatRules> {
  const result = await post<SeatRulesEnvelope>(`${SEAT_RULES_PREFIX}/save`, { rules })
  if (!result || result.success === false) {
    throw new Error(result?.message || '保存位置与话术规则失败')
  }
  return normalizeSeatRules(result.data?.rules)
}

export async function resetSeatRules(): Promise<SeatRules> {
  const result = await post<SeatRulesEnvelope>(`${SEAT_RULES_PREFIX}/reset`, {})
  if (!result || result.success === false) {
    throw new Error(result?.message || '恢复默认规则失败')
  }
  return normalizeSeatRules(result.data?.rules)
}
