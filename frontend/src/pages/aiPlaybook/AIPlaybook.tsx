/**
 * AI 规则书
 *
 * 把写死在程序里的「你是谁、怎么说话、什么不能说」全部搬到台面上：
 * 左边改设定，右边直接跟它对话，看它怎么想、怎么回。
 * 只有价格底线是锁死的——那几条删了就会乱报价，赔的是真钱。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Bot, Brain, ChevronDown, Loader2, Lock, RotateCcw, Save, Send,
  ShieldCheck, Sparkles, UserRound, X,
} from 'lucide-react'
import {
  chatWithPlaybook, getAiPlaybook, previewPlaybookPrompt, saveAiPlaybook,
  type ChatTurn, type Playbook, type PlaybookResponse, type RuleCatalog, type TicketSample,
} from '@/api/aiPlaybook'
import { getAccountDetails } from '@/api/accounts'
import { useUIStore } from '@/store/uiStore'
import { Select } from '@/components/common/Select'
import { cn } from '@/utils/cn'

const CHAT_MODE_LABELS: Record<string, string> = {
  off: 'AI 关停',
  quote_only: '只报价',
  quote_guide: '报价 + 引导下单',
  full: '全程接管聊天',
}

const PLAY_EXAMPLES = ['20号980的还有吗', '两张能连座吗', '能便宜点不', '怎么取票']
const TEACH_EXAMPLES = ['别老催客户下单，报完价就等他自己问', '语气再随意点，别像客服', '别提"亲"这种词', '客户砍价你就说少不了']

const EMPTY_TICKET: TicketSample = { date: '', face: '', price: '', where: '', level: 'yes' }

function buildDefaultPlaybook(catalog: RuleCatalog): Playbook {
  return {
    identity: catalog.defaults.identity,
    style: catalog.defaults.style,
    max_chars: catalog.defaults.max_chars,
    editable: Object.fromEntries(
      catalog.editable.map((r) => [r.key, { enabled: r.default, text: r.text }]),
    ),
    extra_rules: [],
    banned_phrases: [],
  }
}

export function AIPlaybook() {
  const { addToast: pushToast } = useUIStore()
  const addToast = (
    message: string,
    type: 'success' | 'error' | 'warning' | 'info' = 'success',
  ) => pushToast({ message, type })
  const [accounts, setAccounts] = useState<Array<{ id: string; name: string }>>([])
  const [accountId, setAccountId] = useState('')
  const [data, setData] = useState<PlaybookResponse | null>(null)
  const [playbook, setPlaybook] = useState<Playbook | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)

  const [openRule, setOpenRule] = useState<string | null>(null)
  const [extraInput, setExtraInput] = useState('')
  const [bannedInput, setBannedInput] = useState('')

  const [mode, setMode] = useState<'play' | 'teach'>('play')
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [ticket, setTicket] = useState<TicketSample>(EMPTY_TICKET)
  const [showTicket, setShowTicket] = useState(false)

  const [sections, setSections] = useState<Array<{ key: string; title: string; text: string; locked: boolean }>>([])
  const [systemPrompt, setSystemPrompt] = useState('')
  const [showPrompt, setShowPrompt] = useState(false)
  const listRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    getAccountDetails()
      .then((rows: any) => {
        const list = Array.isArray(rows) ? rows : rows?.data || []
        const mapped = list.map((a: any) => {
          const label = a.note || a.remark || a.display_name || ''
          return { id: a.id, name: label ? `${label}（${a.id}）` : a.id }
        })
        setAccounts(mapped)
        if (mapped.length) setAccountId((prev) => prev || mapped[0].id)
      })
      .catch(() => setAccounts([]))
  }, [])

  useEffect(() => {
    if (!accountId) return
    setLoading(true)
    setDirty(false)
    setTurns([])
    getAiPlaybook(accountId)
      .then((res) => {
        setData(res)
        setPlaybook(res.playbook)
      })
      .catch((err) => addToast(err?.message || '读取失败', 'error'))
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId])

  const hasTicket = useMemo(
    () => Boolean(ticket.date || ticket.face || ticket.price || ticket.where),
    [ticket],
  )

  // 设定一改就重算「它实际收到的 prompt」，不用点保存
  useEffect(() => {
    if (!accountId || !playbook || !data) return
    const timer = setTimeout(() => {
      previewPlaybookPrompt(
        accountId,
        playbook,
        data.chat_mode,
        mode === 'play' && hasTicket ? ticket : null,
      )
        .then((res) => {
          setSections(res.sections)
          setSystemPrompt(res.system_prompt)
        })
        .catch(() => undefined)
    }, 700)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId, playbook, mode, ticket, data?.chat_mode])

  useEffect(() => {
    const el = listRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [turns.length, sending])

  const patch = (p: Partial<Playbook>) => {
    setPlaybook((prev) => (prev ? { ...prev, ...p } : prev))
    setDirty(true)
  }

  const setRule = (key: string, patchRule: { enabled?: boolean; text?: string }) => {
    setPlaybook((prev) => {
      if (!prev) return prev
      const current = prev.editable[key] || { enabled: false, text: '' }
      return { ...prev, editable: { ...prev.editable, [key]: { ...current, ...patchRule } } }
    })
    setDirty(true)
  }

  const handleSave = async () => {
    if (!playbook || !accountId) return
    setSaving(true)
    try {
      const res = await saveAiPlaybook(accountId, playbook)
      if (!res.success) throw new Error(res.message || '保存失败')
      addToast(res.message || '已保存', 'success')
      setDirty(false)
      const fresh = await getAiPlaybook(accountId)
      setData(fresh)
      setPlaybook(fresh.playbook)
    } catch (err: any) {
      addToast(err?.message || '保存失败', 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleReset = () => {
    if (!data) return
    const globalPb = data.global_playbook as Playbook
    setPlaybook(
      globalPb && Object.keys(globalPb).length
        ? globalPb
        : buildDefaultPlaybook(data.catalog),
    )
    setDirty(true)
    addToast('已按总控主规则填回，保存后这个号就完全跟随总控', 'success')
  }

  const send = async () => {
    const text = input.trim()
    if (!text || !playbook || !accountId || sending) return
    const nextTurns: ChatTurn[] = [...turns, { role: 'user', content: text }]
    setTurns(nextTurns)
    setInput('')
    setSending(true)
    try {
      const res = await chatWithPlaybook(accountId, {
        mode,
        messages: nextTurns.map((t) => ({ role: t.role, content: t.content })),
        playbook,
        chat_mode: data?.chat_mode || 'quote_guide',
        ticket: mode === 'play' && hasTicket ? ticket : null,
      })
      setTurns((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: res.reply,
          reasoning: res.reasoning,
          suggested: res.suggested_playbook || null,
          warning: res.warning,
          quote: typeof res.quote_preview?.reply === 'string' ? String(res.quote_preview.reply) : '',
        },
      ])
      if (res.system_prompt) setSystemPrompt(res.system_prompt)
    } catch (err: any) {
      addToast(err?.message || 'AI 没回话', 'error')
      setTurns(turns)
    } finally {
      setSending(false)
    }
  }

  const adopt = (pb: Playbook) => {
    setPlaybook(pb)
    setDirty(true)
    addToast('已把这版设定填到左边，检查后点保存', 'success')
  }

  const switchMode = (next: 'play' | 'teach') => {
    setMode(next)
    setTurns([])
    if (next === 'teach') setShowTicket(false)
  }

  if (loading && !playbook) {
    return (
      <div className="flex h-64 items-center justify-center text-slate-400">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> 读取设定中…
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-blue-200 dark:border-blue-900/50 bg-blue-50/70 dark:bg-blue-950/20 px-3 py-2 text-xs text-blue-800 dark:text-blue-200">
        <div className="flex items-center justify-between gap-2">
          <span>
            下面看到的是「总控主规则 + 本账号微调」合成后的结果。你改的只会存成这个号不一样的那几条；{' '}
            <strong className="font-medium">一条不改，就完全跟总控一样。</strong>
          </span>
          <span className="shrink-0 rounded-full border border-blue-300 dark:border-blue-700 px-2 py-0.5 text-[11px]">
            {data?.configured ? '本账号有微调' : '完全继承总控'}
          </span>
        </div>
        <div className="mt-1">
          票面常识、行为准则这些所有账号共用的规则，请到{' '}
          <a href="/service-config/voice" className="font-semibold underline">客服配置 · ① 说话的底子</a>{' '}
          里改一次；价格底线程序锁死，谁都改不了。
        </div>
      </div>
      {/* 顶部 */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 dark:border-slate-700 dark:bg-slate-900">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900">
            <Bot className="h-5 w-5" />
          </div>
          <div>
            <div className="text-base font-semibold text-slate-900 dark:text-slate-100">AI 规则书 · 本账号微调</div>
            <div className="text-xs text-slate-500 dark:text-slate-400">
              继承总控主规则，只改这个号特别想要的不一样的地方
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-48">
            <Select
              options={accounts.map((a) => ({ value: a.id, label: a.name }))}
              value={accountId}
              onChange={setAccountId}
              placeholder="选择账号"
            />
          </div>
          <button
            onClick={handleSave}
            disabled={saving || !dirty}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition',
              dirty
                ? 'bg-blue-600 text-white hover:bg-blue-700'
                : 'bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-500',
            )}
          >
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            {dirty ? '保存设定' : '已保存'}
          </button>
        </div>
      </div>

      {data && !data.ai_ready && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-300">
          这个账号的 AI 总开关还没开。下面照样能改、能试聊，但要在账号的「AI 设置」里打开才会真正接管客户消息。
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,440px)_minmax(0,1fr)]">
        {/* 左：设定 */}
        <div className="space-y-3">
          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="mb-2 flex items-center justify-between">
              <label className="input-label mb-0">它是谁</label>
              <button onClick={handleReset} className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-600">
                <RotateCcw className="h-3 w-3" /> 跟随总控
              </button>
            </div>
            <textarea
              value={playbook?.identity || ''}
              onChange={(e) => patch({ identity: e.target.value })}
              rows={3}
              className="w-full resize-y rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm leading-6 text-slate-800 outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              placeholder="例：你是闲鱼上卖演出票的票务，自己手里有票，也在同行群里调票。"
            />
            <p className="mt-1 text-[11px] text-slate-400">
              写它是什么身份、卖什么、有没有货。不用写"你是AI助手"这种废话。
            </p>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <label className="input-label">怎么说话</label>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {(data?.catalog.style_presets || []).map((preset) => (
                <button
                  key={preset.label}
                  onClick={() => patch({ style: preset.text })}
                  className={cn(
                    'rounded-full border px-2.5 py-1 text-[11px] transition',
                    playbook?.style === preset.text
                      ? 'border-blue-500 bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-300'
                      : 'border-slate-200 text-slate-500 hover:border-slate-300 dark:border-slate-700 dark:text-slate-400',
                  )}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            <textarea
              value={playbook?.style || ''}
              onChange={(e) => patch({ style: e.target.value })}
              rows={2}
              className="w-full resize-y rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm leading-6 text-slate-800 outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              placeholder="例：说话像微信打字，口语、简短，不端着。"
            />
            <div className="mt-3 flex items-center gap-3">
              <span className="shrink-0 text-xs text-slate-500 dark:text-slate-400">每条最多</span>
              <input
                type="range"
                min={data?.catalog.limits.min_chars || 20}
                max={data?.catalog.limits.max_chars || 160}
                value={playbook?.max_chars || 40}
                onChange={(e) => patch({ max_chars: Number(e.target.value) })}
                className="h-1 flex-1 accent-blue-600"
              />
              <span className="w-12 shrink-0 text-right text-xs font-medium text-slate-700 dark:text-slate-200">
                {playbook?.max_chars || 40} 字
              </span>
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="mb-1 flex items-center gap-1.5">
              <ShieldCheck className="h-4 w-4 text-emerald-600" />
              <span className="text-sm font-medium text-slate-800 dark:text-slate-100">底线规则</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
                <Lock className="h-2.5 w-2.5" /> 锁死
              </span>
            </div>
            <p className="mb-2 text-[11px] text-slate-400">
              这几条是防止乱报价、把进价说出去的，删了会真赔钱，所以只读。
            </p>
            <ul className="space-y-1.5">
              {(data?.catalog.locked || []).map((rule, idx) => (
                <li key={rule.key} className="flex gap-2 rounded-lg bg-slate-50 px-2.5 py-2 text-[12px] leading-5 text-slate-600 dark:bg-slate-800/60 dark:text-slate-300">
                  <span className="shrink-0 font-mono text-slate-400">{idx + 1}.</span>
                  <span>{rule.text}</span>
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="mb-2 text-sm font-medium text-slate-800 dark:text-slate-100">行为准则</div>
            <p className="mb-2 text-[11px] text-slate-400">可以关掉，也可以改成你自己的说法。</p>
            <div className="space-y-1">
              {(data?.catalog.editable || []).map((rule) => {
                const state = playbook?.editable[rule.key] || { enabled: rule.default, text: rule.text }
                const open = openRule === rule.key
                return (
                  <div key={rule.key} className="rounded-lg border border-slate-100 dark:border-slate-800">
                    <div className="flex items-center gap-2 px-2.5 py-2">
                      <button
                        onClick={() => setRule(rule.key, { enabled: !state.enabled })}
                        className={cn(
                          'relative h-4 w-7 shrink-0 rounded-full transition',
                          state.enabled ? 'bg-blue-600' : 'bg-slate-200 dark:bg-slate-700',
                        )}
                        title={state.enabled ? '已启用' : '已关闭'}
                      >
                        <span
                          className={cn(
                            'absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all',
                            state.enabled ? 'left-3.5' : 'left-0.5',
                          )}
                        />
                      </button>
                      <span className={cn('flex-1 text-[13px]', state.enabled ? 'text-slate-700 dark:text-slate-200' : 'text-slate-400')}>
                        {rule.label}
                      </span>
                      <button
                        onClick={() => setOpenRule(open ? null : rule.key)}
                        className="text-[11px] text-slate-400 hover:text-blue-600"
                      >
                        {open ? '收起' : '改文字'}
                      </button>
                    </div>
                    {open && (
                      <div className="px-2.5 pb-2">
                        <textarea
                          value={state.text}
                          onChange={(e) => setRule(rule.key, { text: e.target.value })}
                          rows={2}
                          className="w-full resize-y rounded-md border border-slate-200 bg-slate-50 px-2 py-1.5 text-[12px] leading-5 text-slate-700 outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                        />
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="mb-2 text-sm font-medium text-slate-800 dark:text-slate-100">我额外交代的</div>
            <div className="flex gap-2">
              <input
                value={extraInput}
                onChange={(e) => setExtraInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    if (extraInput.trim() && playbook) {
                      patch({ extra_rules: [...playbook.extra_rules, extraInput.trim()].slice(0, 30) })
                      setExtraInput('')
                    }
                  }
                }}
                placeholder="例：客户问学生票就说可以帮查"
                className="flex-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-[13px] outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
              <button
                onClick={() => {
                  if (extraInput.trim() && playbook) {
                    patch({ extra_rules: [...playbook.extra_rules, extraInput.trim()].slice(0, 30) })
                    setExtraInput('')
                  }
                }}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs text-white dark:bg-slate-100 dark:text-slate-900"
              >
                加上
              </button>
            </div>
            <div className="mt-2 space-y-1">
              {(playbook?.extra_rules || []).map((rule, idx) => (
                <div key={`${rule}-${idx}`} className="flex items-start gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800/60">
                  <span className="flex-1 text-[12px] leading-5 text-slate-600 dark:text-slate-300">{rule}</span>
                  <button
                    onClick={() => patch({ extra_rules: (playbook?.extra_rules || []).filter((_, i) => i !== idx) })}
                    className="mt-0.5 text-slate-300 hover:text-red-500"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
              {(playbook?.extra_rules || []).length === 0 && (
                <div className="text-[11px] text-slate-400">还没有额外交代，上面输入一句按回车就加上。</div>
              )}
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900">
            <div className="mb-2 text-sm font-medium text-slate-800 dark:text-slate-100">这些词不许出现</div>
            <div className="flex flex-wrap items-center gap-1.5">
              {(playbook?.banned_phrases || []).map((word) => (
                <span key={word} className="inline-flex items-center gap-1 rounded-full bg-red-50 px-2 py-0.5 text-[11px] text-red-700 dark:bg-red-950/40 dark:text-red-300">
                  {word}
                  <button onClick={() => patch({ banned_phrases: (playbook?.banned_phrases || []).filter((w) => w !== word) })}>
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
              <input
                value={bannedInput}
                onChange={(e) => setBannedInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    const words = bannedInput.split(/[,，、\s]+/).map((w) => w.trim()).filter(Boolean)
                    if (words.length && playbook) {
                      const merged = Array.from(new Set([...(playbook.banned_phrases || []), ...words])).slice(0, 50)
                      patch({ banned_phrases: merged })
                      setBannedInput('')
                    }
                  }
                }}
                placeholder="输入后回车，如 亲"
                className="w-32 rounded-full border border-dashed border-slate-300 px-2.5 py-0.5 text-[11px] outline-none focus:border-blue-400 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"
              />
            </div>
          </section>
        </div>

        {/* 右：对话 */}
        <div className="flex flex-col rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
          <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5 dark:border-slate-800">
            <div className="flex items-center gap-1 rounded-lg bg-slate-100 p-1 dark:bg-slate-800">
              {([
                { v: 'play', t: '我当客户试它', icon: UserRound },
                { v: 'teach', t: '我教它改', icon: Sparkles },
              ] as const).map((tab) => (
                <button
                  key={tab.v}
                  onClick={() => switchMode(tab.v)}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs transition',
                    mode === tab.v
                      ? 'bg-white text-slate-900 shadow-sm dark:bg-slate-700 dark:text-slate-100'
                      : 'text-slate-500',
                  )}
                >
                  <tab.icon className="h-3.5 w-3.5" />
                  {tab.t}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2 text-[11px] text-slate-400">
              <span>{data?.model_name || '默认模型'}</span>
              <span className="text-slate-300">·</span>
              <span>{CHAT_MODE_LABELS[data?.chat_mode || ''] || '未设置档位'}</span>
              <button
                onClick={() => setShowPrompt((v) => !v)}
                className="ml-1 inline-flex items-center gap-0.5 rounded border border-slate-200 px-1.5 py-0.5 hover:text-blue-600 dark:border-slate-700"
              >
                它收到什么
                <ChevronDown className={cn('h-3 w-3 transition', showPrompt && 'rotate-180')} />
              </button>
            </div>
          </div>

          {showPrompt && (
            <div className="max-h-56 overflow-y-auto border-b border-slate-100 bg-slate-50 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/40">
              <div className="mb-1.5 text-[11px] font-medium text-slate-500 dark:text-slate-400">
                实时预览：你改的每一下都会出现在这里，这就是 AI 每轮真正看到的东西
              </div>
              <div className="space-y-1.5">
                {sections.map((section) => (
                  <div key={section.key} className="flex gap-2">
                    <span
                      className={cn(
                        'mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[10px]',
                        section.locked
                          ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300'
                          : 'bg-slate-200 text-slate-600 dark:bg-slate-700 dark:text-slate-300',
                      )}
                    >
                      {section.title}
                    </span>
                    <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-5 text-slate-600 dark:text-slate-300">
                      {section.text}
                    </pre>
                  </div>
                ))}
                {sections.length === 0 && (
                  <div className="text-[11px] text-slate-400">调整左边的设定后，这里会实时更新…</div>
                )}
              </div>
              <details className="mt-2">
                <summary className="cursor-pointer text-[10px] text-slate-400">看完整原文（含本次报价）</summary>
                <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[10px] leading-4 text-slate-500 dark:text-slate-400">
                  {systemPrompt || '—'}
                </pre>
              </details>
            </div>
          )}

          {mode === 'play' && (
            <div className="border-b border-slate-100 px-4 py-2 dark:border-slate-800">
              <button
                onClick={() => setShowTicket((v) => !v)}
                className="flex w-full items-center justify-between text-[11px] text-slate-500 dark:text-slate-400"
              >
                <span className="inline-flex items-center gap-1">
                  <span className={cn('h-1.5 w-1.5 rounded-full', hasTicket ? 'bg-emerald-500' : 'bg-slate-300')} />
                  模拟一张票的报价{hasTicket ? `：${ticket.date} ${ticket.face} ${ticket.price}元` : '（不填就当没有报价）'}
                </span>
                <ChevronDown className={cn('h-3.5 w-3.5 transition', showTicket && 'rotate-180')} />
              </button>
              {showTicket && (
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
                  <input value={ticket.date} onChange={(e) => setTicket({ ...ticket, date: e.target.value })} placeholder="日期 20号" className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
                  <input value={ticket.face} onChange={(e) => setTicket({ ...ticket, face: e.target.value })} placeholder="票面 980" className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
                  <input value={ticket.price} onChange={(e) => setTicket({ ...ticket, price: e.target.value })} placeholder="报价 1400" className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
                  <input value={ticket.where} onChange={(e) => setTicket({ ...ticket, where: e.target.value })} placeholder="位置 内场6区" className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
                  <select
                    value={ticket.level}
                    onChange={(e) => setTicket({ ...ticket, level: e.target.value as TicketSample['level'] })}
                    className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                  >
                    <option value="yes">确定有</option>
                    <option value="maybe">不确定</option>
                    <option value="near">只有相近</option>
                    <option value="no">没有</option>
                  </select>
                </div>
              )}
            </div>
          )}

          <div ref={listRef} className="min-h-[360px] flex-1 space-y-3 overflow-y-auto px-4 py-4" style={{ maxHeight: '52vh' }}>
            {turns.length === 0 && (
              <div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800/50">
                <div className="mb-1 flex items-center gap-1.5 text-[13px] font-medium text-slate-700 dark:text-slate-200">
                  {mode === 'play' ? <UserRound className="h-3.5 w-3.5" /> : <Sparkles className="h-3.5 w-3.5" />}
                  {mode === 'play' ? '你现在是客户，随便问它' : '用大白话告诉它你想怎么改'}
                </div>
                <p className="mb-2 text-[11px] leading-5 text-slate-500 dark:text-slate-400">
                  {mode === 'play'
                    ? '它会按左边的设定回你。看哪里不对，就去左边改，改完再问一遍。'
                    : '它会把你的话整理进左边的设定，你确认后再点保存。'}
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {(mode === 'play' ? PLAY_EXAMPLES : TEACH_EXAMPLES).map((ex) => (
                    <button
                      key={ex}
                      onClick={() => setInput(ex)}
                      className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600 hover:border-blue-400 hover:text-blue-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                    >
                      {ex}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {turns.map((turn, idx) =>
              turn.role === 'user' ? (
                <div key={idx} className="flex justify-end">
                  <div className="max-w-[80%] rounded-2xl rounded-br-sm bg-blue-600 px-3.5 py-2 text-[13px] leading-6 text-white">
                    {turn.content}
                  </div>
                </div>
              ) : (
                <div key={idx} className="flex flex-col items-start gap-1">
                  <div className="max-w-[85%] rounded-2xl rounded-bl-sm bg-slate-100 px-3.5 py-2 text-[13px] leading-6 text-slate-800 dark:bg-slate-800 dark:text-slate-100">
                    {turn.content}
                    {turn.warning && <div className="mt-1 text-[10px] text-amber-600">{turn.warning}</div>}
                  </div>
                  {turn.reasoning && (
                    <details className="max-w-[85%] rounded-lg border border-purple-100 bg-purple-50/60 px-2.5 py-1.5 dark:border-purple-900/40 dark:bg-purple-950/20">
                      <summary className="flex cursor-pointer items-center gap-1 text-[11px] text-purple-700 dark:text-purple-300">
                        <Brain className="h-3 w-3" /> 它心里怎么想的
                      </summary>
                      <div className="mt-1 whitespace-pre-wrap text-[11px] leading-5 text-purple-900/80 dark:text-purple-200/80">
                        {turn.reasoning}
                      </div>
                    </details>
                  )}
                  {turn.suggested && (
                    <button
                      onClick={() => adopt(turn.suggested as Playbook)}
                      className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1 text-[11px] text-blue-700 hover:bg-blue-100 dark:border-blue-900/50 dark:bg-blue-950/30 dark:text-blue-300"
                    >
                      <Sparkles className="h-3 w-3" /> 采纳这版设定
                    </button>
                  )}
                </div>
              ),
            )}

            {sending && (
              <div className="flex items-center gap-2 text-[11px] text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> 它在打字…
              </div>
            )}
          </div>

          <div className="border-t border-slate-100 p-3 dark:border-slate-800">
            <div className="flex items-end gap-2">
              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    send()
                  }
                }}
                rows={2}
                placeholder={mode === 'play' ? '假装你是客户，问一句…' : '说说你想让它怎么改…'}
                className="flex-1 resize-none rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[13px] leading-6 outline-none focus:border-blue-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
              <button
                onClick={send}
                disabled={sending || !input.trim()}
                className={cn(
                  'flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition',
                  input.trim() && !sending
                    ? 'bg-blue-600 text-white hover:bg-blue-700'
                    : 'bg-slate-100 text-slate-400 dark:bg-slate-800',
                )}
              >
                {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
              </button>
            </div>
            <div className="mt-1 flex items-center justify-between text-[10px] text-slate-400">
              <span>Enter 发送，Shift+Enter 换行 · 用的是左边当前设定（不用先保存）</span>
              {dirty && <span className="text-amber-600">设定有改动，还没保存</span>}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
