import { get, put } from '@/utils/request'

const PREFIX = '/api/v1/quote-templates'

export type TemplateLevel = 'yes' | 'maybe' | 'no' | 'near'
export type TemplateScene =
  | 'general' | 'multi_seat' | 'single' | 'bargain' | 'delivery' | 'authentic' | 'position'

export interface QuoteTemplateItem {
  level: string
  scene: string
  content: string
  enabled: boolean
}

export interface QuoteTemplateConfig {
  mode: 'extend' | 'replace'
  items: QuoteTemplateItem[]
}

export interface QuoteTemplateResponse extends QuoteTemplateConfig {
  builtin: Record<string, Record<string, string[]>>
  levels: Array<{ value: string; label: string }>
  scenes: Array<{ value: string; label: string }>
  max_items: number
  max_content_len: number
}

type ApiResult = { success: boolean; message?: string; data?: unknown }

export async function getQuoteTemplates(accountId: string): Promise<QuoteTemplateResponse> {
  const r = await get<{ success: boolean; message?: string; data: QuoteTemplateResponse }>(
    `${PREFIX}/${encodeURIComponent(accountId)}`,
  )
  if (!r.success || !r.data) throw new Error(r.message || '读取话术模板失败')
  return r.data
}

export async function saveQuoteTemplates(
  accountId: string,
  config: QuoteTemplateConfig,
): Promise<ApiResult> {
  return put<ApiResult>(`${PREFIX}/${encodeURIComponent(accountId)}`, config)
}
