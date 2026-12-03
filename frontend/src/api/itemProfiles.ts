import { get, post, put, del } from '@/utils/request'

const PREFIX = '/api/v1/item-profiles'

export interface ProfileTarget {
  account_id: string
  item_id: string
}

export interface ItemProfile {
  id?: number
  name: string
  targets: ProfileTarget[]
  account_id: string
  item_id: string
  business_type: 'paper' | 'daipai'
  template_id: string
  artist: string
  venue: string
  show_dates: string[]
  face_values: any[]
  seat_notes: string
  area_notes: string
  extra_notes: string
  price_table: PriceRow[]
  rule_answers: Record<string, any>
  enabled: boolean
}

export interface PriceRow {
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
  profile: ItemProfile | null
}

/** 档案列表项由后端 listProfiles 直接给出 */
export type ProfileListItem = ItemProfile

interface ApiResult<T> {
  success: boolean
  message?: string
  data?: T
}

export const emptyProfile = (accountId = '', itemId = ''): ItemProfile => ({
  name: '',
  targets: accountId && itemId ? [{ account_id: accountId, item_id: itemId }] : [],
  account_id: accountId,
  item_id: itemId,
  business_type: 'paper',
  template_id: '',
  artist: '',
  venue: '',
  show_dates: [],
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
