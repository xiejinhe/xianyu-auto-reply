/**
 * 数据看板（询价漏斗）API
 *
 * 对应后端 `GET /api/v1/funnel/stats`：基于 xy_quote_events 的询价→报出→下单统计。
 * 注意后端该接口直接返回统计体（`{ok, range, totals, ...}`），不像其它接口那样包一层
 * `{success, code, data}`；这里两种形态都兼容，并统一补默认值，页面拿到的永远是可渲染结构。
 */
import { get } from '@/utils/request'

const FUNNEL_PREFIX = '/api/v1/funnel'

/** 汇总数字 */
export interface FunnelTotals {
  quotes: number
  quoted_yes: number
  quoted_other: number
  blocked: number
  orders: number
  gross_profit: number
}

export interface FunnelLevelRow {
  level: string
  count: number
}

export interface FunnelTemplateRow {
  template_id: string
  count: number
  quoted: number
}

export interface FunnelDayRow {
  date: string
  count: number
  quoted: number
  blocked: number
}

export interface FunnelHitSourceRow {
  hit_source: string
  count: number
  quoted: number
}

export interface FunnelBlockReasonRow {
  reason: string
  count: number
}

/** 页面使用的完整统计结构（所有字段都有值） */
export interface FunnelStats {
  range: { from: string; to: string }
  totals: FunnelTotals
  by_level: FunnelLevelRow[]
  by_template: FunnelTemplateRow[]
  by_day: FunnelDayRow[]
  by_hit_source: FunnelHitSourceRow[]
  block_reasons: FunnelBlockReasonRow[]
  knowledge_note: string
}

/** 后端原始结构（字段都可能缺失，做兜底用） */
interface FunnelStatsRaw {
  ok?: boolean
  success?: boolean
  code?: number
  message?: string
  data?: FunnelStatsRaw | null
  range?: { from?: string; to?: string }
  totals?: Partial<FunnelTotals>
  by_level?: Array<{ level?: string; count?: number | string }>
  by_template?: Array<{ template_id?: string; count?: number | string; quoted?: number | string }>
  by_day?: Array<{ date?: string; count?: number | string; quoted?: number | string; blocked?: number | string }>
  by_hit_source?: Array<{ hit_source?: string; count?: number | string; quoted?: number | string }>
  block_reasons?: Array<{ reason?: string; count?: number | string }>
  knowledge_note?: string
}

const DEFAULT_NOTE = '毛利仅按有成本价的报价估算，未扣手续费；报价只算确定有票档，其它档位单独统计，被拦截的询价不会发出报价。'

/** 数字兜底：任何脏数据都收敛成有限数字 */
const toNumber = (value: unknown, fallback = 0): number => {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) ? number : fallback
}

const toText = (value: unknown, fallback = ''): string => {
  if (typeof value === 'string') return value
  if (value === null || value === undefined) return fallback
  return String(value)
}

const normalizeStats = (raw: FunnelStatsRaw | null | undefined): FunnelStats => {
  const totals = raw?.totals || {}
  return {
    range: {
      from: toText(raw?.range?.from),
      to: toText(raw?.range?.to),
    },
    totals: {
      quotes: toNumber(totals.quotes),
      quoted_yes: toNumber(totals.quoted_yes),
      quoted_other: toNumber(totals.quoted_other),
      blocked: toNumber(totals.blocked),
      orders: toNumber(totals.orders),
      gross_profit: Math.round(toNumber(totals.gross_profit) * 100) / 100,
    },
    by_level: (Array.isArray(raw?.by_level) ? raw.by_level : []).map((row) => ({
      level: toText(row?.level),
      count: toNumber(row?.count),
    })),
    by_template: (Array.isArray(raw?.by_template) ? raw.by_template : []).map((row) => ({
      template_id: toText(row?.template_id),
      count: toNumber(row?.count),
      quoted: toNumber(row?.quoted),
    })),
    by_day: (Array.isArray(raw?.by_day) ? raw.by_day : []).map((row) => ({
      date: toText(row?.date),
      count: toNumber(row?.count),
      quoted: toNumber(row?.quoted),
      blocked: toNumber(row?.blocked),
    })),
    by_hit_source: (Array.isArray(raw?.by_hit_source) ? raw.by_hit_source : []).map((row) => ({
      hit_source: toText(row?.hit_source),
      count: toNumber(row?.count),
      quoted: toNumber(row?.quoted),
    })),
    block_reasons: (Array.isArray(raw?.block_reasons) ? raw.block_reasons : []).map((row) => ({
      reason: toText(row?.reason, '未记录原因'),
      count: toNumber(row?.count),
    })),
    knowledge_note: toText(raw?.knowledge_note) || DEFAULT_NOTE,
  }
}

/**
 * 拉取漏斗统计
 * @param options.days 统计天数（后端限制 1~90，页面用 7/14/30）
 * @param options.accountId 闲鱼账号ID，留空=全部账号
 */
export async function getFunnelStats(options: {
  days: number
  accountId?: string
}): Promise<FunnelStats> {
  const params = new URLSearchParams()
  params.set('days', String(options.days))
  const accountId = (options.accountId || '').trim()
  if (accountId) params.set('account_id', accountId)

  const raw = await get<FunnelStatsRaw>(`${FUNNEL_PREFIX}/stats?${params.toString()}`)
  // 兼容两种形态：直接返回统计体，或包一层 {success, code, data}
  const body = raw && raw.data && typeof raw.data === 'object' ? raw.data : raw
  if (raw?.success === false || body?.success === false) {
    throw new Error(raw?.message || body?.message || '加载数据看板失败')
  }
  if (!body || typeof body !== 'object') {
    throw new Error('数据看板返回为空')
  }
  return normalizeStats(body)
}
