import { get, post, put, del } from '@/utils/request'

const PREFIX = '/api/v1/owned-tickets'

/**
 * 自有票库存（公共池）
 *
 * 账号和模板都不是必填：留空 = 所有账号共用这几张票。
 * 「哪个商品能卖哪几张」记在商品档案里勾选，不记在票上。
 */
export interface OwnedTicket {
  id: number
  account_id: string
  template_name: string
  day: string
  day_num: number
  tier: string
  face_value: number
  section: string
  row: string
  cost_price: number
  sale_price: number
  qty: number
  status: 'available' | 'sold'
  item_id: string
  note: string
  created_at?: string
}

export interface OwnedTicketInput {
  account_id?: string
  template_name?: string
  day: string
  tier: string
  face_value: number
  section: string
  row: string
  cost_price: number
  sale_price: number
  qty: number
  status: 'available' | 'sold'
  item_id: string
  note: string
}

/** 表格解析后的行：seat 由后端同时写入 note，提交时后端会忽略该字段。 */
export interface ImportedTicketRow extends Omit<OwnedTicketInput, 'item_id'> {
  item_id?: string
  seat: string
  day_num?: number
}

export interface ImportPreviewResult {
  rows: ImportedTicketRow[]
  warnings: string[]
}

export interface ImportCommitPayload {
  rows: ImportedTicketRow[]
  account_id: string
  template_name: string
  replace: boolean
}

export async function listOwnedTickets(accountId?: string, ids?: number[]): Promise<OwnedTicket[]> {
  const params = new URLSearchParams()
  if (accountId) params.set('account_id', accountId)
  if (ids && ids.length) params.set('ids', ids.join(','))
  const q = params.toString() ? `?${params.toString()}` : ''
  const r = await get<{ success: boolean; data: OwnedTicket[] }>(`${PREFIX}${q}`)
  return r.data || []
}

type ApiResult = { success: boolean; message?: string; data?: unknown }

export async function createOwnedTicket(input: OwnedTicketInput): Promise<ApiResult> {
  return post<ApiResult>(`${PREFIX}`, input)
}

export async function updateOwnedTicket(id: number, input: OwnedTicketInput): Promise<ApiResult> {
  return put<ApiResult>(`${PREFIX}/${id}`, input)
}

export async function deleteOwnedTicket(id: number): Promise<ApiResult> {
  return del<ApiResult>(`${PREFIX}/${id}`)
}

export async function restockOwnedTicket(id: number, qty: number): Promise<ApiResult> {
  return post<ApiResult>(`${PREFIX}/${id}/restock?qty=${qty}`, {})
}

/** 上传表格并解析预览（后端解析，前端只传文件，不写库）。 */
export async function importPreview(
  file: File, accountId: string, templateName: string
): Promise<ApiResult & { data?: ImportPreviewResult }> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('account_id', accountId)
  formData.append('template_name', templateName)
  return post<ApiResult & { data?: ImportPreviewResult }>(`${PREFIX}/import-preview`, formData)
}

/** 确认批量导入；售价按表格原值提交，不做加价。 */
export async function importCommit(payload: ImportCommitPayload): Promise<ApiResult & { imported?: number }> {
  return post<ApiResult & { imported?: number }>(`${PREFIX}/import-commit`, payload)
}
