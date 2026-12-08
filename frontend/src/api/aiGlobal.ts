import { get, post, put } from '@/utils/request'

const PREFIX = '/api/v1/ai-global'

export interface GlobalAIConfig {
  enabled: boolean
  provider_type: string
  base_url: string
  model_name: string
  api_key_masked: string
  has_api_key: boolean
  rules: string
  rules_filename: string
  playbook: Record<string, any>
  banned_words: string[]
  faq: Array<{ keywords: string[]; answer: string }>
  cases: Array<Record<string, any>>
  confirm_high_value: boolean
  confirm_min_qty: string | number
  confirm_min_total: string | number
  default_banned_words: string[]
  catalog: {
    editable: Array<{ key: string; label: string; text: string; default: boolean }>
    style_presets: Array<{ label: string; text: string }>
    limits: Record<string, number>
    defaults: { identity: string; style: string; max_chars: number }
  }
}

interface ApiResult<T> {
  success: boolean
  message?: string
  data?: T
}

export interface SyncToAllResult {
  total: number
  followed: number
  changed_count: number
  unchanged_count: number
  failed_count: number
  accounts: Array<{ id: string; name: string }>
  changed_accounts: Array<{ id: string; name: string }>
  failed: Array<{ id: string; name: string; error: string }>
}

/** 一键清空所有账号的规则书微调，全部跟随总控 */
export async function syncPlaybookToAll(): Promise<SyncToAllResult> {
  const r = await post<ApiResult<SyncToAllResult>>(`${PREFIX}/sync-to-all`, {})
  if (!r.success || !r.data) throw new Error(r.message || '同步失败')
  return r.data
}

export async function getGlobalAI(): Promise<GlobalAIConfig> {
  const r = await get<ApiResult<GlobalAIConfig>>(PREFIX)
  if (!r.success || !r.data) throw new Error(r.message || '读取全局 AI 配置失败')
  return r.data
}

export async function saveGlobalAI(payload: {
  enabled: boolean
  provider_type: string
  base_url: string
  model_name: string
  api_key: string
  rules: string
  playbook: Record<string, any>
  banned_words?: string[]
  faq?: Array<{ keywords: string[]; answer: string }>
  cases?: Array<Record<string, any>>
  confirm_high_value?: boolean
  confirm_min_qty?: number
  confirm_min_total?: number
}): Promise<string> {
  const r = await put<ApiResult<null>>(PREFIX, payload)
  if (!r.success) throw new Error(r.message || '保存失败')
  return r.message || '已保存'
}

export interface PendingConfirm {
  id: number
  account_id: string
  chat_id: string
  to_user_id: string
  reply_text: string
  hit_rule: string
  created_at: string
}

export async function listPendingConfirm(): Promise<PendingConfirm[]> {
  const r = await get<ApiResult<PendingConfirm[]>>('/api/v1/pending-confirm')
  if (!r.success) throw new Error(r.message || '读取待确认列表失败')
  return r.data || []
}

export async function approvePendingConfirm(id: number): Promise<string> {
  const r = await post<ApiResult<null>>(`/api/v1/pending-confirm/${id}/approve`, {})
  if (!r.success) throw new Error(r.message || '发送失败')
  return r.message || '已发送'
}

export async function rejectPendingConfirm(id: number): Promise<string> {
  const r = await post<ApiResult<null>>(`/api/v1/pending-confirm/${id}/reject`, {})
  if (!r.success) throw new Error(r.message || '操作失败')
  return r.message || '已放弃'
}

export interface CookieOption {
  id: string
  remark: string
  enabled: boolean
}

export async function listCookieOptions(): Promise<CookieOption[]> {
  return await get<CookieOption[]>('/api/v1/cookies/options')
}

export async function uploadGlobalRules(file: File): Promise<{ rules: string; filename: string }> {
  const form = new FormData()
  form.append('file', file)
  const r = await post<ApiResult<{ rules: string; filename: string }>>(`${PREFIX}/upload-rules`, form)
  if (!r.success || !r.data) throw new Error(r.message || '上传失败')
  return r.data
}

export async function chatGlobalRules(
  rules: string,
  messages: Array<{ role: string; content: string }>,
): Promise<{ reply: string; rules: string; system_prompt: string }> {
  const r = await post<ApiResult<{ reply: string; rules: string; system_prompt: string }>>(
    `${PREFIX}/chat`,
    { rules, messages },
  )
  if (!r.success || !r.data) throw new Error(r.message || 'AI 没回话')
  return r.data
}

export async function listGlobalModels(): Promise<string[]> {
  const r = await post<ApiResult<string[]>>(`${PREFIX}/models`, {})
  if (!r.success || !r.data) throw new Error(r.message || '拉取模型失败')
  return r.data
}

export interface PreviewResult {
  ok: boolean
  raw: string
  reply: string
  guarded: boolean
  reason: string
  model: string
  provider_type: string
  elapsed_ms: number
  intent: string
  system_prompt: string
  user_prompt: string
  error?: string
  ticket: {
    level: string
    reply: string
    template: string
    daipai: boolean
    has_quote: boolean
  }
}

/** 沙盒试聊：走真实 AI 链路，但结果不发送、不落库 */
export async function previewAIReply(payload: {
  account_id: string
  message: string
  template_id?: string
  item_id?: string
  history?: Array<{ role: string; content: string }>
  chat_mode?: string
}): Promise<PreviewResult> {
  const r = await post<ApiResult<PreviewResult>>(`${PREFIX}/preview`, payload)
  if (!r.success || !r.data) throw new Error(r.message || '试聊失败')
  return r.data
}
