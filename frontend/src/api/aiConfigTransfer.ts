// AI 配置导出 / 导入
// 用途：本地配好 AI 后导出成文件，部署到服务器再导入恢复，配置不丢。
const PREFIX = '/api/v1/ai-config-transfer'

/** 导出全部 AI 配置为 JSON 文件（含 API Key 明文，属敏感文件） */
export const exportAiConfig = async (): Promise<{ blob: Blob; filename: string }> => {
  const token = localStorage.getItem('auth_token')
  const response = await fetch(`${PREFIX}/export`, {
    method: 'GET',
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok) {
    const text = await response.text().catch(() => '')
    throw new Error(text || '导出失败')
  }
  // 从 Content-Disposition 里取文件名，取不到就用默认名
  const disposition = response.headers.get('Content-Disposition') || ''
  const match = disposition.match(/filename="?([^";]+)"?/)
  const filename = match ? match[1] : `ai-config-${Date.now()}.json`
  return { blob: await response.blob(), filename }
}

/** 从 JSON 文件恢复 AI 配置 */
export const importAiConfig = async (file: File): Promise<{
  success: boolean
  message: string
  data?: { settings_count: number; accounts_count: number }
}> => {
  const token = localStorage.getItem('auth_token')
  const formData = new FormData()
  formData.append('file', file)
  const response = await fetch(`${PREFIX}/import`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  })
  return response.json()
}
