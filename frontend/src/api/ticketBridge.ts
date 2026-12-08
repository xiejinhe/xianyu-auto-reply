import { get, post } from '@/utils/request'

const PREFIX = '/api/v1/ticket-bridge'

export interface TicketQuote {
  unit: number
  total: number
  cost: number
  profit: number
  marginPct: number
}

export interface TicketKnowledge {
  faces: number[]
  tiers: string[]
  areas: string[]
  days: string[]
}

export interface TicketAskResult {
  level: string
  reply: string
  answer: string
  model: string
  quote: TicketQuote | null
  quotes: Array<{ tier: string; cost: number; count: number }> | null
  matchedTemplate: string | null
  templateId: string | null
  knowledge?: TicketKnowledge
  sources?: unknown[]
}

export async function simulateAsk(payload: {
  question: string
  itemTitle?: string
  templateId?: string
}): Promise<{ success: boolean; message: string; data: TicketAskResult | null }> {
  return post(`${PREFIX}/ask`, payload)
}

/** 票务系统模板下拉项：name 给人看，_id 才是真正传给后端的模板ID */
export interface TicketTemplateOption {
  _id: string
  name: string
  keyword?: unknown
}

/** 走 8089 的票务桥代理，避免前端直连票务 4000 的跨域/token 问题 */
export async function fetchTicketTemplates(): Promise<TicketTemplateOption[]> {
  const result = await get<{ ok?: boolean; templates?: TicketTemplateOption[] }>(
    `${PREFIX}/templates`,
  )
  return result?.ok ? (result.templates || []) : []
}

export interface BridgeLogItem {
  id: number
  createdAt: string | null
  accountId: string
  question: string | null
  itemHint: string | null
  matchedTemplate: string | null
  answer: string | null
  level: string | null
  quote: TicketQuote | null
  sent: boolean
  sendMode: string | null
  fromAccount: string | null
  toAccount: string | null
  decisionReason: string | null
}

export async function fetchBridgeLogs(limit = 30): Promise<{
  success: boolean
  message: string
  data: BridgeLogItem[]
}> {
  return get(`${PREFIX}/logs?limit=${limit}`)
}
