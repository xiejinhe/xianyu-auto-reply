/**
 * 政策知识库 API
 *
 * 对应后端：
 * - `GET  /api/v1/policy-kb`        条款列表（envelope.data 为 {items, count}，兼容直接返回数组）
 * - `POST /api/v1/policy-kb/save`   整表保存（管理员）
 * - `POST /api/v1/policy-kb/match`  试检索
 *
 * `utils/request` 的 get/post 只返回 response.data（即后端信封 {success, code, message, data}），
 * 所以这里必须再取一层 `data`，不能直接把信封当业务数据用。
 */
import { get, post } from '@/utils/request'

const POLICY_KB_PREFIX = '/api/v1/policy-kb'

export interface PolicyKbItem {
  id: string
  category: string
  keywords: string[]
  answer: string
  priority: number
  enabled: boolean
  confidence?: number
}

export interface PolicyMatchHit {
  id: string
  category: string
  answer: string
  score: number
}

interface ApiEnvelope<T> {
  success?: boolean
  code?: number
  message?: string
  data?: T | null
}

interface PolicyKbListPayload {
  items?: unknown
  count?: number
}

interface PolicyMatchPayload {
  question?: string
  matches?: unknown
  count?: number
}

const toText = (value: unknown, fallback = ''): string => {
  if (typeof value === 'string') return value
  if (value === null || value === undefined) return fallback
  return String(value)
}

const toNumber = (value: unknown, fallback = 0): number => {
  const number = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(number) ? number : fallback
}

/** 关键词兜底：后端可能给数组，也可能给逗号分隔字符串 */
const toKeywords = (value: unknown): string[] => {
  if (Array.isArray(value)) {
    return value.map((item) => toText(item).trim()).filter(Boolean)
  }
  if (typeof value === 'string') {
    return value
      .split(/[,，、\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
  }
  return []
}

const normalizeItem = (raw: unknown, index: number): PolicyKbItem => {
  const record = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  return {
    id: toText(record.id) || `policy-local-${index + 1}`,
    category: toText(record.category) || '其他',
    keywords: toKeywords(record.keywords ?? record.keyword),
    answer: toText(record.answer),
    priority: Math.min(10, Math.max(1, toNumber(record.priority, 5) || 5)),
    enabled: record.enabled === undefined ? true : Boolean(record.enabled),
  }
}

const normalizeItems = (value: unknown): PolicyKbItem[] => {
  if (!Array.isArray(value)) return []
  return value.map((raw, index) => normalizeItem(raw, index))
}

/** 从信封里取出条款数组：兼容 data 直接是数组、data.items、或裸数组 */
const pickItems = (payload: unknown): PolicyKbItem[] => {
  if (Array.isArray(payload)) return normalizeItems(payload)
  if (payload && typeof payload === 'object') {
    const list = (payload as PolicyKbListPayload).items
    if (Array.isArray(list)) return normalizeItems(list)
  }
  return []
}

const pickMatches = (value: unknown): PolicyMatchHit[] => {
  if (!Array.isArray(value)) return []
  return value.map((raw) => {
    const record = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
    return {
      id: toText(record.id),
      category: toText(record.category) || '其他',
      answer: toText(record.answer),
      score: toNumber(record.score),
    }
  })
}

/** 读取全部条款 */
export async function getPolicyKb(): Promise<PolicyKbItem[]> {
  const res = await get<ApiEnvelope<PolicyKbListPayload | PolicyKbItem[]>>(POLICY_KB_PREFIX)
  if (res?.success === false) throw new Error(res.message || '加载政策知识库失败')
  return pickItems(res?.data)
}

/** 整表保存（后端要求至少保留 1 条，且 answer / keywords 不能为空） */
export async function savePolicyKb(items: PolicyKbItem[]): Promise<PolicyKbItem[]> {
  const res = await post<ApiEnvelope<PolicyKbListPayload | PolicyKbItem[]>>(
    `${POLICY_KB_PREFIX}/save`,
    { items },
  )
  if (res?.success === false) throw new Error(res.message || '保存政策知识库失败')
  const saved = pickItems(res?.data)
  return saved.length > 0 ? saved : items
}

/** 试检索：仅条款类问题，价格类问题后端故意返回空命中 */
export async function matchPolicy(question: string): Promise<PolicyMatchHit[]> {
  const res = await post<ApiEnvelope<PolicyMatchPayload>>(`${POLICY_KB_PREFIX}/match`, {
    question,
  })
  if (res?.success === false) throw new Error(res.message || '检索失败')
  return pickMatches(res?.data?.matches)
}
