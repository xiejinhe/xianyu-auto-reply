import { get, post, put } from '@/utils/request'

const PREFIX = '/api/v1/ai-playbook'

export interface PlaybookEditable {
  enabled: boolean
  text: string
}

export interface Playbook {
  identity: string
  style: string
  max_chars: number
  editable: Record<string, PlaybookEditable>
  extra_rules: string[]
  banned_phrases: string[]
}

export interface LockedRule {
  key: string
  text: string
}

export interface EditableRule {
  key: string
  label: string
  text: string
  default: boolean
}

export interface RuleCatalog {
  locked: LockedRule[]
  editable: EditableRule[]
  style_presets: Array<{ label: string; text: string }>
  limits: {
    max_identity: number
    max_style: number
    max_extra_rules: number
    max_extra_rule_len: number
    max_banned: number
    max_banned_len: number
    min_chars: number
    max_chars: number
  }
  defaults: { identity: string; style: string; max_chars: number }
}

export interface PlaybookResponse {
  account_id: string
  nickname: string
  playbook: Playbook
  global_playbook: Playbook | Record<string, never>
  override: Record<string, any>
  configured: boolean
  catalog: RuleCatalog
  ai_ready: boolean
  model_name: string
  chat_mode: string
  global_rules: string
  account_notes: string
}

export interface PromptSection {
  key: string
  title: string
  text: string
  locked: boolean
}

export interface TicketSample {
  date: string
  face: string
  price: string
  where: string
  level: 'yes' | 'maybe' | 'near' | 'no'
}

export interface ChatTurn {
  role: 'user' | 'assistant'
  content: string
  reasoning?: string
  suggested?: Playbook | null
  warning?: string
  quote?: string
}

export interface ChatResult {
  mode: string
  reply: string
  reasoning: string
  system_prompt: string
  suggested_playbook?: Playbook | null
  quote_preview?: Record<string, unknown> | null
  warning?: string
}

type ApiResult = { success: boolean; message?: string; data?: unknown }

export async function getAiPlaybook(accountId: string): Promise<PlaybookResponse> {
  const r = await get<{ success: boolean; message?: string; data: PlaybookResponse }>(
    `${PREFIX}/${encodeURIComponent(accountId)}`,
  )
  if (!r.success || !r.data) throw new Error(r.message || '读取 AI 规则书失败')
  return r.data
}

export async function saveAiPlaybook(accountId: string, playbook: Playbook): Promise<ApiResult> {
  return put<ApiResult>(`${PREFIX}/${encodeURIComponent(accountId)}`, { playbook })
}

export async function previewPlaybookPrompt(
  accountId: string,
  playbook: Playbook,
  chatMode: string,
  ticket?: TicketSample | null,
): Promise<{ sections: PromptSection[]; system_prompt: string }> {
  const r = await post<{ success: boolean; message?: string; data: { sections: PromptSection[]; system_prompt: string } }>(
    `${PREFIX}/${encodeURIComponent(accountId)}/preview`,
    { playbook, chat_mode: chatMode, ticket: ticket || null },
  )
  if (!r.success || !r.data) throw new Error(r.message || '预览失败')
  return r.data
}

export async function chatWithPlaybook(
  accountId: string,
  payload: {
    mode: 'play' | 'teach'
    messages: Array<{ role: string; content: string }>
    playbook: Playbook
    chat_mode: string
    ticket?: TicketSample | null
  },
): Promise<ChatResult> {
  const r = await post<{ success: boolean; message?: string; data: ChatResult }>(
    `${PREFIX}/${encodeURIComponent(accountId)}/chat`,
    payload,
  )
  if (!r.success || !r.data) throw new Error(r.message || 'AI 没回话')
  return r.data
}
