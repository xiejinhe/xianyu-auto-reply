import { useCallback, useEffect, useState } from 'react'
import { RefreshCw, Search, Copy, Clock, ChevronRight, Send } from 'lucide-react'
import { useUIStore } from '@/store/uiStore'
import { get as apiGet, post as apiPost } from '@/utils/request'
import {
  simulateAsk, fetchBridgeLogs, type TicketAskResult, type BridgeLogItem,
} from '@/api/ticketBridge'

const LEVEL_META: Record<string, { cls: string; label: string }> = {
  yes: { cls: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300', label: '可直接发' },
  list: { cls: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300', label: '按票档罗列' },
  catalog: { cls: 'bg-violet-100 text-violet-700 dark:bg-violet-900/30 dark:text-violet-300', label: '票档常识' },
  maybe: { cls: 'bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300', label: '建议先确认' },
  near: { cls: 'bg-blue-100 text-blue-700 dark:bg-blue-900/30 dark:text-blue-300', label: '相近的' },
  no: { cls: 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300', label: '没搜到' },
}

const EXAMPLES = [
  '29号还有票吗？', '29号1988内场多少钱', '20号980多少钱', '都有什么票面啊', 'VIP什么价', '还有票吗',
]

interface TemplateOpt { _id: string; name: string; keyword?: string }

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return true } catch { return false }
}

const inputCls = 'w-full rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-blue-400'
const cardCls = 'rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/50'

export default function TicketBridge() {
  const { addToast } = useUIStore()
  const [question, setQuestion] = useState('')
  const [itemTitle, setItemTitle] = useState('')
  const [templates, setTemplates] = useState<TemplateOpt[]>([])
  const [templateId, setTemplateId] = useState('')
  const [result, setResult] = useState<TicketAskResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const [logs, setLogs] = useState<BridgeLogItem[]>([])
  const [logLoading, setLogLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(true)

  const [qqStatus, setQqStatus] = useState<{ enabled: boolean; userId: string; groupId: string } | null>(null)
  const [qqMsg, setQqMsg] = useState('测试：闲鱼客服机器人已连上 QQ')
  const [qqSending, setQqSending] = useState(false)

  const loadTemplates = useCallback(async () => {
    try {
      const r = await apiGet<{ ok: boolean; templates: TemplateOpt[] }>('/api/v1/ticket-bridge/templates')
      if (r?.ok) setTemplates(r.templates || [])
    } catch { /* 票务没连上也不影响手填 */ }
  }, [])

  const loadLogs = useCallback(async () => {
    setLogLoading(true)
    try {
      const r = await fetchBridgeLogs(30)
      setLogs(r.success ? (r.data || []) : [])
    } catch { setLogs([]) } finally { setLogLoading(false) }
  }, [])

  const loadQqStatus = useCallback(async () => {
    try {
      const r = await apiGet<{ success: boolean; data: { enabled: boolean; userId: string; groupId: string } }>('/api/v1/qq-notify/status')
      if (r?.success) setQqStatus(r.data)
    } catch { setQqStatus(null) }
  }, [])

  useEffect(() => { loadTemplates(); loadLogs(); loadQqStatus() }, [loadTemplates, loadLogs, loadQqStatus])

  useEffect(() => {
    if (!autoRefresh) return
    const t = window.setInterval(loadLogs, 5000)
    return () => window.clearInterval(t)
  }, [autoRefresh, loadLogs])

  const run = async () => {
    if (!question.trim()) { addToast({ type: 'warning', message: '先填客户问题' }); return }
    setLoading(true); setError(''); setResult(null)
    try {
      const r = await simulateAsk({
        question: question.trim(),
        itemTitle: itemTitle.trim() || undefined,
        templateId: templateId || undefined,
      })
      if (r.success && r.data) setResult(r.data)
      else setError(r.message || '问价失败')
    } catch (e) {
      setError(e instanceof Error ? e.message : '问价失败')
    } finally { setLoading(false) }
  }

  const doCopy = async (text: string) => {
    if (await copyText(text)) addToast({ type: 'success', message: '已复制' })
    else addToast({ type: 'error', message: '复制失败，请手动选择' })
  }

  const sendQq = async () => {
    if (!qqMsg.trim()) { addToast({ type: 'warning', message: '先填要发的内容' }); return }
    setQqSending(true)
    try {
      const r = await apiPost<{ success: boolean; message: string }>('/api/v1/qq-notify/send', { message: qqMsg.trim() })
      if (r?.success) addToast({ type: 'success', message: 'QQ 已收到' })
      else addToast({ type: 'error', message: r?.message || '发送失败' })
    } catch (e) {
      addToast({ type: 'error', message: e instanceof Error ? e.message : '发送失败' })
    } finally { setQqSending(false) }
  }

  const lv = LEVEL_META[result?.level || ''] || LEVEL_META.no

  return (
    <div className="p-6 pb-16 max-w-[1400px]">
      <h1 className="text-2xl font-semibold text-slate-900 dark:text-slate-100">闲鱼问价台</h1>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-5">
        模拟闲鱼客户问价：填问题、选商品，立刻看到系统会回什么话。
        <b className="text-slate-700 dark:text-slate-300">这里只是试算，不会真的发给任何客户。</b>
        真发给客户的话术在下面「最近记录」里（只有樱花飞舞 ↔ 保证有票的测试消息才会真发）。
        位置披露按「位置与话术规则」页的配置透传，和真发链路用的是同一份规则。
      </p>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-4">
        {/* 左：输入 */}
        <div className={`${cardCls} p-5 lg:col-span-2`}>
          <h2 className="text-base font-medium text-slate-800 dark:text-slate-200 mb-4">模拟一次问价</h2>

          <label className="block text-xs text-slate-500 dark:text-slate-400 mb-1">客户问题（原话）</label>
          <textarea
            rows={3} value={question} onChange={(e) => setQuestion(e.target.value)}
            placeholder="例如：29号1988内场多少钱" className={`${inputCls} resize-none`}
          />
          <div className="flex flex-wrap gap-1.5 mt-2">
            {EXAMPLES.map((ex) => (
              <button key={ex} onClick={() => setQuestion(ex)}
                className="text-xs px-2 py-1 rounded-md bg-slate-100 dark:bg-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-600">
                {ex}
              </button>
            ))}
          </div>

          <label className="block text-xs text-slate-500 dark:text-slate-400 mb-1 mt-4">商品标题（可选，用来认是哪个明星）</label>
          <input
            value={itemTitle} onChange={(e) => setItemTitle(e.target.value)}
            placeholder="例如：香港某明星演唱会门票" className={inputCls}
          />

          <label className="block text-xs text-slate-500 dark:text-slate-400 mb-1 mt-4">或直接指定模板（可选）</label>
          <select value={templateId} onChange={(e) => setTemplateId(e.target.value)} className={inputCls}>
            <option value="">自动识别明星（推荐）</option>
            {templates.map((t) => <option key={t._id} value={t._id}>{t.name}</option>)}
          </select>
          <p className="text-xs text-slate-400 mt-1.5">
            认不出明星且没配兜底模板时会提示失败：请在环境里配 TICKET_BRIDGE_TEMPLATE_NAME，或在这里手动选模板。
          </p>

          <button onClick={run} disabled={loading}
            className="mt-5 w-full flex items-center justify-center gap-2 rounded-lg bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white py-2.5 text-sm font-medium">
            {loading ? <RefreshCw size={16} className="animate-spin" /> : <Search size={16} />}
            {loading ? '正在查价…' : '查价并生成话术'}
          </button>
        </div>

        {/* 右：结果 */}
        <div className={`${cardCls} p-5 lg:col-span-3`}>
          <h2 className="text-base font-medium text-slate-800 dark:text-slate-200 mb-4">系统准备回客户的话</h2>
          {error && (
            <div className="rounded-lg bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 text-red-700 dark:text-red-300 px-3 py-2 text-sm mb-3">
              {error}
            </div>
          )}
          {loading && <div className="flex items-center justify-center py-16 text-slate-400 gap-2"><RefreshCw size={18} className="animate-spin" /> 正在到微信群里查价…</div>}
          {!loading && !result && !error && (
            <div className="flex items-center justify-center py-16 text-slate-400 text-sm">填好左边的问题，点「查价并生成话术」</div>
          )}
          {!loading && result && (
            <div>
              <div className="flex flex-wrap items-center gap-2 mb-3">
                <span className={`text-xs px-2 py-0.5 rounded-full ${lv.cls}`}>{lv.label}</span>
                <span className="text-xs px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-700 text-slate-600 dark:text-slate-300">模板：{result.matchedTemplate || '—'}</span>
                {result.model && result.model !== 'rule' && (
                  <span className="text-xs px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-700 text-slate-600 dark:text-slate-300">模型：{result.model}</span>
                )}
              </div>

              <div className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/40 p-4 text-sm leading-7 whitespace-pre-wrap text-slate-800 dark:text-slate-200">
                {result.reply || result.answer || '（无话术）'}
              </div>
              <button onClick={() => doCopy(result.reply || result.answer || '')}
                className="mt-3 flex items-center gap-1.5 text-sm text-blue-600 dark:text-blue-400 hover:underline">
                <Copy size={14} /> 复制这段话
              </button>

              {result.knowledge && (result.knowledge.faces.length > 0 || result.knowledge.tiers.length > 0 || result.knowledge.areas.length > 0) && (
                <div className="mt-4 rounded-lg border border-violet-200 dark:border-violet-800 bg-violet-50/60 dark:bg-violet-900/20 p-3 text-xs text-violet-800 dark:text-violet-200">
                  <b>AI 已记住的票档常识</b>（只帮它听懂客户，不当价格）：
                  {result.knowledge.faces.length > 0 && <span className="ml-2">票面 {result.knowledge.faces.join(' / ')}</span>}
                  {result.knowledge.areas.length > 0 && <span className="ml-2">区域 {result.knowledge.areas.join(' / ')}</span>}
                  {result.knowledge.tiers.length > 0 && <span className="ml-2">票档 {result.knowledge.tiers.join(' / ')}</span>}
                </div>
              )}

              {result.quote && (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-5">
                  {[
                    ['报客户', result.quote.unit], ['同行成本', result.quote.cost],
                    ['这一单赚', result.quote.profit], ['利润率', `${result.quote.marginPct}%`],
                  ].map(([k, v]) => (
                    <div key={String(k)} className="rounded-lg border border-slate-200 dark:border-slate-700 p-3">
                      <div className="text-xs text-slate-500 dark:text-slate-400">{k}</div>
                      <div className="text-lg font-semibold text-slate-900 dark:text-slate-100 mt-1">{v}</div>
                    </div>
                  ))}
                </div>
              )}

              {result.quotes && result.quotes.length > 0 && (
                <div className="mt-5">
                  <div className="text-sm font-medium text-slate-700 dark:text-slate-300 mb-2">各票档报价</div>
                  <div className="flex flex-wrap gap-2">
                    {result.quotes.map((q, i) => (
                      <span key={i} className="text-xs px-2 py-1 rounded-md bg-slate-100 dark:bg-slate-700 text-slate-700 dark:text-slate-200">
                        {q.tier}：¥{q.cost}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* QQ 通知 */}
      <div className={`${cardCls} mt-4 p-5`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-medium text-slate-800 dark:text-slate-200">QQ 成交通知</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
              买家一付款，机器人就给你发「订单已成交，去发货」。这里可以先发一条测试。
            </p>
          </div>
          <span className={`text-xs px-2 py-1 rounded-full ${qqStatus?.enabled ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300'}`}>
            {qqStatus ? (qqStatus.enabled ? '已开启 → ' + (qqStatus.groupId ? '群 ' + qqStatus.groupId : 'QQ ' + qqStatus.userId) : '未开启（去 .env 里开）') : '读取状态失败'}
          </span>
        </div>
        <div className="flex flex-col sm:flex-row gap-2 mt-4">
          <input value={qqMsg} onChange={(e) => setQqMsg(e.target.value)} className={inputCls} placeholder="要发给自己 QQ 的内容" />
          <button onClick={sendQq} disabled={qqSending}
            className="flex items-center justify-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-900 dark:bg-slate-600 dark:hover:bg-slate-500 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium whitespace-nowrap">
            <Send size={15} /> {qqSending ? '发送中…' : '发一条测试'}
          </button>
        </div>
      </div>

      {/* 最近记录 */}
      <div className={`${cardCls} mt-4`}>
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-200 dark:border-slate-700">
          <div className="flex items-center gap-2">
            <h2 className="text-base font-medium text-slate-800 dark:text-slate-200">最近问价记录</h2>
            <span className="flex items-center gap-1 text-xs text-slate-400"><Clock size={13} />每 5 秒自动刷新</span>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={() => setAutoRefresh((v) => !v)}
              className={`text-xs px-3 py-1.5 rounded-md border ${autoRefresh ? 'bg-blue-600 text-white border-blue-600' : 'border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300'}`}>
              {autoRefresh ? '自动刷新中' : '已暂停'}
            </button>
            <button onClick={loadLogs} className="flex items-center gap-1 text-xs px-3 py-1.5 rounded-md border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300">
              <RefreshCw size={13} className={logLoading ? 'animate-spin' : ''} /> 刷新
            </button>
          </div>
        </div>
        <div className="px-5 py-2">
          {!logLoading && logs.length === 0 && (
            <div className="py-12 text-center text-slate-400 text-sm">还没有票务桥处理过的消息（测试号互发后会出现在这里）</div>
          )}
          {logs.map((row) => {
            const meta = LEVEL_META[row.level || ''] || LEVEL_META.no
            return (
              <div key={row.id} className="flex items-start gap-3 py-3 border-b border-slate-100 dark:border-slate-700/60 last:border-0">
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 mb-1">
                    <span className={`text-xs px-2 py-0.5 rounded-full ${row.sent ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300'}`}>
                      {row.sent ? '已发送' : '仅记录'}
                    </span>
                    <span className={`text-xs px-2 py-0.5 rounded-full ${meta.cls}`}>{meta.label}</span>
                    {row.matchedTemplate && <span className="text-xs text-slate-500 dark:text-slate-400">{row.matchedTemplate}</span>}
                    <span className="text-xs text-slate-400">{row.createdAt}</span>
                  </div>
                  <div className="text-sm text-slate-800 dark:text-slate-200"><b>问：</b>{row.question}</div>
                  <div className="text-sm text-slate-700 dark:text-slate-300 mt-0.5 whitespace-pre-wrap"><b>答：</b>{row.answer}</div>
                  {row.itemHint && <div className="text-xs text-slate-400 mt-1 flex items-center gap-1"><ChevronRight size={12} />商品：{row.itemHint}</div>}
                </div>
                <button onClick={() => doCopy(row.answer || '')} className="p-1.5 text-slate-400 hover:text-blue-600" title="复制话术">
                  <Copy size={15} />
                </button>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
