/**
 * 位置与话术规则页（/seat-rules）
 *
 * 老板抱怨「规则都写死在代码里，我没法调」，所以这里把货源口径、词表、
 * 话术模板和闸门开关全部搬到页面上改：改完点保存立即生效，不用重启后端。
 *
 * 数据来自 /api/v1/seat-rules，保存/恢复默认只有管理员能操作。
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  Info,
  MapPin,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  X,
} from 'lucide-react'
import {
  getSeatRules,
  normalizeWords,
  resetSeatRules,
  saveSeatRules,
  createDefaultSeatRules,
  REPORT_AREA_VALUES,
  SOURCE_KEYS,
  TEMPLATE_KEYS,
  VARIANT_KEYS,
  type GuardKey,
  type ReportArea,
  type SeatRules,
  type SourceKey,
  type SourceRule,
  type TemplateKey,
  type VariantKey,
} from '@/api/seatRules'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { useAuthStore } from '@/store/authStore'
import { useUIStore } from '@/store/uiStore'
import { getApiErrorMessage } from '@/utils/request'
import { cn } from '@/utils/cn'

const REPORT_AREA_OPTIONS: Array<{ value: ReportArea; label: string }> = [
  { value: 'always', label: '总是报' },
  { value: 'on_request', label: '客户问才报' },
  { value: 'never', label: '从不报' },
]

const SOURCE_META: Record<SourceKey, { title: string; tag: string; hint: string }> = {
  owned: {
    title: '自有票',
    tag: '票在自己手上',
    hint: '自有票：默认可以报区域、可以承诺排位和座位号，因为票确实在手上，说得出也做得到。',
  },
  group: {
    title: '同行票',
    tag: '同行调货',
    hint: '同行票：默认只说「XX 票面，位置随机」，客户问了区域才报，不乱承诺座位。',
  },
  daipai: {
    title: '代拍',
    tag: '代拍渠道',
    hint: '代拍：默认不报区域、不承诺位置，只说票面和价格，位置要出票后才知道。',
  },
  none: {
    title: '无报价',
    tag: '手上没票',
    hint: '无报价：不报价也不承诺，只做引导和留个意向，等有票了再回。',
  },
}

const TEMPLATE_META: Record<TemplateKey, { label: string; hint: string }> = {
  group_quote_no_area: {
    label: '同行票报价（没问区域）',
    hint: '客户没提区域时，用这句报价。',
  },
  group_quote_with_area: {
    label: '同行票报价（问了区域）',
    hint: '客户问了区域、且这一档允许报区域时用这句。',
  },
  daipai_quote: { label: '代拍报价', hint: '代拍渠道的标准报价说法。' },
  position_ask_searchable: {
    label: '客户问位置 · 能帮找',
    hint: '允许代找位置时，反问客户想要什么区域 / 第几排。',
  },
  position_ask_locked: {
    label: '客户问位置 · 挑不了',
    hint: '这一档位置锁死时，先把话说明白，别让客户误会。',
  },
  seat_rewrite: {
    label: '位置说法兜底改写',
    hint: 'AI 说了不该说的位置 / 承诺时，整句替换成这句再发出去。',
  },
}

const GUARD_META: Array<{ key: GuardKey; label: string; risk: string }> = [
  {
    key: 'price',
    label: '价格闸门',
    risk: '拦下和票务算价不一致的价格：AI 自己改了数字就不发。',
  },
  {
    key: 'seat_promise',
    label: '位置承诺闸门',
    risk: '拦下「保证有座」「一定连座」这类做不到的承诺，避免客户投诉。',
  },
  {
    key: 'area_disclosure',
    label: '区域披露闸门',
    risk: '这一档不允许报区域时，自动把区域信息抹掉再说，防止同行票露馅。',
  },
  {
    key: 'image_price',
    label: '图片价格闸门',
    risk: '客户发来的截图里带价格时，不跟着图里的价走，仍按票务报价说。',
  },
  {
    key: 'invented_day',
    label: '编造日期闸门',
    risk: '拦下 AI 自己编的日期 / 场次（比如「明天还有」），必须按实际库存说。',
  },
  {
    key: 'banned_words',
    label: '红线词闸门',
    risk: '拦下令牌词句（内部价、同行价、代拍费这类），命中就不发。',
  },
  {
    key: 'slot_conflict_clarify',
    label: '槽位冲突反问闸门',
    risk: '客户问了多个日期/票面（如「20号和21号980」）时，强制反问具体哪天哪档，'
      + '不许听成「两张」、不许问张数、不许报价；关掉即回旧行为。',
  },
  {
    key: 'face_price_breakdown',
    label: '逐档报价闸门',
    risk: '客户问「分别是多少钱」时，按上一轮票面清单逐档查价并逐档报价；'
      + 'AI 含糊回「帮你确认」就回退逐档汇总原文。',
  },
]

/** 逐档报价配置字段（这些是配置，不写死在代码里） */
const FACE_FIELD_META = {
  ask_day_reply: { label: '没说日期时的反问', hint: '客户没给日期、逐档又查不到价时，原样回这句。' },
  summary_header: { label: '汇总抬头', hint: '默认「各档售价：」；写 {day} 可自己决定日期放哪，不写就自动加「20号」前缀。' },
  price_line: { label: '每档格式', hint: '占位符：{face}=票面，{price}=票务算出来的售价。默认 {face}票面 ¥{price}。' },
  missing_suffix: { label: '没查到价的后缀', hint: '接在没价的票面后面，例如「980票面暂时没看到」。' },
} as const

const PLACEHOLDERS: Array<{ token: string; label: string }> = [
  { token: '{face}', label: '票面' },
  { token: '{price}', label: '价格' },
  { token: '{area}', label: '区域' },
  { token: '{area_note}', label: '区域说明' },
]

/**
 * 话术开头轮换的元信息。
 *
 * 之前 AI 被闸门拦下回退成票务原话时，每条都是「有的，…」，客户看着像机器人。
 * 这里每类配多套开头，同一会话自动轮换；「无」代表不带前缀直接说正文。
 */
const VARIANT_META: Record<VariantKey, { label: string; hint: string; sample: string }> = {
  quote: {
    label: '报价成功',
    hint: '有票有价时用。价格、票面、日期由系统填，这里只管开头怎么说。',
    sample: '有的，980票面1400一张，位置随机。',
  },
  none: {
    label: '没有票',
    hint: '这一档确实没票时用。别说得太硬，也别承诺「一定帮你弄到」。',
    sample: '这个暂时没有，21号980的没看到。',
  },
  ask: {
    label: '需要澄清',
    hint: '客户没说日期 / 票面，或者问位置时用。',
    sample: '这样，您大概想要什么区域？',
  },
}

/** 一次把三类变体都转成文本框内容 */
const variantsToDraft = (variants: Record<VariantKey, string[]>): Record<VariantKey, string> =>
  VARIANT_KEYS.reduce((acc, key) => {
    acc[key] = variantsToText(variants[key] || [])
    return acc
  }, {} as Record<VariantKey, string>)

const NO_PREFIX_TOKENS = ['无', '（无）', '-', '(无)']

/** 配置里的 string[] → 文本框内容：空串写成「无」，老板一眼能看懂 */
const variantsToText = (list: string[]): string =>
  (list || []).map((item) => (item ? item : '无')).join('\n')

/** 文本框内容 → string[]：一行一套，行首尾空白去掉，尾部空行不算 */
const textToVariants = (text: string): string[] => {
  const lines = String(text || '').split('\n').map((line) => line.trim())
  while (lines.length && !lines[lines.length - 1]) lines.pop()
  const result: string[] = []
  for (const line of lines) {
    const value = NO_PREFIX_TOKENS.includes(line) ? '' : line.slice(0, 40)
    if (!result.includes(value)) result.push(value)
    if (result.length >= 8) break
  }
  return result
}

/** 404 时后端可能还没重启加载新路由，给一句能看懂的话 */
const friendlyError = (reason: unknown, fallback: string): string => {
  const message = getApiErrorMessage(reason, fallback)
  if (message === 'Not Found' || message.includes('404')) {
    return '后端接口尚未生效（404），等后端服务重启后再试'
  }
  return message
}

function Switch({
  checked,
  onChange,
  disabled,
}: {
  checked: boolean
  onChange: (next: boolean) => void
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        'relative inline-flex h-5 w-10 shrink-0 items-center rounded-full transition-colors',
        checked ? 'bg-blue-500' : 'bg-gray-300 dark:bg-slate-600',
        disabled && 'opacity-50 cursor-not-allowed',
      )}
    >
      <span
        className={cn(
          'inline-block h-4 w-4 rounded-full bg-white transition-transform',
          checked ? 'translate-x-5' : 'translate-x-0.5',
        )}
      />
    </button>
  )
}

function SectionCard({
  title,
  desc,
  extra,
  children,
}: {
  title: string
  desc?: string
  extra?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="vben-card">
      <div className="vben-card-header">
        <div>
          <div className="vben-card-title">{title}</div>
          {desc && <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{desc}</p>}
        </div>
        {extra}
      </div>
      <div className="vben-card-body space-y-4">{children}</div>
    </div>
  )
}

/** 词表输入：回车添加、点 × 删除、逗号/顿号也能一次加多个 */
function WordsInput({
  words,
  onChange,
  placeholder,
  disabled,
}: {
  words: string[]
  onChange: (next: string[]) => void
  placeholder: string
  disabled?: boolean
}) {
  const [draft, setDraft] = useState('')

  const commit = () => {
    const parts = normalizeWords(draft)
    if (parts.length) {
      const next = [...words]
      for (const part of parts) {
        if (!next.includes(part)) next.push(part)
      }
      onChange(next)
    }
    setDraft('')
  }

  return (
    <div
      className={cn(
        'flex flex-wrap items-center gap-1.5 rounded-md border p-2 min-h-[46px]',
        'bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-600',
        disabled && 'opacity-60',
      )}
    >
      {words.map((word) => (
        <span
          key={word}
          className="inline-flex items-center gap-1 rounded bg-slate-100 dark:bg-slate-700 px-2 py-1 text-xs text-slate-700 dark:text-slate-200"
        >
          {word}
          {!disabled && (
            <button
              type="button"
              aria-label={`删除 ${word}`}
              onClick={() => onChange(words.filter((item) => item !== word))}
              className="text-slate-400 hover:text-rose-500"
            >
              <X className="w-3 h-3" />
            </button>
          )}
        </span>
      ))}
      {!disabled && (
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              commit()
            } else if (e.key === 'Backspace' && !draft && words.length) {
              onChange(words.slice(0, -1))
            }
          }}
          onBlur={commit}
          placeholder={placeholder}
          className="flex-1 min-w-[140px] bg-transparent text-sm px-1 py-1 outline-none placeholder:text-slate-400"
        />
      )}
      {!disabled && (
        <button
          type="button"
          onClick={commit}
          className="text-slate-400 hover:text-blue-500"
          aria-label="添加"
        >
          <Plus className="w-4 h-4" />
        </button>
      )}
    </div>
  )
}

export function SeatRulesPage() {
  const { addToast } = useUIStore()
  const { user } = useAuthStore()
  const isAdmin = Boolean(user?.is_admin)

  const [rules, setRules] = useState<SeatRules>(() => createDefaultSeatRules())
  const [savedRules, setSavedRules] = useState<SeatRules>(() => createDefaultSeatRules())
  /** 变体用文本框编辑：中途空行不该被立刻吃掉，所以单独存草稿 */
  const [variantDraft, setVariantDraft] = useState<Record<VariantKey, string>>(() =>
    variantsToDraft(createDefaultSeatRules().variants),
  )
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [confirmReset, setConfirmReset] = useState(false)
  const [fatal, setFatal] = useState('')

  useEffect(() => {
    setVariantDraft(variantsToDraft(savedRules.variants))
  }, [savedRules])

  const dirty = useMemo(
    () =>
      JSON.stringify(rules) !== JSON.stringify(savedRules) ||
      VARIANT_KEYS.some(
        (key) =>
          JSON.stringify(textToVariants(variantDraft[key] || '')) !==
          JSON.stringify(savedRules.variants[key] || []),
      ),
    [rules, savedRules, variantDraft],
  )

  const notFound = fatal.includes('404') || fatal.includes('尚未生效')

  const load = async () => {
    setLoading(true)
    try {
      const next = await getSeatRules()
      setRules(next)
      setSavedRules(next)
      setFatal('')
    } catch (reason) {
      setFatal(friendlyError(reason, '读取位置与话术规则失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const patchSource = (key: SourceKey, patch: Partial<SourceRule>) => {
    setRules((prev) => ({
      ...prev,
      sources: { ...prev.sources, [key]: { ...prev.sources[key], ...patch } },
    }))
  }

  const patchTemplate = (key: TemplateKey, value: string) => {
    setRules((prev) => ({ ...prev, templates: { ...prev.templates, [key]: value } }))
  }

  const patchGuard = (key: GuardKey, value: boolean) => {
    setRules((prev) => ({ ...prev, guards: { ...prev.guards, [key]: value } }))
  }

  /** 逐档报价配置：这些是配置，不写死在代码里 */
  const patchFace = <K extends keyof SeatRules['face_breakdown']>(
    key: K,
    value: SeatRules['face_breakdown'][K],
  ) => {
    setRules((prev) => ({
      ...prev,
      face_breakdown: { ...prev.face_breakdown, [key]: value },
    }))
  }

  /** 前端校验：报区域只能是三个合法值、模板不能空、词表去空去重 */
  const validate = (candidate: SeatRules): string => {
    for (const key of SOURCE_KEYS) {
      const area = candidate.sources[key].report_area
      if (!REPORT_AREA_VALUES.includes(area)) {
        return `「${SOURCE_META[key].title}」的报区域取值不合法，只能是 总是报 / 客户问才报 / 从不报`
      }
    }
    for (const key of TEMPLATE_KEYS) {
      if (!candidate.templates[key].trim()) {
        return `话术模板「${TEMPLATE_META[key].label}」不能为空`
      }
    }
    for (const key of VARIANT_KEYS) {
      const items = candidate.variants[key]
      if (!items || !items.length) {
        return `「${VARIANT_META[key].label}」的开头至少留一套（要直接说正文就写「无」）`
      }
    }
    for (const key of ['ask_day_reply', 'summary_header', 'price_line', 'missing_suffix'] as const) {
      if (!candidate.face_breakdown[key].trim()) {
        return `逐档报价的「${FACE_FIELD_META[key].label}」不能为空`
      }
    }
    return ''
  }

  const handleSave = async () => {
    if (!isAdmin || saving) return
    const payload: SeatRules = {
      ...rules,
      sources: SOURCE_KEYS.reduce((acc, key) => {
        acc[key] = { ...rules.sources[key], note: rules.sources[key].note.trim() }
        return acc
      }, {} as Record<SourceKey, SourceRule>),
      area_words: normalizeWords(rules.area_words),
      position_words: normalizeWords(rules.position_words),
      templates: TEMPLATE_KEYS.reduce((acc, key) => {
        acc[key] = rules.templates[key].trim()
        return acc
      }, {} as Record<TemplateKey, string>),
      variants: VARIANT_KEYS.reduce((acc, key) => {
        const parsed = textToVariants(variantDraft[key] || '')
        acc[key] = parsed.length ? parsed : [...rules.variants[key]]
        return acc
      }, {} as Record<VariantKey, string[]>),
      face_breakdown: {
        ...rules.face_breakdown,
        question_keywords: normalizeWords(rules.face_breakdown.question_keywords),
        price_keywords: normalizeWords(rules.face_breakdown.price_keywords),
        vague_words: normalizeWords(rules.face_breakdown.vague_words),
        ask_day_reply: rules.face_breakdown.ask_day_reply.trim(),
        summary_header: rules.face_breakdown.summary_header.trim(),
        price_line: rules.face_breakdown.price_line.trim(),
        missing_suffix: rules.face_breakdown.missing_suffix.trim(),
      },
    }

    const problem = validate(payload)
    if (problem) {
      addToast({ type: 'warning', message: problem })
      return
    }

    setSaving(true)
    try {
      const next = await saveSeatRules(payload)
      setRules(next)
      setSavedRules(next)
      addToast({ type: 'success', message: '规则已保存，立即生效' })
    } catch (reason) {
      addToast({ type: 'error', message: friendlyError(reason, '保存失败') })
    } finally {
      setSaving(false)
    }
  }

  const handleReset = async () => {
    if (!isAdmin || resetting) return
    setResetting(true)
    try {
      const next = await resetSeatRules()
      setRules(next)
      setSavedRules(next)
      setConfirmReset(false)
      addToast({ type: 'success', message: '已恢复默认规则' })
    } catch (reason) {
      addToast({ type: 'error', message: friendlyError(reason, '恢复默认失败') })
    } finally {
      setResetting(false)
    }
  }

  return (
    <div className="page-container space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold flex items-center gap-2">
            <MapPin className="w-5 h-5 text-emerald-500" /> 位置与话术规则
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            哪种货源能报区域、能不能承诺位置、客户问位置怎么回，全在这里调。改完点保存立即生效。
          </p>
        </div>
        <div className="flex items-center gap-2">
          {dirty && (
            <span className="text-xs px-2 py-1 rounded bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-300">
              有未保存的修改
            </span>
          )}
          <button onClick={load} disabled={loading} className="btn-ios-secondary flex items-center gap-1.5">
            <RefreshCw className={cn('w-4 h-4', loading && 'animate-spin')} /> 刷新
          </button>
        </div>
      </div>

      {loading ? (
        <div className="vben-card p-12 flex items-center justify-center">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
        </div>
      ) : fatal ? (
        <div className="vben-card p-10 text-center space-y-3">
          <AlertCircle className="w-8 h-8 text-amber-500 mx-auto" />
          <p className="text-sm text-slate-700 dark:text-slate-200">{fatal}</p>
          {notFound && (
            <p className="text-xs text-slate-400">
              接口 <code>/api/v1/seat-rules</code> 还没挂上：后端更新并重启后再回来刷新即可，其他功能不受影响。
            </p>
          )}
          <button onClick={load} className="btn-ios-primary">重试</button>
        </div>
      ) : (
        <>
          <SectionCard title="总开关" desc="关掉后所有位置规则都不生效，回到原来的默认回复。">
            <div className="flex items-start gap-3">
              <Switch checked={rules.enabled} onChange={(v) => setRules((p) => ({ ...p, enabled: v }))} disabled={!isAdmin} />
              <div className="text-sm">
                <p className="font-medium text-slate-700 dark:text-slate-200">启用位置规则</p>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  开启后，下面各档口径、词表和话术才会参与生成回复；关闭时按老逻辑原样走。
                </p>
              </div>
            </div>
          </SectionCard>

          <SectionCard
            title="货源口径"
            desc="四档货源各自能说什么：报不报区域、能不能承诺排位和座位号、要不要帮忙找位置。"
          >
            <div className="grid gap-4 xl:grid-cols-2">
              {SOURCE_KEYS.map((key) => {
                const item = rules.sources[key]
                const meta = SOURCE_META[key]
                return (
                  <div
                    key={key}
                    className="rounded-xl border border-slate-200 dark:border-slate-700 p-4 space-y-3"
                  >
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-slate-800 dark:text-slate-100">{meta.title}</span>
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-500">
                        {meta.tag}
                      </span>
                    </div>

                    <div>
                      <p className="text-xs text-slate-500 mb-1.5">报区域</p>
                      <div className="inline-flex rounded-lg bg-slate-100 dark:bg-slate-700 p-1">
                        {REPORT_AREA_OPTIONS.map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            disabled={!isAdmin}
                            onClick={() => patchSource(key, { report_area: opt.value })}
                            className={cn(
                              'px-3 py-1 text-xs rounded-md transition-colors',
                              item.report_area === opt.value
                                ? 'bg-white dark:bg-slate-800 shadow-sm font-medium text-slate-800 dark:text-slate-100'
                                : 'text-slate-500',
                              !isAdmin && 'cursor-not-allowed',
                            )}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="space-y-2">
                      {([
                        { field: 'promise_row', label: '可承诺排位' },
                        { field: 'promise_seat_no', label: '可承诺座位号' },
                        { field: 'search_position', label: '可代找位置' },
                      ] as Array<{ field: 'promise_row' | 'promise_seat_no' | 'search_position'; label: string }>).map((row) => (
                        <div key={row.field} className="flex items-center gap-2">
                          <Switch
                            checked={item[row.field]}
                            onChange={(v) => patchSource(key, { [row.field]: v })}
                            disabled={!isAdmin}
                          />
                          <span className="text-sm text-slate-600 dark:text-slate-300">{row.label}</span>
                        </div>
                      ))}
                    </div>

                    <div>
                      <p className="text-xs text-slate-500 mb-1.5">随机说明文案</p>
                      <input
                        value={item.note}
                        onChange={(e) => patchSource(key, { note: e.target.value })}
                        disabled={!isAdmin}
                        placeholder="例如：位置随机，以实际出票为准"
                        className="input-ios"
                      />
                      <p className="mt-1 text-[11px] text-slate-400">
                        报价时会自动接在后面，说明位置是怎么安排的；留空就不加这句。
                      </p>
                    </div>

                    <p className="text-xs text-slate-400 leading-relaxed">{meta.hint}</p>
                  </div>
                )
              })}
            </div>
          </SectionCard>

          <SectionCard
            title="词表"
            desc="客户说了这些词，才认为他在问区域 / 位置；没命中就按普通问价处理。"
          >
            <div className="grid gap-5 lg:grid-cols-2">
              <div>
                <label className="input-label mb-1.5">区域词</label>
                <WordsInput
                  words={rules.area_words}
                  onChange={(next) => setRules((p) => ({ ...p, area_words: next }))}
                  placeholder="输入后回车添加，可用逗号一次加多个"
                  disabled={!isAdmin}
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  比如「内场」「看台」「几区」：命中才允许走报区域的话术。
                </p>
              </div>
              <div>
                <label className="input-label mb-1.5">位置词</label>
                <WordsInput
                  words={rules.position_words}
                  onChange={(next) => setRules((p) => ({ ...p, position_words: next }))}
                  placeholder="输入后回车添加，可用逗号一次加多个"
                  disabled={!isAdmin}
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  比如「前排」「靠前」「好点」：命中才认为客户在挑位置，触发问位置的话术。
                </p>
              </div>
            </div>
          </SectionCard>

          <SectionCard
            title="话术模板"
            desc="改说法不改价格：{price} 由票务填，模板里不要手写价格数字。"
            extra={dirty ? <span className="text-xs text-amber-500">有修改还没保存</span> : undefined}
          >
            <div className="grid gap-4 lg:grid-cols-2">
              {TEMPLATE_KEYS.map((key) => {
                const meta = TEMPLATE_META[key]
                const changed = rules.templates[key] !== savedRules.templates[key]
                return (
                  <div key={key}>
                    <div className="flex items-center gap-2 mb-1">
                      <label className="input-label mb-0">{meta.label}</label>
                      {changed && (
                        <span className="text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-300">
                          未保存
                        </span>
                      )}
                    </div>
                    <textarea
                      value={rules.templates[key]}
                      onChange={(e) => patchTemplate(key, e.target.value)}
                      disabled={!isAdmin}
                      className="input-ios h-24 resize-none text-sm leading-relaxed"
                    />
                    <p className="text-[11px] text-slate-400 mt-1">{meta.hint}</p>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                      <span>可用占位符：</span>
                      {PLACEHOLDERS.map((ph) => (
                        <button
                          key={ph.token}
                          type="button"
                          disabled={!isAdmin}
                          onClick={() => patchTemplate(key, `${rules.templates[key]}${ph.token}`)}
                          className="px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-600 disabled:cursor-not-allowed"
                          title={`插入 ${ph.token}`}
                        >
                          <code>{ph.token}</code> {ph.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )
              })}
            </div>
            <div className="flex items-start gap-2 rounded-lg bg-blue-50 dark:bg-blue-500/10 border border-blue-100 dark:border-blue-500/20 px-3 py-2">
              <Info className="w-3.5 h-3.5 mt-0.5 shrink-0 text-blue-500" />
              <p className="text-[11px] leading-relaxed text-blue-700 dark:text-blue-300">
                {'{face}'} 票面、{'{price}'} 价格、{'{area}'} 区域、{'{area_note}'} 区域说明 —— 发送前由系统替换成真实值；
                没配到的档位会回退内置话术，不会没话说。
              </p>
            </div>
          </SectionCard>

          <SectionCard
            title="逐档报价"
            desc="客户问「分别是多少钱 / 加多少」时，按票面逐档查价逐档报。词表和话术都是配置，不写死在代码里。"
          >
            <div className="flex items-start gap-3">
              <Switch
                checked={rules.face_breakdown.enabled}
                onChange={(v) => patchFace('enabled', v)}
                disabled={!isAdmin}
              />
              <div className="text-sm">
                <p className="font-medium text-slate-700 dark:text-slate-200">
                  启用逐档报价
                  <span className={cn('ml-2 text-[11px] font-normal', rules.face_breakdown.enabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-slate-400')}>
                    {rules.face_breakdown.enabled ? '已开启' : '已关闭'}
                  </span>
                </p>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  关掉后回到旧路径：多票面问价由票务反问，不做逐档汇总。
                </p>
              </div>
            </div>

            <div className="grid gap-5 lg:grid-cols-2">
              <div>
                <label className="input-label mb-1.5">逐档问句词</label>
                <WordsInput
                  words={rules.face_breakdown.question_keywords}
                  onChange={(next) => patchFace('question_keywords', next)}
                  placeholder="输入后回车添加，可用逗号一次加多个"
                  disabled={!isAdmin}
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  「加多少」按老板口径就是问卖价，已默认包含；清空表示不再识别逐档问句。
                </p>
              </div>
              <div>
                <label className="input-label mb-1.5">价格问句词</label>
                <WordsInput
                  words={rules.face_breakdown.price_keywords}
                  onChange={(next) => patchFace('price_keywords', next)}
                  placeholder="输入后回车添加，可用逗号一次加多个"
                  disabled={!isAdmin}
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  和上面的问句词搭配识别；单独写「加多少」也算价格问句。
                </p>
              </div>
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <div>
                <label className="input-label mb-1.5">{FACE_FIELD_META.ask_day_reply.label}</label>
                <textarea
                  value={rules.face_breakdown.ask_day_reply}
                  onChange={(e) => patchFace('ask_day_reply', e.target.value)}
                  disabled={!isAdmin}
                  className="input-ios h-20 resize-none text-sm leading-relaxed"
                />
                <p className="text-[11px] text-slate-400 mt-1">{FACE_FIELD_META.ask_day_reply.hint}</p>
              </div>
              <div>
                <label className="input-label mb-1.5">{FACE_FIELD_META.summary_header.label}</label>
                <input
                  value={rules.face_breakdown.summary_header}
                  onChange={(e) => patchFace('summary_header', e.target.value)}
                  disabled={!isAdmin}
                  className="input-ios"
                />
                <p className="text-[11px] text-slate-400 mt-1">{FACE_FIELD_META.summary_header.hint}</p>
              </div>
              <div>
                <label className="input-label mb-1.5">{FACE_FIELD_META.price_line.label}</label>
                <input
                  value={rules.face_breakdown.price_line}
                  onChange={(e) => patchFace('price_line', e.target.value)}
                  disabled={!isAdmin}
                  className="input-ios font-mono text-xs"
                />
                <p className="text-[11px] text-slate-400 mt-1">{FACE_FIELD_META.price_line.hint}</p>
              </div>
              <div>
                <label className="input-label mb-1.5">{FACE_FIELD_META.missing_suffix.label}</label>
                <input
                  value={rules.face_breakdown.missing_suffix}
                  onChange={(e) => patchFace('missing_suffix', e.target.value)}
                  disabled={!isAdmin}
                  className="input-ios"
                />
                <p className="text-[11px] text-slate-400 mt-1">{FACE_FIELD_META.missing_suffix.hint}</p>
              </div>
              <div className="lg:col-span-2">
                <label className="input-label mb-1.5">含糊话术词</label>
                <WordsInput
                  words={rules.face_breakdown.vague_words}
                  onChange={(next) => patchFace('vague_words', next)}
                  placeholder="输入后回车添加，可用逗号一次加多个"
                  disabled={!isAdmin}
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  逐档汇总已经给出时，AI 再说这些词就回退汇总原文，不让客户拿着清单却拿不到价。
                </p>
              </div>
            </div>
            <div className="flex items-start gap-2 rounded-lg bg-blue-50 dark:bg-blue-500/10 border border-blue-100 dark:border-blue-500/20 px-3 py-2">
              <Info className="w-3.5 h-3.5 mt-0.5 shrink-0 text-blue-500" />
              <p className="text-[11px] leading-relaxed text-blue-700 dark:text-blue-300">
                这里改的每一句都会原样发给客户，价格数字仍只来自票务；页面保存后立即生效，不用重启。
              </p>
            </div>
          </SectionCard>

          <SectionCard
            title="话术开头轮换"
            desc="一行一套开头，同一客户按顺序换着说，不再每条都是「有的，…」。写「无」= 不带前缀直接说正文。"
          >
            <div className="grid gap-4 lg:grid-cols-3">
              {VARIANT_KEYS.map((key) => {
                const meta = VARIANT_META[key]
                const changed =
                  JSON.stringify(textToVariants(variantDraft[key] || '')) !==
                  JSON.stringify(savedRules.variants[key] || [])
                return (
                  <div key={key}>
                    <div className="flex items-center gap-2 mb-1">
                      <label className="input-label mb-0">{meta.label}</label>
                      {changed && (
                        <span className="text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-300">
                          未保存
                        </span>
                      )}
                    </div>
                    <textarea
                      value={variantDraft[key] || ''}
                      onChange={(e) =>
                        setVariantDraft((prev) => ({ ...prev, [key]: e.target.value }))
                      }
                      disabled={!isAdmin}
                      className="input-ios h-28 resize-none text-sm leading-relaxed"
                      placeholder={'有的，\n这个有货，\n无'}
                    />
                    <p className="text-[11px] text-slate-400 mt-1">{meta.hint}</p>
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      例：{meta.sample}
                    </p>
                  </div>
                )
              })}
            </div>
            <div className="mt-3 flex items-start gap-2 rounded-lg bg-blue-50 dark:bg-blue-500/10 border border-blue-100 dark:border-blue-500/20 px-3 py-2">
              <Info className="w-3.5 h-3.5 mt-0.5 shrink-0 text-blue-500" />
              <p className="text-[11px] leading-relaxed text-blue-700 dark:text-blue-300">
                只换开头这一小段，价格、票面、日期、区域、位置说明一律原样保留，闸门照旧校验 ——
                换句话说，改这里不会改价，也不会让 AI 乱承诺位置。
              </p>
            </div>
          </SectionCard>

          <SectionCard
            title="闸门开关"
            desc="闸门是最后一道保险：这里关掉，等于让 AI 的原话直接发给客户。"
          >
            <div className="divide-y divide-slate-100 dark:divide-slate-700">
              {GUARD_META.map((item) => {
                const enabled = rules.guards[item.key]
                const risky = !enabled && (item.key === 'price' || item.key === 'banned_words')
                return (
                  <div key={item.key} className="flex items-start gap-3 py-3 first:pt-0 last:pb-0">
                    <Switch
                      checked={enabled}
                      onChange={(v) => patchGuard(item.key, v)}
                      disabled={!isAdmin}
                    />
                    <div className="text-sm min-w-0">
                      <p className="font-medium text-slate-700 dark:text-slate-200">
                        {item.label}
                        <span className={cn('ml-2 text-[11px] font-normal', enabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-slate-400')}>
                          {enabled ? '已开启' : '已关闭'}
                        </span>
                      </p>
                      <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400 leading-relaxed">{item.risk}</p>
                      {risky && (
                        <p className="mt-1 flex items-center gap-1 text-xs font-medium text-red-600 dark:text-red-400">
                          <AlertTriangle className="w-3.5 h-3.5" />
                          关掉后 AI 改价/说禁词也会直接发给客户
                        </p>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </SectionCard>

          <div className="vben-card p-4 flex flex-wrap items-center gap-3">
            <button
              onClick={handleSave}
              disabled={!isAdmin || saving}
              className="btn-ios-primary flex items-center gap-1.5"
            >
              <Save className="w-4 h-4" />
              {saving ? '保存中…' : '保存规则'}
            </button>
            <button
              onClick={() => setConfirmReset(true)}
              disabled={!isAdmin || resetting}
              className="btn-ios-secondary flex items-center gap-1.5"
            >
              <RotateCcw className="w-4 h-4" /> 恢复默认
            </button>
            {!isAdmin && (
              <span className="text-xs text-amber-600 dark:text-amber-400 flex items-center gap-1">
                <AlertTriangle className="w-3.5 h-3.5" />
                当前账号不是管理员，只能查看，保存请联系管理员
              </span>
            )}
            <span className="text-xs text-slate-400 ml-auto">
              {dirty ? '有修改还没保存' : '保存后立即生效，无需重启'}
            </span>
          </div>
        </>
      )}

      <ConfirmModal
        isOpen={confirmReset}
        title="恢复默认规则"
        type="danger"
        confirmText="恢复默认"
        message="会把四档口径、词表、话术模板和闸门开关全部改回内置默认值，当前修改会丢失。确定继续？"
        loading={resetting}
        onConfirm={handleReset}
        onCancel={() => setConfirmReset(false)}
      />
    </div>
  )
}
