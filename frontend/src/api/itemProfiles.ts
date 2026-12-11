import { get, post, put, del } from '@/utils/request'

const PREFIX = '/api/v1/item-profiles'

export interface ProfileTarget {
  account_id: string
  item_id: string
}

/** 票面资料库：标注每个票面属于内场还是看台，让 AI 听懂客户说的数字 */
export interface FaceValue {
  value: string
  area: string
}

/** 演出场次：一个场次可用「名称 / 别名 / 日期」三种说法命中，与开票批次正交 */
export interface ShowSession {
  name: string
  aliases: string[]
  dates: string[]
}

export interface ItemProfile {
  id?: number
  name: string
  targets: ProfileTarget[]
  account_id: string
  item_id: string
  business_type: 'paper' | 'daipai'
  /** 兼容旧字段；新档案以 ticket_template_id 为准 */
  template_id: string
  /** 显式绑定的票务模板ID，替代靠标题猜 */
  ticket_template_id: string
  /** auto=自有票优先再群票；group_only=只查群；owned_only=只查自有票 */
  quote_route: 'auto' | 'group_only' | 'owned_only'
  /** 可卖的自有票ID（从公共库存池勾选）；空=没勾过，按老逻辑用 item_id 匹配 */
  owned_ticket_ids: number[]
  artist: string
  venue: string
  show_dates: string[]
  /** 演出场次清单（代拍分场次定价）：[{name, aliases, dates}] */
  show_sessions: ShowSession[]
  face_values: FaceValue[]
  seat_notes: string
  area_notes: string
  extra_notes: string
  price_table: PriceRow[]
  rule_answers: Record<string, any>
  enabled: boolean
}

/** 代拍价目表一行：session=演出场次，area 是主维度（内场/看台），face 只在少数按票面定价时填 */
export interface PriceRow {
  session: string
  area: string
  face: string
  round: string
  seat_type: string
  min: number
  max: number
}

export interface ItemOption {
  account_id: string
  item_id: string
  title: string
  account_name: string
  offline?: boolean
  profile: ItemProfile | null
}

/** 档案列表项由后端 listProfiles 直接给出 */
export type ProfileListItem = ItemProfile

interface ApiResult<T> {
  success: boolean
  message?: string
  data?: T
}

/** 容错：旧档案的 face_values 可能是 [980] / ["980"] / [{value,area}] 混写 */
export function normalizeFaceValues(raw: any): FaceValue[] {
  return displayFaceValues(raw)
    .map(f => ({ value: f.value.trim(), area: f.area.trim() }))
    .filter(f => f.value)
}

/** 编辑态用：保留空行，否则「加一个票面」点了等于没加 */
export function displayFaceValues(raw: any): FaceValue[] {
  if (!Array.isArray(raw)) return []
  return raw.map((row: any) => {
    if (row && typeof row === 'object') {
      return { value: String(row.value ?? row.face ?? ''), area: String(row.area ?? '') }
    }
    return { value: String(row ?? ''), area: '' }
  })
}

/** 编辑态用：兼容老档案（无 show_sessions），并把别名/日期数组兜底成 [] */
export function displaySessions(raw: any): ShowSession[] {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((s: any) => s && (typeof s === 'object' || typeof s === 'string'))
    .map((s: any) => {
      if (typeof s === 'string') return { name: s, aliases: [], dates: [] }
      const list = (v: any): string[] => Array.isArray(v) ? v.map((x: any) => String(x ?? '').trim()).filter(Boolean)
        : String(v ?? '').split(/[,，、\s]+/).map((x: string) => x.trim()).filter(Boolean)
      return { name: String(s.name ?? s.session ?? ''), aliases: list(s.aliases), dates: list(s.dates) }
    })
    .filter((s: ShowSession) => s.name)
}

export const emptyProfile = (accountId = '', itemId = ''): ItemProfile => ({
  name: '',
  targets: accountId && itemId ? [{ account_id: accountId, item_id: itemId }] : [],
  account_id: accountId,
  item_id: itemId,
  business_type: 'paper',
  template_id: '',
  ticket_template_id: '',
  quote_route: 'auto',
  owned_ticket_ids: [],
  artist: '',
  venue: '',
  show_dates: [],
  show_sessions: [],
  face_values: [],
  seat_notes: '',
  area_notes: '',
  extra_notes: '',
  price_table: [],
  rule_answers: {},
  enabled: true,
})

export async function listProfiles(): Promise<ItemProfile[]> {
  const r = await get<ApiResult<ItemProfile[]>>(PREFIX)
  return r.data || []
}

export async function itemOptions(): Promise<ItemOption[]> {
  const r = await get<ApiResult<ItemOption[]>>(`${PREFIX}/options`)
  return r.data || []
}

export async function getProfile(accountId: string, itemId: string): Promise<ItemProfile | null> {
  const r = await get<ApiResult<ItemProfile | null>>(`${PREFIX}/${encodeURIComponent(accountId)}/${encodeURIComponent(itemId)}`)
  return r.data ?? null
}

export async function getProfileById(id: number): Promise<ItemProfile | null> {
  const r = await get<ApiResult<ItemProfile | null>>(`${PREFIX}/by-id/${id}`)
  return r.data ?? null
}

export async function saveProfile(p: ItemProfile): Promise<ItemProfile> {
  const r = await put<ApiResult<ItemProfile>>(PREFIX, p)
  if (!r.success) throw new Error(r.message || '保存失败')
  return r.data!
}

/** 按档案ID删除（一份档案可能关联多个商品） */
export async function deleteProfileById(id: number): Promise<void> {
  const r = await del<ApiResult<null>>(`${PREFIX}/by-id/${id}`)
  if (!r.success) throw new Error(r.message || '删除失败')
}

/** 兼容旧入口：按商品反查后删除整份档案 */
export async function deleteProfile(accountId: string, itemId: string): Promise<void> {
  const r = await del<ApiResult<null>>(`${PREFIX}/${encodeURIComponent(accountId)}/${encodeURIComponent(itemId)}`)
  if (!r.success) throw new Error(r.message || '删除失败')
}

export async function templateOptions(): Promise<Array<{ id: string; name: string }>> {
  const r = await get<ApiResult<Array<{ id: string; name: string }>>>(`${PREFIX}/templates`)
  return r.success ? (r.data || []) : []
}

/** 从商品标题识别演出信息（本地解析 + 大麦公开搜索补场馆） */
export interface ParsedShowInfo {
  artist: string
  city: string
  dates: string[]
  venue: string
  show_name: string
  show_time?: string
  source: string
  note: string
}

export async function parseTitle(title: string, online = true): Promise<ParsedShowInfo> {
  const r = await post<ApiResult<ParsedShowInfo>>(`${PREFIX}/parse-title`, { title, online })
  if (!r.success) throw new Error(r.message || '识别失败')
  return r.data!
}

export interface PermissionInfo {
  editable_user_ids: number[]
  can_edit: boolean
  users: Array<{ id: number; username: string; role: string }>
}

export async function getPermission(): Promise<PermissionInfo> {
  const r = await get<ApiResult<PermissionInfo>>(`${PREFIX}/permission`)
  return r.data!
}

export async function setPermission(userIds: number[]): Promise<void> {
  const r = await put<ApiResult<null>>(`${PREFIX}/permission`, { user_ids: userIds })
  if (!r.success) throw new Error(r.message || '保存权限失败')
}

export async function batchImportCsv(file: File): Promise<{ count: number; errors: string[] }> {
  const form = new FormData()
  form.append('file', file)
  const r = await post<ApiResult<{ count: number; errors: string[] }>>(`${PREFIX}/batch-csv`, form)
  if (!r.success) throw new Error(r.message || '导入失败')
  return r.data || { count: 0, errors: [] }
}
