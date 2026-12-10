/**
 * AI 总控：一个 Key、一份总规则，所有闲鱼账号共用。
 * 账号页只留开关、介入档位、补充规则和时间段。
 */
import { useEffect, useRef, useState } from 'react'
import {
  Bot, Check, FileText, FlaskConical, KeyRound, Loader2, RotateCcw, Save, Send, ShieldAlert,
  Sparkles, Trash2, Upload, UsersRound,
} from 'lucide-react'
import {
  approvePendingConfirm, chatGlobalRules, getGlobalAI, listCookieOptions, listGlobalModels,
  listPendingConfirm, previewAIReply, rejectPendingConfirm, saveGlobalAI, syncPlaybookToAll,
  uploadGlobalRules,
  type CookieOption, type GlobalAIConfig, type PendingConfirm, type PreviewResult,
} from '@/api/aiGlobal'
import { fetchTicketTemplates, type TicketTemplateOption } from '@/api/ticketBridge'
import { itemOptions, type ItemOption } from '@/api/itemProfiles'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { useUIStore } from '@/store/uiStore'

const PROVIDERS = [
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'openai_compatible', label: 'OpenAI 兼容接口' },
  { value: 'dashscope', label: '阿里百炼' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'gemini', label: 'Gemini' },
]

const TEACH_EXAMPLES = [
  '客户问有哪些票面，就按【票务常识】里的清单说，一个不许漏、不许自己加；票面数字只是面值，千万别当价格发出去',
  '客户问价先报到手价，票面数字只是面值，千万别当价格发出去',
  '别老催客户下单，报完价就等他自己问',
]

interface Turn {
  role: 'user' | 'assistant'
  content: string
  suggested?: string
}

/** 沙盒试聊的一轮：assistant 那侧带上这次跑链路的全部细节 */
interface PreviewTurn {
  role: 'user' | 'assistant'
  content: string
  meta?: PreviewResult
}

const PREVIEW_EXAMPLES = [
  '21号的980还有吗',
  '都有什么票面',
  '预算1000以内能拿到吗',
  '太贵了，能再便宜点吗',
  '你是真人还是机器人',
]

function buildDefaultPlaybook(catalog: GlobalAIConfig['catalog']) {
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

export function AIGlobal() {
  const { addToast } = useUIStore()
  const [cfg, setCfg] = useState<GlobalAIConfig | null>(null)
  const [enabled, setEnabled] = useState(true)
  const [provider, setProvider] = useState('deepseek')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [rules, setRules] = useState('')
  const [bannedWords, setBannedWords] = useState('')
  const [defaultBanned, setDefaultBanned] = useState<string[]>([])
  const [playbook, setPlaybook] = useState<Record<string, any> | null>(null)
  const [catalog, setCatalog] = useState<GlobalAIConfig['catalog'] | null>(null)
  const [models, setModels] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [syncConfirmOpen, setSyncConfirmOpen] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [suggested, setSuggested] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const chatEndRef = useRef<HTMLDivElement>(null)

  // 固定问答：一行一条「关键词1,关键词2 => 话术」，命中即回，不调模型
  const [faqText, setFaqText] = useState('')

  // 大额/多张发前确认（默认关）
  const [confirmEnabled, setConfirmEnabled] = useState(false)
  const [confirmMinQty, setConfirmMinQty] = useState('5')
  const [confirmMinTotal, setConfirmMinTotal] = useState('5000')
  const [pendingRows, setPendingRows] = useState<PendingConfirm[]>([])

  // 沙盒试聊：你当客户，它按线上同一条链路回话，但不发给任何人
  // 从商品档案页「试聊此档案」跳过来时，URL 带 account/template/item，预填好不用手选
  const pvUrlParams = new URLSearchParams(window.location.search)
  const pvFromProfile = pvUrlParams.get('preview') === '1'
  const [pvAccounts, setPvAccounts] = useState<CookieOption[]>([])
  const [pvTemplates, setPvTemplates] = useState<TicketTemplateOption[]>([])
  const [pvItemOptions, setPvItemOptions] = useState<ItemOption[]>([])
  const [pvCases, setPvCases] = useState<Array<Record<string, any>>>([])
  const [pvAccount, setPvAccount] = useState(pvUrlParams.get('account') || '2207900297890')
  const [pvTemplateId, setPvTemplateId] = useState(pvUrlParams.get('template') || '')
  const [pvItemId, setPvItemId] = useState(pvUrlParams.get('item') || '')
  const [pvInput, setPvInput] = useState('')
  const [pvTurns, setPvTurns] = useState<PreviewTurn[]>([])
  const [pvSending, setPvSending] = useState(false)
  const pvEndRef = useRef<HTMLDivElement>(null)

  const parseFaqText = (text: string) => text.split(/\n+/).map((line) => {
    const [left, ...rest] = line.split('=>')
    if (!left || !rest.length) return null
    const keywords = left.split(/[,，、]/).map((s) => s.trim()).filter(Boolean)
    const answer = rest.join('=>').trim()
    return keywords.length && answer ? { keywords, answer } : null
  }).filter(Boolean) as Array<{ keywords: string[]; answer: string }>
  const faqToText = (rows: Array<{ keywords: string[]; answer: string }>) =>
    (rows || []).map((r) => `${(r.keywords || []).join(',')} => ${r.answer || ''}`).join('\n')

  useEffect(() => {
    getGlobalAI()
      .then((data) => {
        setCfg(data)
        setEnabled(data.enabled)
        setProvider(data.provider_type)
        setBaseUrl(data.base_url)
        setModel(data.model_name)
        setRules(data.rules)
        setBannedWords((data.banned_words || []).join('\n'))
        setFaqText(faqToText(data.faq || []))
        setPvCases(data.cases || [])
        setConfirmEnabled(!!data.confirm_high_value)
        setConfirmMinQty(String(data.confirm_min_qty ?? 5))
        setConfirmMinTotal(String(data.confirm_min_total ?? 5000))
        setDefaultBanned(data.default_banned_words || [])
        setCatalog(data.catalog)
        setPlaybook(
          data.playbook && Object.keys(data.playbook).length
            ? data.playbook
            : buildDefaultPlaybook(data.catalog),
        )
      })
      .catch((err) => addToast({ type: 'error', message: err?.message || '读取失败' }))
  }, [addToast])

  useEffect(() => {
    listPendingConfirm().then(setPendingRows).catch(() => undefined)
  }, [])

  useEffect(() => {
    listCookieOptions()
      .then((rows) => {
        setPvAccounts(rows || [])
        if (rows?.length && !rows.some((r) => r.id === pvAccount)) setPvAccount(rows[0].id)
      })
      .catch(() => undefined)
  }, [])

  // 从档案页跳进来时，直接滚到沙盒区，省得老板在长页面里找
  useEffect(() => {
    if (pvFromProfile) {
      const t = window.setTimeout(() => {
        document.getElementById('ai-sandbox')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }, 150)
      return () => window.clearTimeout(t)
    }
  }, [pvFromProfile])

  // 沙盒试聊的两个下拉：选名字就行，不用手填 ID
  useEffect(() => {
    fetchTicketTemplates().then(setPvTemplates).catch(() => setPvTemplates([]))
    itemOptions().then(setPvItemOptions).catch(() => setPvItemOptions([]))
  }, [])

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [turns])

  useEffect(() => {
    pvEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [pvTurns])

  const trySend = async (text?: string) => {
    const msg = (text ?? pvInput).trim()
    if (!msg || pvSending) return
    const history = pvTurns.map((t) => ({ role: t.role, content: t.content }))
    setPvTurns((prev) => [...prev, { role: 'user', content: msg }])
    setPvInput('')
    setPvSending(true)
    try {
      const res = await previewAIReply({
        account_id: pvAccount.trim(),
        message: msg,
        template_id: pvTemplateId.trim(),
        item_id: pvItemId.trim(),
        history: history.slice(-10),
      })
      setPvTurns((prev) => [...prev, { role: 'assistant', content: res.reply || '（它一个字没说）', meta: res }])
    } catch (err: any) {
      setPvTurns((prev) => [
        ...prev,
        { role: 'assistant', content: `没跑通：${err?.message || '未知错误'}` },
      ])
    } finally {
      setPvSending(false)
    }
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const message = await saveGlobalAI({
        enabled, provider_type: provider, base_url: baseUrl, model_name: model,
        api_key: apiKey, rules, playbook: playbook || {},
        banned_words: bannedWords.split(/[\n,，、;；]+/).map((s) => s.trim()).filter(Boolean),
        faq: parseFaqText(faqText), cases: pvCases,
        confirm_high_value: confirmEnabled,
        confirm_min_qty: Number(confirmMinQty) || 5,
        confirm_min_total: Number(confirmMinTotal) || 5000,
      })
      setApiKey('')
      const fresh = await getGlobalAI()
      setCfg(fresh)
      addToast({ type: 'success', message })
    } catch (err: any) {
      addToast({ type: 'error', message: err?.message || '保存失败' })
    } finally {
      setSaving(false)
    }
  }

  const handleSyncAll = async () => {
    setSyncing(true)
    try {
      const res = await syncPlaybookToAll()
      setSyncConfirmOpen(false)
      const failed = res.failed_count ? `，失败 ${res.failed_count} 个` : ''
      addToast({
        type: res.failed_count ? 'warning' : 'success',
        message: `已同步 ${res.followed} 个账号${failed}`,
      })
    } catch (err: any) {
      addToast({ type: 'error', message: err?.message || '同步失败' })
    } finally {
      setSyncing(false)
    }
  }

  const handleUpload = async (file?: File) => {
    if (!file) return
    setUploading(true)
    try {
      const data = await uploadGlobalRules(file)
      setRules(data.rules)
      addToast({ type: 'success', message: `已读取《${data.filename}》，点保存后全账号生效` })
    } catch (err: any) {
      addToast({ type: 'error', message: err?.message || '上传失败' })
    } finally {
      setUploading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const handleModels = async () => {
    try {
      const list = await listGlobalModels()
      setModels(list)
      addToast({ type: 'success', message: `拉到 ${list.length} 个模型` })
    } catch (err: any) {
      addToast({ type: 'error', message: err?.message || '拉取失败' })
    }
  }

  const send = async (text: string) => {
    const question = (text || input).trim()
    if (!question || sending) return
    const history: Turn[] = [...turns, { role: 'user', content: question }]
    setTurns(history)
    setInput('')
    setSuggested('')
    setSending(true)
    try {
      const res = await chatGlobalRules(
        rules,
        history.slice(-30).map((t) => ({ role: t.role, content: t.content })),
      )
      setTurns((prev) => [...prev, { role: 'assistant', content: res.reply, suggested: res.rules }])
      setSuggested(res.rules)
    } catch (err: any) {
      addToast({ type: 'error', message: err?.message || 'AI 没回话' })
    } finally {
      setSending(false)
    }
  }

  // 商品下拉优先只看当前试聊账号；该账号没商品时退回全部，避免老板面对空下拉
  const accountItems = pvItemOptions.filter((o) => o.account_id === pvAccount)
  const seenItemIds = new Set<string>()
  const itemChoices = (accountItems.length ? accountItems : pvItemOptions).filter((o) => {
    if (!o.item_id || seenItemIds.has(o.item_id)) return false
    seenItemIds.add(o.item_id)
    return true
  })
  const seenTemplateIds = new Set<string>()
  const templateChoices = pvTemplates.filter((t) => {
    if (!t._id || seenTemplateIds.has(t._id)) return false
    seenTemplateIds.add(t._id)
    return true
  })

  return (
    <div className="space-y-5 p-6 max-w-6xl mx-auto">
      <div className="rounded-xl border border-blue-200 dark:border-blue-900/50 bg-blue-50/60 dark:bg-blue-950/20 p-4">
        <div className="flex items-center gap-2 text-blue-900 dark:text-blue-200">
          <Sparkles className="w-4 h-4" />
          <h2 className="text-sm font-semibold">AI 总控 · 一个 Key，一本主规则书，所有账号共用</h2>
        </div>
        <p className="text-xs text-blue-800/80 dark:text-blue-300/80 mt-1.5 leading-relaxed">
          在这里改一次，樱花飞舞、保证有票和以后新加的账号全都跟着变。账号那边只留开关、介入档位和几个跟总控不一样的小地方，留空就完全听这本主规则书。
          Key 和规则都存在项目里，换模型、换服务器不用重新教一遍。票面数字只是面值，售价永远只认票务系统算出来的那个数。
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-2">
              <KeyRound className="w-4 h-4 text-amber-500" /> AI 连接
            </h3>
            <button
              type="button"
              onClick={() => setEnabled((v) => !v)}
              className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${enabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'}`}
              aria-label="全局 AI 开关"
            >
              <span className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${enabled ? 'translate-x-6' : 'translate-x-1'}`} />
            </button>
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-600 dark:text-slate-300">服务商</label>
            <select value={provider} onChange={(e) => setProvider(e.target.value)} className="input-ios w-full">
              {PROVIDERS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
            </select>
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-600 dark:text-slate-300">接口地址</label>
            <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className="input-ios w-full" placeholder="https://api.deepseek.com/v1" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-slate-600 dark:text-slate-300">模型</label>
              <button type="button" onClick={handleModels} className="text-xs text-blue-500 hover:text-blue-600">拉取模型列表</button>
            </div>
            <input value={model} onChange={(e) => setModel(e.target.value)} list="ai-global-models" className="input-ios w-full" placeholder="deepseek-chat" />
            <datalist id="ai-global-models">
              {models.map((m) => <option key={m} value={m} />)}
            </datalist>
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-600 dark:text-slate-300">API Key</label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              className="input-ios w-full"
              placeholder={cfg?.has_api_key ? `已配置：${cfg.api_key_masked}，留空表示不修改` : 'sk-...'}
            />
            <p className="text-[11px] text-slate-400">只在总控填这一次；留空保存不会覆盖原来的 Key。</p>
          </div>
        </section>

        <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-2">
              <FileText className="w-4 h-4 text-emerald-500" /> 补充说明（Word / 自由文本）
            </h3>
            <span className="text-[11px] text-slate-400">{cfg?.rules_filename || (rules ? '页面录入' : '还没配置')}</span>
          </div>
          <div className="flex items-center gap-2">
            <input ref={fileRef} type="file" accept=".docx" className="hidden" onChange={(e) => handleUpload(e.target.files?.[0])} />
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              disabled={uploading}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 dark:border-slate-600 px-3 py-1.5 text-xs text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700 disabled:opacity-50"
            >
              {uploading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Upload className="w-3.5 h-3.5" />}
              上传 Word 规则文档
            </button>
            <span className="text-[11px] text-slate-400">.docx，上传后内容会填到下面，确认再保存</span>
          </div>
          <textarea
            value={rules}
            onChange={(e) => setRules(e.target.value)}
            rows={12}
            className="input-ios w-full resize-y font-mono text-xs leading-relaxed"
            placeholder={'例如：\n你是一个卖演出票的闲鱼卖家，说话像微信聊天，1-2句说完。\n票面数字是面值不是售价；内场、看台、命名票这类区域或票档以【票务常识】为准。\n客户问有哪些票面就按常识列，一个不许漏、不许自己加，也绝不拿面值当价格报出去。'}
          />
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            保存全局配置
          </button>
        </section>
      </div>

      <section id="ai-redline" className="rounded-xl border border-amber-200 dark:border-amber-900/50 bg-amber-50/40 dark:bg-amber-950/20 p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-600" /> 红线词 · 说出口就要赔钱或违规
          </h3>
          <button
            type="button"
            onClick={() => setBannedWords(defaultBanned.join('\n'))}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 dark:border-slate-600 px-2.5 py-1 text-[11px] text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-700"
          >
            <RotateCcw className="w-3 h-3" /> 恢复默认词表
          </button>
        </div>
        <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
          AI 回复里只要出现下面任意一个词，这句话整句作废，直接改成票务系统算好的原话发出去。
          闲鱼规则变了就自己加、自己删，保存后<strong>下一轮对话就生效</strong>，不用重启。
          一行一个词，别写整句（最多 20 个字一个词）。
        </p>
        <textarea
          value={bannedWords}
          onChange={(e) => setBannedWords(e.target.value)}
          rows={8}
          className="input-ios w-full resize-y text-xs leading-relaxed"
          placeholder={'成本\n进价\n票源\n微信\n手机号\n身份证\n保证有票'}
        />
        <div className="flex flex-wrap gap-1.5">
          {defaultBanned.slice(0, 40).map((word) => (
            <button
              key={word}
              type="button"
              onClick={() => setBannedWords((prev) => (prev.split(/[\n,，、]+/).map((s) => s.trim()).includes(word) ? prev : (prev.trim() ? prev.trimEnd() + '\n' + word : word)))}
              className="rounded-full border border-amber-200 dark:border-amber-800 bg-white/70 dark:bg-slate-800/60 px-2 py-0.5 text-[11px] text-amber-800 dark:text-amber-300 hover:border-amber-400"
            >
              + {word}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={handleSave}
          disabled={saving}
          className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
          保存全局配置
        </button>
      </section>

      <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Bot className="w-4 h-4 text-emerald-500" />
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">主规则书 · 所有账号默认继承</h3>
          </div>
          <button
            type="button"
            onClick={() => setSyncConfirmOpen(true)}
            disabled={syncing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 dark:border-rose-800 px-3 py-1.5 text-xs font-medium text-rose-600 dark:text-rose-300 hover:bg-rose-50 dark:hover:bg-rose-950/30 disabled:opacity-50"
          >
            {syncing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <UsersRound className="w-3.5 h-3.5" />}
            同步到所有账号
          </button>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
          它是谁、怎么说话、行为准则，全在这一份定。账号那边看到的规则书只是「和这里不一样的那几条」微调，不改就完全跟你一样。
          改完记得点上面的「保存全局配置」。想让所有账号立刻丢掉微调、完全跟随这本主规则书，用右上的「同步到所有账号」。
        </p>
        {playbook && catalog ? (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="space-y-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">它是谁</label>
                <textarea rows={3} value={playbook.identity || ''}
                  onChange={(e) => setPlaybook({ ...playbook, identity: e.target.value })}
                  className="input-ios w-full resize-y text-xs leading-relaxed" />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">怎么说话</label>
                <textarea rows={3} value={playbook.style || ''}
                  onChange={(e) => setPlaybook({ ...playbook, style: e.target.value })}
                  className="input-ios w-full resize-y text-xs leading-relaxed" />
                <div className="flex flex-wrap gap-1.5">
                  {catalog.style_presets.map((preset) => (
                    <button key={preset.label} type="button"
                      onClick={() => setPlaybook({ ...playbook, style: preset.text })}
                      className="rounded-full border border-slate-200 dark:border-slate-600 px-2.5 py-1 text-[11px] text-slate-600 dark:text-slate-300 hover:border-emerald-400 dark:hover:border-emerald-600">
                      {preset.label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">每句话字数：{playbook.max_chars || 40}</label>
                <input type="range" min={catalog.limits.min_chars} max={catalog.limits.max_chars}
                  value={playbook.max_chars || 40}
                  onChange={(e) => setPlaybook({ ...playbook, max_chars: Number(e.target.value) })}
                  className="w-full" />
              </div>
            </div>
            <div className="space-y-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">行为准则（点开可改这一条的说法）</label>
                <div className="space-y-1">
                  {catalog.editable.map((rule) => {
                    const state = playbook.editable?.[rule.key] || { enabled: rule.default, text: rule.text }
                    return (
                      <details key={rule.key} className="rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1.5">
                        <summary className="flex cursor-pointer items-center gap-2 text-xs text-slate-700 dark:text-slate-200">
                          <input type="checkbox" checked={!!state.enabled}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => setPlaybook({
                              ...playbook,
                              editable: { ...playbook.editable, [rule.key]: { ...state, enabled: e.target.checked } },
                            })} />
                          {rule.label}
                        </summary>
                        <textarea rows={2} value={state.text || ''}
                          onChange={(e) => setPlaybook({
                            ...playbook,
                            editable: { ...playbook.editable, [rule.key]: { ...state, text: e.target.value } },
                          })}
                          className="input-ios mt-2 w-full resize-y text-xs" />
                      </details>
                    )
                  })}
                </div>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">额外交代（一行一条）</label>
                <textarea rows={3} value={(playbook.extra_rules || []).join('\n')}
                  onChange={(e) => setPlaybook({
                    ...playbook,
                    extra_rules: e.target.value.split('\n').map((s) => s.trim()).filter(Boolean),
                  })}
                  className="input-ios w-full resize-y text-xs leading-relaxed" />
              </div>
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-400">规则清单读取中…</p>
        )}
      </section>

      <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5">
        <div className="flex items-center gap-2 mb-1">
          <Bot className="w-4 h-4 text-violet-500" />
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">跟它聊，改补充说明</h3>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
          用大白话提要求，AI 会给出一份改好的规则。点「采纳为规则」填到上面，保存后所有账号一起生效。
        </p>
        <div className="flex flex-wrap gap-2 mb-3">
          {TEACH_EXAMPLES.map((example) => (
            <button key={example} type="button" onClick={() => send(example)} disabled={sending}
              className="rounded-full border border-slate-200 dark:border-slate-600 px-3 py-1 text-[11px] text-slate-600 dark:text-slate-300 hover:border-violet-300 dark:hover:border-violet-600 disabled:opacity-50">
              {example}
            </button>
          ))}
        </div>
        <div className="h-64 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-900/30 p-3 space-y-2">
          {turns.length === 0 && (
            <p className="text-xs text-slate-400 text-center pt-16">还没聊过。比如先告诉它你们家有哪些票面。</p>
          )}
          {turns.map((turn, idx) => (
            <div key={idx} className={`flex ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              <div className={`max-w-[85%] rounded-lg px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap ${turn.role === 'user' ? 'bg-blue-600 text-white' : 'bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700'}`}>
                {turn.content}
              </div>
            </div>
          ))}
          {sending && <div className="text-xs text-slate-400 flex items-center gap-1"><Loader2 className="w-3 h-3 animate-spin" /> AI 正在改规则…</div>}
          <div ref={chatEndRef} />
        </div>
        <div className="flex gap-2 mt-3">
          <input value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') send(input) }}
            className="input-ios flex-1" placeholder="比如：客户问有什么票面，就按【票务常识】的清单说，别自己加票档" />
          <button type="button" onClick={() => send(input)} disabled={sending || !input.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-4 py-2 text-xs font-medium text-white hover:bg-violet-700 disabled:opacity-50">
            <Send className="w-3.5 h-3.5" /> 发送
          </button>
          {suggested && (
            <button type="button" onClick={() => { setRules(suggested); addToast({ type: 'success', message: '已填到规则框，点保存后全账号生效' }) }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 dark:border-emerald-700 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-900/20">
              <Check className="w-3.5 h-3.5" /> 采纳为规则
            </button>
          )}
        </div>
      </section>

      <section className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5">
        <div className="flex items-center gap-2 mb-1">
          <ShieldAlert className="w-4 h-4 text-slate-500" />
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">大额回复人工确认（默认关）</h3>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
          打开后，回复里出现超过阈值的张数或总价时先不真发，进下面的队列，你点「发送」才出去。
          阈值只在没有改价格规则的前提下起作用。
        </p>
        <div className="flex flex-wrap items-center gap-3 mb-3 text-xs text-slate-600 dark:text-slate-300">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={confirmEnabled} onChange={(e) => setConfirmEnabled(e.target.checked)} />
            启用
          </label>
          <label className="flex items-center gap-1.5">张数 ≥
            <input value={confirmMinQty} onChange={(e) => setConfirmMinQty(e.target.value)}
              className="input-ios w-16 text-xs" inputMode="numeric" />
          </label>
          <label className="flex items-center gap-1.5">总价 ≥
            <input value={confirmMinTotal} onChange={(e) => setConfirmMinTotal(e.target.value)}
              className="input-ios w-20 text-xs" inputMode="numeric" />
          </label>
          <span className="text-[11px] text-slate-400">待确认 {pendingRows.length} 条 · 点保存全局配置生效</span>
        </div>
        {pendingRows.length > 0 && (
          <div className="space-y-2">
            {pendingRows.map((row) => (
              <div key={row.id} className="rounded-lg border border-amber-200 dark:border-amber-900/40 bg-amber-50/60 dark:bg-amber-900/10 p-2.5 text-xs">
                <div className="flex justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400 mb-1">
                  <span>账号 {row.account_id} · {row.hit_rule} · {new Date(row.created_at).toLocaleString()}</span>
                </div>
                <div className="text-slate-700 dark:text-slate-200 whitespace-pre-wrap mb-2">{row.reply_text}</div>
                <div className="flex gap-2">
                  <button type="button" onClick={async () => {
                    try { await approvePendingConfirm(row.id); addToast({ type: 'success', message: '已发送' }); setPendingRows((x) => x.filter((r) => r.id !== row.id)) }
                    catch (err: any) { addToast({ type: 'error', message: err?.message || '发送失败' }) }
                  }} className="rounded-md bg-emerald-600 px-2.5 py-1 text-[11px] text-white">发送</button>
                  <button type="button" onClick={async () => {
                    try { await rejectPendingConfirm(row.id); setPendingRows((x) => x.filter((r) => r.id !== row.id)) }
                    catch (err: any) { addToast({ type: 'error', message: err?.message || '操作失败' }) }
                  }} className="rounded-md border border-slate-300 dark:border-slate-600 px-2.5 py-1 text-[11px] text-slate-600 dark:text-slate-300">放弃</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section id="ai-faq" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40 p-5">
        <div className="flex items-center gap-2 mb-1">
          <ShieldAlert className="w-4 h-4 text-slate-500" />
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">固定问答（命中即回，不调模型）</h3>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
          一行一条：<code>关键词1,关键词2 =&gt; 回客户的话</code>。只在没有确定报价的回合生效，绝不会盖掉客户问价。
          点右上「保存全局配置」才生效。
        </p>
        <textarea value={faqText} onChange={(e) => setFaqText(e.target.value)} rows={4}
          className="input-ios w-full text-xs font-mono" placeholder={'取票,怎么取票 => 电子票，闲鱼拍下后我帮你确认，具体取票方式我帮你确认下\n真假, genuine => 正规渠道，我帮你确认下'} />
      </section>

      <section id="ai-sandbox" className="rounded-xl border border-emerald-200 dark:border-emerald-900/50 bg-white dark:bg-slate-800/40 p-5">
        <div className="flex items-center gap-2 mb-1">
          <FlaskConical className="w-4 h-4 text-emerald-600" />
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">沙盒试聊（不发消息，随便试）</h3>
          {pvFromProfile && <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-300">已从商品档案带入账号/模板/商品</span>}
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
          你打字当客户，它走的是线上同一条链路：账号设置 → 票务报价 → 拼提示词 → 模型 → 价格和红线闸门。
          区别只有一个：<b>不发给任何真人，也不写聊天记录</b>。改完规则、换完模型，先在这儿看它怎么接话。
        </p>

        <div className="grid gap-2 sm:grid-cols-3 mb-3">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600 dark:text-slate-300">试聊账号</label>
            {pvAccounts.length ? (
              <select value={pvAccount} onChange={(e) => setPvAccount(e.target.value)}
                className="input-ios w-full text-xs">
                {pvAccounts.map((a) => (
                  <option key={a.id} value={a.id}>{a.remark || '未命名'}（{a.id}）</option>
                ))}
              </select>
            ) : (
              <input value={pvAccount} onChange={(e) => setPvAccount(e.target.value)}
                className="input-ios w-full text-xs" placeholder="2207900297890" />
            )}
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600 dark:text-slate-300">票务模板（可不填，选名字即可）</label>
            <select value={pvTemplateId} onChange={(e) => setPvTemplateId(e.target.value)}
              className="input-ios w-full text-xs">
              <option value="">不填 / 自动按问题认明星</option>
              {templateChoices.map((t) => (
                <option key={t._id} value={t._id}>{t.name || t._id}</option>
              ))}
              {pvTemplateId && !templateChoices.some((t) => t._id === pvTemplateId) && (
                <option value={pvTemplateId}>{pvTemplateId}（当前值，已不在列表）</option>
              )}
            </select>
            <p className="text-[10px] text-slate-400">选模板名字，不用手填 ID；留空就按问题自动认明星。</p>
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600 dark:text-slate-300">商品（可不填，选标题即可）</label>
            <select value={pvItemId} onChange={(e) => setPvItemId(e.target.value)}
              className="input-ios w-full text-xs">
              <option value="">不填 / 自动</option>
              {itemChoices.map((o) => (
                <option key={`${o.account_id}:${o.item_id}`} value={o.item_id}>
                  {o.title || o.item_id}
                </option>
              ))}
              {pvItemId && !itemChoices.some((o) => o.item_id === pvItemId) && (
                <option value={pvItemId}>{pvItemId}（当前值，已不在列表）</option>
              )}
            </select>
            <p className="text-[10px] text-slate-400">默认只列当前试聊账号的商品；填了才带商品档案，代拍会走价目表。</p>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 mb-3">
          {PREVIEW_EXAMPLES.map((example) => (
            <button key={example} type="button" onClick={() => trySend(example)} disabled={pvSending}
              className="rounded-full border border-slate-200 dark:border-slate-600 px-3 py-1 text-[11px] text-slate-600 dark:text-slate-300 hover:border-emerald-300 dark:hover:border-emerald-600 disabled:opacity-50">
              {example}
            </button>
          ))}
        </div>

        <div className="h-80 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50/70 dark:bg-slate-900/30 p-3 space-y-3">
          {pvTurns.length === 0 && (
            <p className="text-xs text-slate-400 text-center pt-20">
              上面点一句，或者下面打字。就当你是客户，看看它会怎么回。
            </p>
          )}
          {pvTurns.map((turn, idx) => (
            <div key={idx} className={`flex ${turn.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              <div className="max-w-[85%]">
                <div className={`rounded-lg px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap ${turn.role === 'user' ? 'bg-blue-600 text-white' : 'bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700'}`}>
                  {turn.content}
                </div>
                {turn.meta && (
                  <div className="mt-1 space-y-0.5 text-[10px] leading-relaxed text-slate-500 dark:text-slate-400">
                    <div className="flex flex-wrap gap-x-2 gap-y-0.5">
                      <span className={turn.meta.guarded ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400'}>
                        {turn.meta.guarded ? '闸门：拦下 → 回退模板' : '闸门：放行'}
                      </span>
                      {turn.meta.ticket?.has_quote && (
                        <span>
                          票务：{turn.meta.ticket.level || '?'}
                          {turn.meta.ticket.template ? ` · ${turn.meta.ticket.template}` : ''}
                          {turn.meta.ticket.daipai ? ' · 代拍' : ''}
                        </span>
                      )}
                      <span>{turn.meta.model || '?'} · {turn.meta.elapsed_ms ?? 0}ms</span>
                    </div>
                    {turn.meta.reason && <div>原因：{turn.meta.reason}</div>}
                    <details>
                      <summary className="cursor-pointer select-none">看模型原话 / 意图</summary>
                      <div className="mt-1 space-y-1 whitespace-pre-wrap">
                        <div>模型原话：{turn.meta.raw || '（空）'}</div>
                        <div>识别意图：{turn.meta.intent || '（没识别出来）'}</div>
                      </div>
                    </details>
                  </div>
                )}
              </div>
            </div>
          ))}
          {pvSending && (
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <Loader2 className="w-3 h-3 animate-spin" /> 正在跑链路（报价 → 提示词 → 模型 → 闸门）…
            </div>
          )}
          <div ref={pvEndRef} />
        </div>

        <div className="flex gap-2 mt-3">
          <input value={pvInput} onChange={(e) => setPvInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') trySend() }}
            className="input-ios flex-1" placeholder="客户会怎么说？比如：24号1880的两张还有吗" />
          <button type="button" onClick={() => trySend()} disabled={pvSending || !pvInput.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-50">
            <Send className="w-3.5 h-3.5" /> 试一句
          </button>
          <button type="button" onClick={() => { setPvTurns([]); setPvInput('') }} disabled={pvSending || pvTurns.length === 0}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-600 px-3 py-2 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700/40 disabled:opacity-50">
            <Trash2 className="w-3.5 h-3.5" /> 清空
          </button>
          <button type="button" disabled={pvTurns.length < 2} onClick={() => {
            const last = pvTurns[pvTurns.length - 1]
            const prev = pvTurns[pvTurns.length - 2]
            const meta = last?.meta
            if (!meta || !prev || prev.role !== 'user') return
            setPvCases((old) => [...old, {
              question: prev.content, reply: last.content, reason: meta.reason || '',
              level: meta.ticket?.level || '', intent: meta.intent || '',
              template_id: pvTemplateId.trim(), item_id: pvItemId.trim(), at: Date.now(),
            }])
            addToast({ type: 'success', message: '已加入回归集，记得点「保存全局配置」' })
          }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 dark:border-emerald-800 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-900/20 disabled:opacity-50">
            <Check className="w-3.5 h-3.5" /> 存为回归（{pvCases.length}）
          </button>
        </div>
      </section>

      <ConfirmModal
        isOpen={syncConfirmOpen}
        title="同步到所有账号？"
        message="会清空所有账号的个性化微调，全部改为跟随总控主规则书。操作不可撤销，微调内容可提前从各账号规则书页面导出；确认继续吗？"
        confirmText="确认同步"
        cancelText="再想想"
        type="danger"
        loading={syncing}
        onConfirm={handleSyncAll}
        onCancel={() => setSyncConfirmOpen(false)}
      />
    </div>
  )
}
