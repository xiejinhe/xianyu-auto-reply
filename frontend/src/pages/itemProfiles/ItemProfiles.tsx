/**
 * 商品档案页：给 AI 看的商品事实与代拍价目表。
 *
 * 一份档案可关联多个 (账号, 商品)：比如「汪苏泷代拍」填一份价目表，
 * 勾选两个账号上的商品即可，两处报价完全一致。
 * 纸质票走微信群实时行情；代拍走本页价目表，不查群。
 */
import { useState, useEffect, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  RefreshCw, Plus, Trash2, Save, Upload, Shield, Eye, X, FileDown, BookOpen,
  Link2, Check, Search, Sparkles, Package, CheckCircle2, Ticket,
} from 'lucide-react'
import {
  listProfiles, itemOptions, getProfileById, saveProfile, deleteProfileById,
  templateOptions, getPermission, setPermission, batchImportCsv, normalizeFaceValues, displayFaceValues, displaySessions, parseTitle,
  emptyProfile, type ItemProfile, type ItemOption, type ProfileTarget,
  type PriceRow, type PermissionInfo, type FaceValue, type ShowSession,
} from '@/api/itemProfiles'
import { useUIStore } from '@/store/uiStore'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { getApiErrorMessage } from '@/utils/request'
import { expandDateRanges } from '@/utils/dateRanges'
import { listOwnedTickets, type OwnedTicket } from '@/api/ownedTickets'

const ROUNDS = ['一开', '二开', '三开']
const SEATS = ['单机', '二连', '三连', '四连']
/** 报价来源：自有票命中优先于群票；owned_only 不绑模板、不查群 */
const QUOTE_ROUTES: Array<{ value: 'auto' | 'group_only' | 'owned_only'; label: string; desc: string }> = [
  { value: 'auto', label: '自有票优先 → 群票', desc: '自有票命中报 sale_price，没命中再按模板查群' },
  { value: 'group_only', label: '仅群票', desc: '只按绑定的模板查群，不读自有票' },
  { value: 'owned_only', label: '仅自有票', desc: '只按商品精确匹配自有票，不查群、不用绑模板' },
]
/** 区域候选；代拍绝大多数按内场/看台定价，VIP/SVIP 这类少数情况也能填 */
const AREAS = ['内场', '看台', 'VIP', 'SVIP']

/** 后端可能补 ticket_name；这里只做展示兼容，不改 API 定义 */
type NamedOwnedTicket = OwnedTicket & { ticket_name?: string }
/** 票名优先级：票的备注名 > 当前档案艺人；都没有时由调用方显示「未命名票」 */
const ownedTicketName = (t: NamedOwnedTicket, artist: string) =>
  String(t.ticket_name || t.template_name || '').trim() || String(artist || '').trim()
const isOwnedTicketSelectable = (t: OwnedTicket) => t.status !== 'sold' && (t.qty || 0) > 0

/** 统一卡片外壳，跟 AIGlobal 等页面一致 */
function Card({ title, icon, extra, children, tone = 'default' }: {
  title?: string
  icon?: React.ReactNode
  extra?: React.ReactNode
  children: React.ReactNode
  tone?: 'default' | 'blue' | 'amber'
}) {
  const toneCls = tone === 'blue'
    ? 'border-blue-200 dark:border-blue-900/50 bg-blue-50/60 dark:bg-blue-950/20'
    : tone === 'amber'
      ? 'border-amber-200 dark:border-amber-900/50 bg-amber-50/50 dark:bg-amber-950/20'
      : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800/40'
  return (
    <section className={`rounded-xl border ${toneCls} p-5 space-y-3`}>
      {(title || extra) && (
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-2">
            {icon}{title}
          </h3>
          {extra}
        </div>
      )}
      {children}
    </section>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <label className="text-xs font-medium text-slate-600 dark:text-slate-300">{label}</label>
      {children}
      {hint && <p className="text-[11px] text-slate-400">{hint}</p>}
    </div>
  )
}

function RuleField({ label, value, placeholder, onChange }: {
  label: string; value?: string; placeholder?: string; onChange: (v: string) => void
}) {
  return (
    <div className="space-y-1.5">
      <label className="text-xs font-medium text-slate-600 dark:text-slate-300">{label}</label>
      <textarea value={value || ''} onChange={e => onChange(e.target.value)} placeholder={placeholder} rows={2}
        className="input-ios w-full resize-y text-xs leading-relaxed" />
    </div>
  )
}

function TypeCard({ active, onClick, title, desc, icon }: {
  active: boolean; onClick: () => void; title: string; desc: string; icon: React.ReactNode
}) {
  return (
    <button type="button" onClick={onClick}
      className={`flex-1 text-left rounded-lg border p-3 transition-all ${
        active
          ? 'border-blue-400 dark:border-blue-500 bg-blue-50/70 dark:bg-blue-900/20 shadow-sm'
          : 'border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600'
      }`}>
      <div className="flex items-center gap-2 text-sm font-medium text-slate-800 dark:text-slate-100">
        {icon}{title}
        {active && <CheckCircle2 className="w-4 h-4 text-blue-500 ml-auto" />}
      </div>
      <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1.5">{desc}</div>
    </button>
  )
}

export function ItemProfiles() {
  const { addToast } = useUIStore()
  const navigate = useNavigate()
  const [loading, setLoading] = useState(true)
  const [profiles, setProfiles] = useState<ItemProfile[]>([])
  const [options, setOptions] = useState<ItemOption[]>([])
  const [templates, setTemplates] = useState<Array<{ id: string; name: string }>>([])
  // 自有票公共池：这里只勾「这个商品能卖哪几张」，票本身在「自有票库存」页维护
  const [ownedTickets, setOwnedTickets] = useState<OwnedTicket[]>([])
  // 自有票勾选区搜索：只影响展示与「全选」，不碰已勾的 owned_ticket_ids
  const [ownedSearch, setOwnedSearch] = useState('')
  const [search, setSearch] = useState('')
  const [filterType, setFilterType] = useState<'all' | 'paper' | 'daipai'>('all')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [form, setForm] = useState<ItemProfile>(emptyProfile())
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ItemProfile | null>(null)
  const [permission, setPermInfo] = useState<PermissionInfo | null>(null)
  const [permOpen, setPermOpen] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [previewText, setPreviewText] = useState('')
  const [pickerOpen, setPickerOpen] = useState(false)
  // 批量录入：按区域一次录多个票面 / 一次粘贴多行价目表
  const [bulkFaceOpen, setBulkFaceOpen] = useState(false)
  const [bulkFaceArea, setBulkFaceArea] = useState('内场')
  const [bulkFaceText, setBulkFaceText] = useState('')
  const [bulkPriceOpen, setBulkPriceOpen] = useState(false)
  const [bulkPriceText, setBulkPriceText] = useState('')
  const [bulkRound, setBulkRound] = useState('一开')
  const [bulkSeat, setBulkSeat] = useState('单机')
  // 批量粘贴价目表时，本批归属的演出场次（可留空=默认/普通场）
  const [bulkSession, setBulkSession] = useState('')
  const [parsing, setParsing] = useState(false)
  const [showDatesText, setShowDatesText] = useState('')

  const optionMap = useMemo(() => {
    const m = new Map<string, ItemOption>()
    options.forEach(o => m.set(`${o.account_id}|${o.item_id}`, o))
    return m
  }, [options])

  const load = async () => {
    setLoading(true)
    try {
      const [profs, opts, tpls, perm, owned] = await Promise.all([
        listProfiles(), itemOptions(), templateOptions().catch(() => []),
        getPermission().catch(() => null), listOwnedTickets().catch(() => [] as OwnedTicket[]),
      ])
      setProfiles(profs)
      setOptions(opts)
      setTemplates(tpls)
      setPermInfo(perm)
      setOwnedTickets(Array.isArray(owned) ? owned : [])
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '操作失败') })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  // 档案加载 / 标题识别 / 保存回写时同步输入框原文；用户正在输入的原文不受影响
  useEffect(() => {
    const joined = (form.show_dates || []).join(', ')
    if (expandDateRanges(showDatesText).join('|') !== joined) setShowDatesText(joined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form.show_dates])

  const filtered = profiles.filter(p => {
    const kw = search.trim().toLowerCase()
    const titles = p.targets.map(t => optionMap.get(`${t.account_id}|${t.item_id}`)?.title || t.item_id).join(' ')
    const okKw = !kw || (p.name || '').toLowerCase().includes(kw) ||
      (p.artist || '').toLowerCase().includes(kw) || titles.toLowerCase().includes(kw)
    const okType = filterType === 'all' || p.business_type === filterType
    return okKw && okType
  })

  const openProfile = async (id: number) => {
    setSelectedId(id)
    const p = await getProfileById(id).catch(() => null)
    if (p) {
      setForm({
        ...p,
        face_values: normalizeFaceValues(p.face_values),
        show_sessions: displaySessions((p as any).show_sessions),
        price_table: (p.price_table || []).map(r => ({ ...r, session: r.session || '' })),
      })
      setDirty(false)
    }
  }

  const newProfile = () => {
    setSelectedId(-1) // -1 = 新建未保存
    setForm(emptyProfile())
    setDirty(false)
    setPickerOpen(true)
  }

  const update = <K extends keyof ItemProfile>(key: K, value: ItemProfile[K]) => {
    setForm(prev => ({ ...prev, [key]: value }))
    setDirty(true)
  }

  /** 把粘贴的日期串展开并写回表单；输入框保留原文，下面用胶囊展示规范化结果 */
  const normalizeDates = () => {
    const next = expandDateRanges(showDatesText)
    update('show_dates', next)
    setShowDatesText(next.join(', '))
  }

  /** 模板ID新字段是真相源，同时镜像旧字段给老链路/老客户端兜底 */
  const setTicketTemplate = (value: string) => {
    setForm(prev => ({ ...prev, ticket_template_id: value, template_id: value }))
    setDirty(true)
  }

  /** 勾选/取消「这个商品能卖哪张自有票」。票本身不绑账号，只在这里勾。 */
  const toggleOwnedTicket = (id: number) => {
    const cur = form.owned_ticket_ids || []
    const next = cur.includes(id) ? cur.filter(x => x !== id) : [...cur, id]
    update('owned_ticket_ids', next)
  }

  const handleTargets = (targets: ProfileTarget[]) => {
    const first = targets[0] || { account_id: '', item_id: '' }
    setForm(prev => ({
      ...prev,
      targets,
      account_id: first.account_id,
      item_id: first.item_id,
      name: prev.name || (targets.length === 1
        ? (optionMap.get(`${first.account_id}|${first.item_id}`)?.title || '') : ''),
    }))
    setDirty(true)
    setPickerOpen(false)
  }

  const handleSave = async () => {
    if (!form.targets.length) {
      addToast({ type: 'error', message: '请先勾选至少一个商品' })
      setPickerOpen(true)
      return
    }
    setSaving(true)
    try {
      const saved = await saveProfile(form)
      setForm(saved)
      setSelectedId(saved.id ?? -1)
      setDirty(false)
      addToast({ type: 'success', message: `档案已保存（关联 ${saved.targets.length} 个商品）` })
      await load()
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '操作失败') })
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget?.id) return
    try {
      await deleteProfileById(deleteTarget.id)
      setSelectedId(null)
      setForm(emptyProfile())
      setDeleteTarget(null)
      addToast({ type: 'success', message: '已删除档案' })
      await load()
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '操作失败') })
    }
  }

  const handleCsv = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const res = await batchImportCsv(file)
      addToast({ type: 'success', message: `已导入 ${res.count} 个商品${res.errors.length ? `，${res.errors.length} 行有误` : ''}` })
      await load()
    } catch (err) {
      addToast({ type: 'error', message: getApiErrorMessage(err, '操作失败') })
    } finally {
      e.target.value = ''
    }
  }

  // 带这份档案的账号/模板/商品跳到沙盒试聊，避免老板手动选错模板测不到群票价
  const tryChatThisProfile = () => {
    const target = form.targets?.[0]
    const accountId = target?.account_id || form.account_id || ''
    const templateId = form.ticket_template_id || form.template_id || ''
    const itemId = target?.item_id || form.item_id || ''
    const qs = new URLSearchParams({ preview: '1' })
    if (accountId) qs.set('account', accountId)
    if (templateId) qs.set('template', templateId)
    if (itemId) qs.set('item', itemId)
    navigate(`/ai-global?${qs.toString()}`)
  }

  const showPreview = () => {
    const lines: string[] = []
    lines.push('【这个商品的事实】')
    if (form.artist) lines.push(`艺人或演出：${form.artist}`)
    if (form.venue) lines.push(`场馆：${form.venue}`)
    if (form.show_dates.length) lines.push(`演出日期：${form.show_dates.join('、')}`)
    if (form.face_values.length) {
      const v = normalizeFaceValues(form.face_values)
        .map(f => f.area ? `${f.value}(${f.area})` : f.value)
      lines.push(`票面与票档（资料库，用来判断客户说的数字属于哪片区域）：${v.join('、')}`)
    }
    if (form.seat_notes) lines.push(`座位说明：${form.seat_notes}`)
    if (form.area_notes) lines.push(`区域说明：${form.area_notes}`)
    if (form.extra_notes) lines.push(`补充：${form.extra_notes}`)
    if (form.business_type === 'daipai') {
      const sessions = displaySessions(form.show_sessions)
      if (sessions.length) {
        lines.push('', '【演出场次（客户说名称/别名/日期都归到这一场）】')
        sessions.forEach(s => {
          const tokens = [s.name, ...(s.aliases || []), ...(s.dates || [])].filter(Boolean)
          lines.push(`${tokens.join(' / ')}`)
        })
      }
      lines.push('', '【代拍价目表】')
      form.price_table.forEach(r => {
        const label = [r.session, r.area, r.face, r.round, r.seat_type].filter(Boolean).join(' ')
        lines.push(`${label}：${r.min === r.max ? r.max : `${r.min}~${r.max}`}`)
      })
      lines.push('', '【代拍规则答案】')
      Object.values(form.rule_answers).forEach(v => { if (v) lines.push(String(v)) })
    }
    setPreviewText(lines.join('\n'))
    setPreviewOpen(true)
  }

  const addPriceRow = () => {
    update('price_table', [...form.price_table, { session: '', area: '内场', face: '', round: '一开', seat_type: '单机', min: 0, max: 0 }])
  }

  // 演出场次：名称 + 别名 + 日期（客户说跨年 / 12-31 / 一月一号都能命中同一场）
  const sessionNames = useMemo(
    () => (form.show_sessions || []).map(s => s.name).filter(Boolean),
    [form.show_sessions],
  )
  const updateSession = (i: number, key: keyof ShowSession, value: string | string[]) => {
    const next = [...(form.show_sessions || [])]
    next[i] = { ...next[i], [key]: value } as ShowSession
    update('show_sessions', next)
  }
  const updateSessionList = (i: number, key: 'aliases' | 'dates', text: string) => {
    updateSession(i, key, text.split(/[,，、\s]+/).map(s => s.trim()).filter(Boolean))
  }
  const addSession = () => {
    update('show_sessions', [...(form.show_sessions || []), { name: '', aliases: [], dates: [] }])
  }
  const removeSession = (i: number) => {
    update('show_sessions', (form.show_sessions || []).filter((_, idx) => idx !== i))
  }
  const updatePriceRow = (i: number, key: keyof PriceRow, value: any) => {
    update('price_table', form.price_table.map((r, idx) => idx === i ? { ...r, [key]: value } : r))
  }
  const removePriceRow = (i: number) => {
    update('price_table', form.price_table.filter((_, idx) => idx !== i))
  }

  // 票面资料库：值 + 区域，AI 靠它把客户说的「980」翻译成「看台」
  const updateFaceRow = (i: number, key: keyof FaceValue, value: string) => {
    const next = displayFaceValues(form.face_values)
      .map((f, idx) => idx === i ? { ...f, [key]: value } : f)
    update('face_values', next)
  }
  const addFaceRow = () => {
    update('face_values', [...displayFaceValues(form.face_values), { value: '', area: '' }])
  }
  const removeFaceRow = (i: number) => {
    update('face_values', displayFaceValues(form.face_values).filter((_, idx) => idx !== i))
  }

  /** 从商品标题识别艺人/城市/日期/场馆，带进表单（只填还空着的字段，不覆盖手填内容） */
  const autoFillFromTitle = async (fillAll = false) => {
    const titles = form.targets
      .map(t => optionMap.get(`${t.account_id}|${t.item_id}`)?.title || '')
      .filter(Boolean)
    const title = titles[0]
    if (!title) {
      addToast({ type: 'error', message: '这个档案还没关联商品，没有标题可识别' })
      return
    }
    setParsing(true)
    try {
      const info = await parseTitle(title, true)
      const patch: Partial<ItemProfile> = {}
      if (fillAll || !form.artist) patch.artist = info.artist
      if (fillAll || !form.venue) patch.venue = info.venue
      if (fillAll || !form.show_dates.length) patch.show_dates = info.dates
      if (!Object.keys(patch).length) {
        addToast({ type: 'success', message: `识别完成，但字段已有内容。点「覆盖识别」可强制替换。${info.note || ''}` })
        return
      }
      setForm(prev => ({ ...prev, ...patch } as ItemProfile))
      setDirty(true)
      addToast({
        type: info.note ? 'error' : 'success',
        message: `已从标题识别：${[info.artist, info.city, info.venue, info.dates.join('/')].filter(Boolean).join(' · ') || '没识别到内容'}${info.note ? `（${info.note}）` : ''}`,
      })
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '识别失败') })
    } finally {
      setParsing(false)
    }
  }

  /** 批量票面：一个区域下可一次写多个票面（980 1280 1680） */
  const addBulkFaces = () => {
    const vals = bulkFaceText.split(/[,，、\s\n]+/).map(s => s.trim()).filter(Boolean)
    if (!vals.length || !bulkFaceArea.trim()) return
    const next = [...displayFaceValues(form.face_values), ...vals.map(v => ({ value: v, area: bulkFaceArea.trim() }))]
    update('face_values', next)
    setBulkFaceText('')
    addToast({ type: 'success', message: `已添加 ${vals.length} 个票面到「${bulkFaceArea.trim()}」` })
  }

  /**
   * 批量价目表：每行「区域 票面 下限 上限」，一行就是一档价。
   * 同一区域里 980/1280 一个价就写在同一行：票面格填「980 1280」或「980/1280」，不拆行。
   * 想给不同票面不同价，就自己多写一行。票面留空写「内场 - 200 300」，表示按区域定价。
   */
  const addBulkPrices = () => {
    const rows: PriceRow[] = []
    for (const line of bulkPriceText.split(/\n+/)) {
      // 行尾的说明文字（— / ← / # 之后的）不参与解析，方便直接从 placeholder 改
      const clean = line.split(/[—←#]/)[0].trim()
      const parts = clean.split(/[\t,，\s]+/).filter(Boolean)
      if (parts.length < 3) continue
      const num = (s: string) => Number(String(s).replace(/[^\d.]/g, '')) || 0
      let area = '', face = '', lo = 0, hi = 0
      if (parts.length === 3) {
        // 区域 下限 上限（无票面）
        area = parts[0]; lo = num(parts[1]); hi = num(parts[2])
      } else {
        // 区域 [票面...] 下限 上限；多个票面并排写在同一格（空格/斜杠都行），不拆行
        area = parts[0]
        lo = num(parts[parts.length - 2])
        hi = num(parts[parts.length - 1])
        const faceToken = parts.slice(1, parts.length - 2).join(' ').replace(/[\/、|]+/g, ' ').trim()
        face = faceToken && faceToken !== '-' && faceToken !== '无' ? faceToken : ''
      }
      if (!area || !lo || !hi) continue
      rows.push({ session: bulkSession.trim(), area, face, round: bulkRound, seat_type: bulkSeat, min: lo, max: hi })
    }
    if (!rows.length) {
      addToast({ type: 'error', message: '没解析出有效行。格式：区域 票面 下限 上限，如「内场 980/1280 200 300」' })
      return
    }
    update('price_table', [...form.price_table, ...rows])
    setBulkPriceText('')
    addToast({ type: 'success', message: `已批量添加 ${rows.length} 行价目表` })
  }

  const togglePerm = async (userId: number) => {
    if (!permission) return
    const ids = permission.editable_user_ids.includes(userId)
      ? permission.editable_user_ids.filter(x => x !== userId)
      : [...permission.editable_user_ids, userId]
    try {
      await setPermission(ids)
      setPermInfo({ ...permission, editable_user_ids: ids })
      addToast({ type: 'success', message: '权限名单已保存' })
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '操作失败') })
    }
  }

  const isDaipai = form.business_type === 'daipai'
  const linkedCount = profiles.reduce((n, p) => n + p.targets.length, 0)

  // 自有票勾选区：搜索只筛展示和全选范围，不清空任何已勾 ID
  const ownedKw = ownedSearch.trim().toLowerCase()
  const visibleOwnedTickets = ownedTickets.filter(t => {
    if (!ownedKw) return true
    const haystack = [
      ownedTicketName(t as NamedOwnedTicket, form.artist),
      t.tier,
      t.face_value ? String(t.face_value) : '',
      t.day,
      t.section,
    ].join(' ').toLowerCase()
    return haystack.includes(ownedKw)
  })
  const selectableVisibleTickets = visibleOwnedTickets.filter(isOwnedTicketSelectable)
  const allVisibleSelected = selectableVisibleTickets.length > 0 &&
    selectableVisibleTickets.every(t => (form.owned_ticket_ids || []).includes(t.id))
  // 半选态：筛出的票只勾了一部分（全勾由 checked 显示，不显示半选）
  const someVisibleSelected = !allVisibleSelected &&
    selectableVisibleTickets.some(t => (form.owned_ticket_ids || []).includes(t.id))
  // 全选 / 一键取消：只作用于当前筛出的可勾选票，不动搜索范围外已勾的票
  const selectAllVisibleTickets = () => {
    const cur = form.owned_ticket_ids || []
    const ids = selectableVisibleTickets.map(t => t.id)
    if (allVisibleSelected) {
      const remove = new Set(ids)
      update('owned_ticket_ids', cur.filter(id => !remove.has(id)))
    } else {
      update('owned_ticket_ids', [...new Set([...cur, ...ids])])
    }
  }

  return (
    <div className="space-y-5 p-6 max-w-[1400px] mx-auto">
      {/* 页头 */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100 flex items-center gap-2">
            <BookOpen className="w-5 h-5 text-blue-500" /> 商品档案
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
            共 {profiles.length} 份档案，覆盖 {linkedCount} 个商品。一份档案可勾选多个账号的商品共用，只给 AI 看，不影响闲鱼展示。
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button className="btn-ios-primary btn-sm" onClick={newProfile}><Plus className="w-3.5 h-3.5" /> 新建档案</button>
          <button className="btn-ios-secondary btn-sm" onClick={() => setPermOpen(true)}><Shield className="w-3.5 h-3.5" /> 编辑权限</button>
          <label className="btn-ios-secondary btn-sm cursor-pointer">
            <Upload className="w-3.5 h-3.5" /> 批量导入 CSV
            <input type="file" accept=".csv" onChange={handleCsv} className="hidden" />
          </label>
          <a href="/api/v1/item-profiles/csv-template" download className="btn-ios-secondary btn-sm no-underline">
            <FileDown className="w-3.5 h-3.5" /> 模板
          </a>
          <button className="btn-ios-ghost btn-sm" onClick={load}><RefreshCw className="w-3.5 h-3.5" /> 刷新</button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-5 items-start">
        {/* 左：档案列表卡片 */}
        <Card title="档案列表" icon={<Package className="w-4 h-4 text-blue-500" />}
          extra={<span className="text-[11px] text-slate-400">{filtered.length} 份</span>}>
          <input value={search} onChange={e => setSearch(e.target.value)}
            placeholder="搜档案名 / 艺人 / 关联商品"
            className="input-ios w-full text-xs" />
          <div className="flex gap-1.5">
            {(['all', 'paper', 'daipai'] as const).map(t => (
              <button key={t} type="button" onClick={() => setFilterType(t)}
                className={`flex-1 text-[11px] py-1.5 rounded-md border transition-colors ${
                  filterType === t
                    ? 'bg-blue-500 text-white border-blue-500'
                    : 'border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:border-slate-300'
                }`}>
                {t === 'all' ? '全部' : t === 'paper' ? '纸质票' : '代拍'}
              </button>
            ))}
          </div>
          <div className="space-y-1.5 max-h-[560px] overflow-y-auto">
            {loading && <div className="text-xs text-slate-400 py-8 text-center">加载中…</div>}
            {!loading && filtered.length === 0 && (
              <div className="text-xs text-slate-400 py-10 text-center leading-relaxed">
                还没有档案<br />点上方「新建档案」开始
              </div>
            )}
            {filtered.map(p => {
              const active = selectedId === p.id
              const daipai = p.business_type === 'daipai'
              return (
                <button key={p.id} type="button" onClick={() => openProfile(p.id!)}
                  className={`w-full text-left rounded-lg border p-3 transition-all ${
                    active
                      ? 'border-blue-400 dark:border-blue-500 bg-blue-50/70 dark:bg-blue-900/20'
                      : 'border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600 hover:bg-slate-50 dark:hover:bg-slate-700/30'
                  }`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium text-slate-800 dark:text-slate-100 truncate">
                      {p.name || p.artist || '未命名档案'}
                    </span>
                    <span className={`shrink-0 text-[10px] px-2 py-0.5 rounded-full ${
                      daipai
                        ? 'bg-amber-100 dark:bg-amber-900/30 text-amber-700 dark:text-amber-400'
                        : 'bg-blue-100 dark:bg-blue-900/30 text-blue-700 dark:text-blue-400'
                    }`}>{daipai ? '代拍' : '纸质票'}</span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400 mt-1.5">
                    <Link2 className="w-3 h-3" /> 关联 {p.targets.length} 个商品
                  </div>
                </button>
              )
            })}
          </div>
        </Card>

        {/* 右：配置表单卡片 */}
        {selectedId === null ? (
          <Card>
            <div className="py-20 text-center text-slate-400">
              <BookOpen className="w-12 h-12 mx-auto mb-4 opacity-30" />
              <div className="text-sm">从左边选一份档案，或点「新建档案」</div>
              <div className="text-[11px] mt-2">档案只给 AI 看，不会影响商品在闲鱼上的展示</div>
            </div>
          </Card>
        ) : (
          <div className="space-y-5">
            {/* 档案标题卡 */}
            <Card tone="blue" extra={
              <div className="flex items-center gap-2">
                <button className="btn-ios-primary btn-sm" onClick={tryChatThisProfile} title="带上这份档案的账号/模板/商品去沙盒试聊（不发消息）"><Sparkles className="w-3.5 h-3.5" /> 试聊此档案</button>
                <button className="btn-ios-secondary btn-sm" onClick={showPreview}><Eye className="w-3.5 h-3.5" /> 看 AI 收到什么</button>
                {form.id && <button className="btn-ios-danger btn-sm" onClick={() => setDeleteTarget(form)}><Trash2 className="w-3.5 h-3.5" /> 删除</button>}
              </div>
            }>
              <input value={form.name} onChange={e => update('name', e.target.value)}
                placeholder="档案名称，如：汪苏泷代拍"
                className="text-lg font-semibold text-slate-900 dark:text-slate-100 bg-transparent border-none outline-none w-full placeholder:text-slate-400" />
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                关联 {form.targets.length} 个商品 · 改一份，所有勾选的商品都生效
              </p>
            </Card>

            {/* 关联商品 */}
            <Card title="关联商品" icon={<Link2 className="w-4 h-4 text-blue-500" />}
              extra={<button className="btn-ios-secondary btn-sm" onClick={() => setPickerOpen(true)}>
                <Link2 className="w-3.5 h-3.5" /> {form.targets.length ? '修改勾选' : '勾选商品'}
              </button>}>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">可多选，同一份档案共用规则；一个商品只能属于一份档案。</p>
              <div className="flex flex-wrap gap-2">
                {form.targets.map(t => {
                  const o = optionMap.get(`${t.account_id}|${t.item_id}`)
                  return (
                    <span key={`${t.account_id}|${t.item_id}`}
                      className="inline-flex items-center gap-2 text-xs px-2.5 py-1.5 rounded-full bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
                      <span className="max-w-[220px] truncate">{o?.title || t.item_id}</span>
                      <span className="text-blue-400 dark:text-blue-500 text-[10px]">({o?.account_name || t.account_id})</span>
                      <button type="button" onClick={() => handleTargets(form.targets.filter(x => x !== t))}
                        className="hover:text-red-500" title="移除"><X className="w-3 h-3" /></button>
                    </span>
                  )
                })}
                {!form.targets.length && <span className="text-xs text-red-500">尚未勾选商品，点右上角「勾选商品」</span>}
              </div>
            </Card>

            {/* 业务类型 */}
            <Card title="业务类型" icon={<Sparkles className="w-4 h-4 text-violet-500" />}>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <TypeCard active={!isDaipai} onClick={() => update('business_type', 'paper')}
                  icon={<Package className="w-4 h-4 text-blue-500" />}
                  title="纸质票 · 查群" desc="价格来自微信群实时行情，继续走票务系统" />
                <TypeCard active={isDaipai} onClick={() => update('business_type', 'daipai')}
                  icon={<Sparkles className="w-4 h-4 text-amber-500" />}
                  title="代拍 · 自带价" desc="价格来自下方价目表，不查群、不查票务" />
              </div>
            </Card>

            {/* 基础事实 */}
            <Card title="基础事实" icon={<BookOpen className="w-4 h-4 text-blue-500" />}
              extra={
                <div className="flex items-center gap-2">
                  <button type="button" className="btn-ios-secondary btn-sm" disabled={parsing}
                    onClick={() => autoFillFromTitle(false)}>
                    <Sparkles className="w-3.5 h-3.5" /> {parsing ? '识别中…' : '从标题识别'}
                  </button>
                  <button type="button" className="btn-ios-ghost btn-sm" disabled={parsing}
                    onClick={() => autoFillFromTitle(true)} title="用识别结果覆盖已填内容">
                    覆盖识别
                  </button>
                </div>
              }>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                「从标题识别」只填空着的字段；识别不到场馆时可手动补。识别结果来自标题 + 大麦公开搜索，仅供参考，报价前请核对。
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Field label="艺人 / 演出名">
                  <input className="input-ios w-full text-xs" value={form.artist} onChange={e => update('artist', e.target.value)} placeholder="如 边伯贤" />
                </Field>
                <Field label="场馆">
                  <input className="input-ios w-full text-xs" value={form.venue} onChange={e => update('venue', e.target.value)} placeholder="如 亚洲博览馆" />
                </Field>
              </div>
              <Field label="演出日期" hint="支持 2026-12-18~21、23~26、31、01-02~05；输入后点「整理日期」展开">
                <div className="space-y-2">
                  <div className="flex gap-2">
                    <input className="input-ios w-full text-xs" value={showDatesText}
                      onChange={e => setShowDatesText(e.target.value)} onBlur={normalizeDates}
                      placeholder="2026-12-18~21、23~26、01-02~05" />
                    <button type="button" className="btn-ios-secondary btn-sm whitespace-nowrap"
                      onClick={normalizeDates}>整理日期</button>
                  </div>
                  {!!form.show_dates.length && (
                    <div className="flex flex-wrap gap-1.5">
                      {form.show_dates.map((d, i) => (
                        <span key={`${d}-${i}`}
                          className="text-[10px] px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
                          {d}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </Field>
              <Field label="票面 / 票档（资料库）"
                hint="告诉 AI 客户说的「980」是内场还是看台。这里不定价，只是帮 AI 听懂；按区域定价时可以不填。">
                <div className="space-y-2">
                  {displayFaceValues(form.face_values).map((f, i) => (
                    <div key={i} className="grid grid-cols-[1fr_1fr_32px] gap-2 items-center">
                      <input className="input-ios w-full text-xs" value={f.value}
                        onChange={e => updateFaceRow(i, 'value', e.target.value)}
                        placeholder="980 或 VIP" />
                      <input className="input-ios w-full text-xs" list="item-profile-area-options" value={f.area}
                        onChange={e => updateFaceRow(i, 'area', e.target.value)}
                        placeholder="内场 / 看台" />
                      <button type="button" className="btn-ios-ghost btn-sm !px-1.5" onClick={() => removeFaceRow(i)} title="删除">
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))}
                  {!displayFaceValues(form.face_values).length && (
                    <p className="text-[11px] text-slate-400">还没有票面。不填也能跑，但客户只报数字时 AI 会反问是哪个区域。</p>
                  )}

                  {/* 批量录入：按区域一次录多个票面 */}
                  <div className="rounded-lg border border-slate-200 dark:border-slate-700 p-2.5 space-y-2">
                    <button type="button" className="flex items-center gap-1 text-[11px] text-blue-600 dark:text-blue-400"
                      onClick={() => setBulkFaceOpen(v => !v)}>
                      <Sparkles className="w-3.5 h-3.5" /> {bulkFaceOpen ? '收起批量录入' : '批量录入（一个区域多个票面）'}
                    </button>
                    {bulkFaceOpen && (
                      <>
                        <div className="grid grid-cols-[0.8fr_2fr_auto] gap-2 items-end">
                          <div>
                            <label className="text-[10px] text-slate-400">区域</label>
                            <input className="input-ios w-full text-xs" list="item-profile-area-options" value={bulkFaceArea}
                              onChange={e => setBulkFaceArea(e.target.value)} placeholder="内场" />
                          </div>
                          <div>
                            <label className="text-[10px] text-slate-400">票面（空格 / 逗号分隔，可多行）</label>
                            <input className="input-ios w-full text-xs" value={bulkFaceText}
                              onChange={e => setBulkFaceText(e.target.value)}
                              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addBulkFaces() } }}
                              placeholder="980 1280 1680" />
                          </div>
                          <button type="button" className="btn-ios-primary btn-sm" onClick={addBulkFaces}>添加</button>
                        </div>
                        <p className="text-[10px] text-slate-400">例：区域填「看台」、票面填「680 980 1280」，一次生成 3 条。</p>
                      </>
                    )}
                  </div>
                  <button type="button" className="btn-ios-secondary btn-sm self-start" onClick={addFaceRow}>
                    <Plus className="w-3.5 h-3.5" /> 加一行
                  </button>
                </div>
              </Field>
              <datalist id="item-profile-area-options">
                {AREAS.map(a => <option key={a} value={a} />)}
              </datalist>
              <Field label="座位说明" hint="单机 / 三连 / 四连等">
                <textarea className="input-ios w-full resize-y text-xs leading-relaxed" rows={2}
                  value={form.seat_notes} onChange={e => update('seat_notes', e.target.value)}
                  placeholder="如：单机=1张；三连=3张连座；四连=4张连座" />
              </Field>
              <Field label="区域 / 座次说明">
                <textarea className="input-ios w-full resize-y text-xs leading-relaxed" rows={2}
                  value={form.area_notes} onChange={e => update('area_notes', e.target.value)}
                  placeholder="如：内场、看台、VIP 区的区别" />
              </Field>
              <Field label="其它补充事实">
                <textarea className="input-ios w-full resize-y text-xs leading-relaxed" rows={2}
                  value={form.extra_notes} onChange={e => update('extra_notes', e.target.value)} />
              </Field>
            </Card>

            {/* 代拍专属 */}
            {isDaipai ? (
              <>
                <Card title="演出场次（跨年场 / 普通场…）" icon={<Ticket className="w-4 h-4 text-purple-500" />}
                  extra={<span className="text-[11px] text-slate-400">不同场次价格不同；不填=单一场次（老用法）</span>}>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    每个场次可填<b>名称</b>+<b>别名</b>+<b>日期</b>：客户说「跨年」「12-31」「一月一号」都能命中同一场。
                    只有一场可不填，价目表留空场次即可；填了两场以上，客户没说哪场时 AI 会反问，不会乱报价。
                  </p>
                  <div className="grid grid-cols-[1fr_1.3fr_1.3fr_32px] gap-2 text-[11px] font-medium text-slate-500 dark:text-slate-400 px-1">
                    <span>场次名称</span><span>别名（逗号分隔）</span><span>日期（逗号分隔）</span><span />
                  </div>
                  {(form.show_sessions || []).map((s, i) => (
                    <div key={i} className="grid grid-cols-[1fr_1.3fr_1.3fr_32px] gap-2 items-center">
                      <input className="input-ios w-full text-xs" value={s.name}
                        onChange={e => updateSession(i, 'name', e.target.value)} placeholder="跨年场" />
                      <input className="input-ios w-full text-xs" value={(s.aliases || []).join(', ')}
                        onChange={e => updateSessionList(i, 'aliases', e.target.value)} placeholder="跨年, 元旦, 年底那场" />
                      <input className="input-ios w-full text-xs" value={(s.dates || []).join(', ')}
                        onChange={e => updateSessionList(i, 'dates', e.target.value)} placeholder="12-31, 1-1, 一月一号" />
                      <button type="button" className="btn-ios-ghost btn-sm !px-1.5" onClick={() => removeSession(i)} title="删除"><X className="w-3.5 h-3.5" /></button>
                    </div>
                  ))}
                  {!sessionNames.length && (
                    <p className="text-[11px] text-slate-400">还没有场次。不填也能跑（按单一价目表）；要分跨年/平时价就「加一场」。</p>
                  )}
                  <button type="button" className="btn-ios-secondary btn-sm self-start" onClick={addSession}><Plus className="w-3.5 h-3.5" /> 加一场</button>
                  <datalist id="item-profile-session-options">
                    {sessionNames.map(n => <option key={n} value={n} />)}
                  </datalist>
                </Card>

                <Card title="代拍价目表" icon={<Sparkles className="w-4 h-4 text-amber-500" />}
                  extra={<span className="text-[11px] text-amber-600 dark:text-amber-400">帮抢服务费，不含票面本金</span>}>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    按<b>场次</b>+<b>区域</b>定价（内场 / 看台为主，少数特殊演出内场反而更便宜），票面留空即可。
                    一个区域里几个票面同一个价，就把票面写一起（空格隔开，如「980 1280」），不用拆行。
                    分场次时每行选对应场次；比如跨年场看台 400、内场 600，普通场看台 150、内场 200，各占一行。
                  </p>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    AI 先报上限，客户不接受可让到下限，但不低于下限、不把区间甩给客户。
                  </p>
                  {/* 批量粘贴：一次录入多行价目表 */}
                  <div className="rounded-lg border border-amber-200 dark:border-amber-900/50 p-2.5 space-y-2">
                    <button type="button" className="flex items-center gap-1 text-[11px] text-amber-600 dark:text-amber-400"
                      onClick={() => setBulkPriceOpen(v => !v)}>
                      <Sparkles className="w-3.5 h-3.5" /> {bulkPriceOpen ? '收起批量录入' : '批量粘贴价目表（多行一次录入）'}
                    </button>
                    {bulkPriceOpen && (
                      <>
                        <div className="grid grid-cols-3 gap-2">
                          <div>
                            <label className="text-[10px] text-slate-400">本批场次</label>
                            <input className="input-ios w-full text-xs" list="item-profile-session-options" value={bulkSession}
                              onChange={e => setBulkSession(e.target.value)} placeholder="留空=默认场" />
                          </div>
                          <div>
                            <label className="text-[10px] text-slate-400">批次</label>
                            <select className="input-ios w-full text-xs" value={bulkRound} onChange={e => setBulkRound(e.target.value)}>
                              {ROUNDS.map(r => <option key={r}>{r}</option>)}
                            </select>
                          </div>
                          <div>
                            <label className="text-[10px] text-slate-400">座位</label>
                            <select className="input-ios w-full text-xs" value={bulkSeat} onChange={e => setBulkSeat(e.target.value)}>
                              {SEATS.map(r => <option key={r}>{r}</option>)}
                            </select>
                          </div>
                        </div>
                        <textarea className="input-ios w-full resize-y text-xs leading-relaxed" rows={4} value={bulkPriceText}
                          onChange={e => setBulkPriceText(e.target.value)}
                          placeholder={'每行：区域 票面 下限 上限（一行一档价，不拆行）\n内场 980 1280 200 300\n看台 680 100 150\n内场 - 400 500   ← 票面留空表示按区域定价'} />
                        <div className="flex items-center gap-2">
                          <button type="button" className="btn-ios-primary btn-sm" onClick={addBulkPrices}>解析并添加</button>
                          <span className="text-[10px] text-slate-400">批次/座位/场次是整批共用；不同场次分两次粘贴（先选上面「本批场次」）；一行就是一档价</span>
                        </div>
                      </>
                    )}
                  </div>
                  <div className="grid grid-cols-[0.8fr_0.8fr_0.7fr_0.7fr_0.6fr_0.6fr_0.6fr_32px] gap-2 text-[11px] font-medium text-slate-500 dark:text-slate-400 px-1">
                    <span>场次</span><span>区域</span><span>票面</span><span>批次</span><span>座位</span><span>下限</span><span>上限</span><span />
                  </div>
                  {form.price_table.map((row, i) => (
                    <div key={i} className="grid grid-cols-[0.8fr_0.8fr_0.7fr_0.7fr_0.6fr_0.6fr_0.6fr_32px] gap-2 items-center">
                      <input className="input-ios w-full text-xs" list="item-profile-session-options" value={row.session || ''}
                        onChange={e => updatePriceRow(i, 'session', e.target.value)} placeholder="默认" title="留空=默认场；多场次时填上面配的场次名" />
                      <input className="input-ios w-full text-xs" list="item-profile-area-options" value={row.area}
                        onChange={e => updatePriceRow(i, 'area', e.target.value)} placeholder="内场" />
                      <input className="input-ios w-full text-xs" value={row.face} onChange={e => updatePriceRow(i, 'face', e.target.value)}
                        placeholder="980 1280 空格分隔" title="同一行多个票面用空格隔开，表示这些票面同一个价；不拆行" />
                      <select className="input-ios w-full text-xs" value={row.round} onChange={e => updatePriceRow(i, 'round', e.target.value)}>
                        {ROUNDS.map(r => <option key={r}>{r}</option>)}
                      </select>
                      <select className="input-ios w-full text-xs" value={row.seat_type} onChange={e => updatePriceRow(i, 'seat_type', e.target.value)}>
                        {SEATS.map(r => <option key={r}>{r}</option>)}
                      </select>
                      <input type="number" className="input-ios w-full text-xs" value={row.min} onChange={e => updatePriceRow(i, 'min', Number(e.target.value))} />
                      <input type="number" className="input-ios w-full text-xs" value={row.max} onChange={e => updatePriceRow(i, 'max', Number(e.target.value))} />
                      <button type="button" className="btn-ios-ghost btn-sm !px-1.5" onClick={() => removePriceRow(i)} title="删除"><X className="w-3.5 h-3.5" /></button>
                    </div>
                  ))}
                  <button type="button" className="btn-ios-secondary btn-sm self-start" onClick={addPriceRow}><Plus className="w-3.5 h-3.5" /> 加一行</button>
                </Card>

                <Card title="代拍规则答案" icon={<CheckCircle2 className="w-4 h-4 text-emerald-500" />}
                  extra={<span className="text-[11px] text-slate-400">AI 照这个口径说</span>}>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <RuleField label="一开退票" value={form.rule_answers?.refund_1} placeholder="一开规定时间内可免费退，只收帮抢服务费" onChange={v => update('rule_answers', { ...form.rule_answers, refund_1: v })} />
                    <RuleField label="二开退票" value={form.rule_answers?.refund_2} placeholder="二开退票扣约 30% 手续费，各场不同" onChange={v => update('rule_answers', { ...form.rule_answers, refund_2: v })} />
                    <RuleField label="三开退票" value={form.rule_answers?.refund_3} placeholder="三开完全不退，需收帮抢服务费加票面本金" onChange={v => update('rule_answers', { ...form.rule_answers, refund_3: v })} />
                    <RuleField label="成功率" value={form.rule_answers?.success_rate} placeholder="不承诺成功率，客户问有没有票回可接单" onChange={v => update('rule_answers', { ...form.rule_answers, success_rate: v })} />
                  </div>
                  <RuleField label="报价性质" value={form.rule_answers?.price_nature} placeholder="这是帮您抢票的服务费，票面本金我做链接时一起放进去" onChange={v => update('rule_answers', { ...form.rule_answers, price_nature: v })} />
                </Card>
              </>
            ) : (
              <>
              <Card title="票务模板与报价来源" icon={<Link2 className="w-4 h-4 text-blue-500" />}>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <Field label="报价来源" hint={QUOTE_ROUTES.find(r => r.value === (form.quote_route || 'auto'))?.desc}>
                    <select className="input-ios w-full text-xs" value={form.quote_route || 'auto'}
                      onChange={e => update('quote_route', e.target.value as ItemProfile['quote_route'])}>
                      {QUOTE_ROUTES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
                    </select>
                  </Field>
                  <Field label="票务模板ID"
                    hint={form.quote_route === 'owned_only'
                      ? '仅自有票不用绑定模板，也不查群'
                      : '模板ID，可在票务系统复制；留空则按标题自动识别（已配的旧值会继续生效）'}>
                    <input className="input-ios w-full text-xs" list="item-profile-ticket-template-options"
                      value={form.ticket_template_id || form.template_id || ''}
                      disabled={form.quote_route === 'owned_only'}
                      onChange={e => setTicketTemplate(e.target.value)}
                      placeholder="留空=按标题自动识别" />
                    <datalist id="item-profile-ticket-template-options">
                      {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                    </datalist>
                  </Field>
                </div>
                <p className="text-[11px] text-slate-400">
                  优先级：自有票命中 &gt; 群票 &gt; 没有。auto / group_only 下模板ID精确指定查哪场，不再靠商品标题猜艺人。
                </p>
              </Card>

              <Card title="可卖自有票" icon={<Ticket className="w-4 h-4 text-emerald-500" />}
                extra={<span className="text-[11px] text-slate-400">
                  只勾选，票在「自有票库存」页维护
                </span>}>
                <p className="text-[11px] text-slate-400">
                  自有票是公共库存池，<b>不绑账号</b>：几个号卖同几张票，各自档案勾同一批即可。
                  没勾过的老档案仍按商品ID匹配，不受影响。
                </p>
                {ownedTickets.length === 0 ? (
                  <p className="text-xs text-slate-400 py-3">
                    还没有自有票。先去「自有票库存」页把现货录进来，再回这里勾选。
                  </p>
                ) : (
                  <div className="space-y-2">
                    <div className="relative">
                      <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                      <input value={ownedSearch} onChange={e => setOwnedSearch(e.target.value)}
                        placeholder="搜明星 / 票档 / 日期 / 区域"
                        className="input-ios w-full text-xs pl-9" />
                    </div>
                    <div className="flex items-center gap-3 px-1">
                      <label className="flex items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400 cursor-pointer"
                        title={allVisibleSelected ? '点击取消勾选当前筛出的票' : '点击勾选当前筛出的全部票'}>
                        <input type="checkbox" checked={allVisibleSelected}
                          ref={el => { if (el) el.indeterminate = someVisibleSelected }}
                          disabled={!selectableVisibleTickets.length} onChange={selectAllVisibleTickets} />
                        {allVisibleSelected ? '取消筛出结果' : '全选筛出结果'}
                      </label>
                      <span className="text-[11px] text-slate-400">
                        筛出 {visibleOwnedTickets.length} 张（可勾选 {selectableVisibleTickets.length} 张）
                      </span>
                    </div>
                    <div className="max-h-60 overflow-y-auto space-y-1 pr-1">
                      {visibleOwnedTickets.map(t => {
                        const checked = (form.owned_ticket_ids || []).includes(t.id)
                        const dead = !isOwnedTicketSelectable(t)
                        const name = ownedTicketName(t as NamedOwnedTicket, form.artist)
                        return (
                          <label key={t.id}
                            className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 cursor-pointer text-xs ${
                              checked
                                ? 'border-emerald-300 dark:border-emerald-700 bg-emerald-50/70 dark:bg-emerald-900/20'
                                : 'border-slate-200 dark:border-slate-700 hover:border-slate-300'
                            } ${dead && !checked ? 'opacity-50' : ''}`}>
                            <input type="checkbox" checked={checked} onChange={() => toggleOwnedTicket(t.id)} />
                            <span className="flex-1 text-slate-700 dark:text-slate-200">
                              {name ? `[${name}] ` : '未命名票 · '}
                              {t.day || '日期未填'} · {t.face_value ? `${t.face_value}票面` : (t.tier || '票档未填')}
                              {t.section ? ` · ${t.section}` : ''}
                            </span>
                            <span className="text-emerald-600 font-medium">¥{Number(t.sale_price || 0).toLocaleString('zh-CN')}</span>
                            <span className={`${dead ? 'text-red-500' : 'text-slate-400'}`}>
                              {dead ? '已售完' : `剩${t.qty}张`}
                            </span>
                          </label>
                        )
                      })}
                      {!visibleOwnedTickets.length && (
                        <div className="text-xs text-slate-400 py-6 text-center">没有匹配的票</div>
                      )}
                    </div>
                  </div>
                )}
                {(form.owned_ticket_ids || []).length > 0 && (
                  <p className="text-[11px] text-emerald-600">
                    已勾 {(form.owned_ticket_ids || []).length} 张：客户问到对应日期+票面时直接报这里的售价。
                  </p>
                )}
              </Card>
              </>
            )}

            {/* 保存栏 */}
            <Card tone="default">
              <div className="flex items-center gap-3 flex-wrap">
                <button className="btn-ios-primary btn-sm" onClick={handleSave} disabled={saving || !permission?.can_edit}>
                  <Save className="w-3.5 h-3.5" /> {saving ? '保存中…' : '保存档案'}
                </button>
                {dirty && <span className="text-xs text-amber-600 dark:text-amber-400">有未保存的修改</span>}
                {permission?.can_edit === false && <span className="text-xs text-red-500">你没有编辑权限</span>}
              </div>
            </Card>
          </div>
        )}
      </div>

      {deleteTarget && (
        <ConfirmModal isOpen title="删除档案"
          message={`确定删除「${deleteTarget.name || deleteTarget.artist || deleteTarget.item_id}」吗？其关联的 ${deleteTarget.targets.length} 个商品都会失去这份档案。`}
          onConfirm={handleDelete} onCancel={() => setDeleteTarget(null)} />
      )}

      {previewOpen && (
        <Modal title="AI 将收到什么" onClose={() => setPreviewOpen(false)}>
          <pre className="whitespace-pre-wrap text-xs leading-relaxed bg-slate-50 dark:bg-slate-900 rounded-lg p-4 text-slate-700 dark:text-slate-200">
            {previewText}
          </pre>
        </Modal>
      )}

      {permOpen && permission && (
        <Modal title="商品档案编辑权限" onClose={() => setPermOpen(false)}>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            不勾选任何人 = 所有登录用户都能改（当前状态）。勾选后只有名单内用户能改。
          </p>
          <div className="space-y-1">
            {permission.users.map(u => (
              <label key={u.id} className="flex items-center gap-3 px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-700/30">
                <input type="checkbox" className="checkbox-ios" checked={permission.editable_user_ids.includes(u.id)} onChange={() => togglePerm(u.id)} />
                <span className="text-sm text-slate-700 dark:text-slate-200">{u.username || `用户 ${u.id}`}</span>
                <span className="text-[11px] text-slate-400 ml-auto">{u.role}</span>
              </label>
            ))}
          </div>
        </Modal>
      )}

      {pickerOpen && (
        <TargetPicker
          options={options}
          profiles={profiles}
          currentProfileId={form.id}
          initial={form.targets}
          onConfirm={handleTargets}
          onClose={() => setPickerOpen(false)}
        />
      )}
    </div>
  )
}

/** 商品多选弹窗：卡片网格，已被别档占用的禁用 */
function TargetPicker({ options, profiles, currentProfileId, initial, onConfirm, onClose }: {
  options: ItemOption[]
  profiles: ItemProfile[]
  currentProfileId?: number
  initial: ProfileTarget[]
  onConfirm: (targets: ProfileTarget[]) => void
  onClose: () => void
}) {
  const [search, setSearch] = useState('')
  const [picked, setPicked] = useState<Set<string>>(
    () => new Set(initial.map(t => `${t.account_id}|${t.item_id}`))
  )
  const initialKeys = new Set(initial.map(t => `${t.account_id}|${t.item_id}`))
  const ownerMap = new Map<string, string>()
  profiles.forEach(p => {
    if (p.id === currentProfileId) return
    p.targets.forEach(t => ownerMap.set(`${t.account_id}|${t.item_id}`, p.name || String(p.id)))
  })
  const list = options.filter(o => {
    const kw = search.trim().toLowerCase()
    return !kw || o.title.toLowerCase().includes(kw) || o.item_id.includes(kw) ||
      o.account_name.toLowerCase().includes(kw)
  })
  const toggle = (key: string) => {
    if (ownerMap.has(key)) return
    // 已下架商品仅用于展示档案原名，不参与新建档案的勾选。
    if (options.some(o => `${o.account_id}|${o.item_id}` === key && o.offline)) return
    setPicked(prev => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  const confirm = () => {
    const targets = options
      .filter(o => {
        const key = `${o.account_id}|${o.item_id}`
        // 编辑档案时保留原有已下架绑定，避免丢失原商品名；新建时不会带入（initialKeys 为空）。
        return picked.has(key) && (!o.offline || initialKeys.has(key))
      })
      .map(o => ({ account_id: o.account_id, item_id: o.item_id }))
    onConfirm(targets)
  }
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="bg-white dark:bg-slate-800 rounded-xl shadow-2xl w-full max-w-3xl max-h-[85vh] flex flex-col"
        onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-slate-700">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">勾选关联商品（可多选）</h2>
            <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
              已选 {picked.size} 个 · 灰色卡片已被其它档案占用或已下架，不可新勾选
            </p>
          </div>
          <button className="modal-close" onClick={onClose}><X className="w-4 h-4" /></button>
        </div>
        <div className="px-6 py-3 border-b border-slate-100 dark:border-slate-700/50">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input autoFocus value={search} onChange={e => setSearch(e.target.value)}
              placeholder="搜商品标题 / ID / 账号"
              className="input-ios w-full text-xs pl-9" />
          </div>
        </div>
        <div className="modal-body grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {list.map(o => {
            const key = `${o.account_id}|${o.item_id}`
            const owner = ownerMap.get(key)
            const active = picked.has(key)
            // 已下架商品仅展示档案原名，禁用勾选；整卡置灰 opacity-50。
            const disabled = !!owner || o.offline === true
            return (
              <button type="button" key={key} onClick={() => toggle(key)} disabled={disabled}
                className={`text-left rounded-lg border p-3 transition-all ${
                  disabled
                    ? 'border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/30 opacity-50 cursor-not-allowed'
                    : active
                      ? 'border-blue-400 dark:border-blue-500 bg-blue-50/70 dark:bg-blue-900/20 shadow-sm'
                      : 'border-slate-200 dark:border-slate-700 hover:border-blue-300 dark:hover:border-blue-700 hover:bg-slate-50 dark:hover:bg-slate-700/30'
                }`}>
                <div className="flex items-start gap-2.5">
                  <span className={`mt-0.5 w-4 h-4 rounded border flex items-center justify-center shrink-0 ${
                    disabled
                      ? (active ? 'bg-slate-400 border-slate-400 text-white' : 'bg-slate-200 dark:bg-slate-700 border-slate-300 dark:border-slate-600')
                      : (active ? 'bg-blue-500 border-blue-500 text-white' : 'border-slate-300 dark:border-slate-600')
                  }`}>
                    {active && <Check className="w-3 h-3" />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate">
                      {o.title || '（无标题）'}{o.offline && <span className="text-slate-400 dark:text-slate-500">（已下架）</span>}
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1 truncate">{o.account_name} · {o.item_id}</div>
                    {owner && <div className="text-[10px] text-red-500 mt-1">已在「{owner}」</div>}
                  </div>
                </div>
              </button>
            )
          })}
          {!list.length && <div className="col-span-2 text-xs text-slate-400 py-12 text-center">没有匹配商品</div>}
        </div>
        <div className="modal-footer">
          <button className="btn-ios-secondary btn-sm" onClick={onClose}>取消</button>
          <button className="btn-ios-primary btn-sm" onClick={confirm}><Check className="w-3.5 h-3.5" /> 确定（{picked.size}）</button>
        </div>
      </div>
    </div>
  )
}

function Modal({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="bg-white dark:bg-slate-800 rounded-xl shadow-2xl w-full max-w-2xl max-h-[85vh] flex flex-col"
        onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-slate-700">
          <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">{title}</h2>
          <button className="modal-close" onClick={onClose}><X className="w-4 h-4" /></button>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  )
}
