/**
 * 自有票库存管理页（公共池）
 *
 * 老板手上的现货，优先于微信群行情报给客户。**库存不绑账号**：好几个号
 * 卖同几张票，只需要在「商品档案」里勾选，不用一张票一张票填账号。
 * 与微信数据解耦：不接票务/微信行情也能管库存、卖票自动扣减。
 */
import { useState, useEffect } from 'react'
import { RefreshCw, Plus, Ticket, PackagePlus, Trash2, Pencil, FileSpreadsheet, Search, Tag } from 'lucide-react'
import {
  listOwnedTickets, createOwnedTicket, updateOwnedTicket,
  deleteOwnedTicket, restockOwnedTicket, importPreview, importCommit,
  type OwnedTicket, type ImportedTicketRow,
} from '@/api/ownedTickets'
import { getAccountDetails } from '@/api/accounts'
import { useUIStore } from '@/store/uiStore'
import { Select } from '@/components/common/Select'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { getApiErrorMessage } from '@/utils/request'

// 座位号已提升为自有票独立字段；基础接口类型定义在 api 层，这里按模块 augment 补齐，
// 使本页可以直接使用 t.seat_no（不改其它文件）。
declare module '@/api/ownedTickets' {
  interface OwnedTicket { seat_no: string }
  interface OwnedTicketInput { seat_no?: string }
}

type FormState = {
  account_id: string
  template_name: string
  day: string
  tier: string
  face_value: string
  section: string
  row: string
  seat_no: string
  cost_price: string
  sale_price: string
  qty: string
  item_id: string
  note: string
}

const emptyForm = (accountId: string): FormState => ({
  account_id: accountId, template_name: '', day: '', tier: '', face_value: '',
  section: '', row: '', seat_no: '', cost_price: '', sale_price: '', qty: '1', item_id: '', note: '',
})

export function OwnedTickets() {
  const { addToast } = useUIStore()
  const [loading, setLoading] = useState(true)
  const [tickets, setTickets] = useState<OwnedTicket[]>([])
  const [accounts, setAccounts] = useState<Array<{ id: string; remark?: string }>>([])
  const [selectedAccount, setSelectedAccount] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<OwnedTicket | null>(null)
  const [form, setForm] = useState<FormState>(emptyForm(''))
  const [saving, setSaving] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<OwnedTicket | null>(null)
  // 批量勾选删除：只删当前列表里勾中的票，删除前二次确认
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchDeleting, setBatchDeleting] = useState(false)
  const [batchConfirmOpen, setBatchConfirmOpen] = useState(false)
  // 搜索只影响列表展示，不清空已勾选；全选只作用于当前搜索结果
  const [search, setSearch] = useState('')
  // 批量改价：输入新售价 -> 二次确认 -> 逐条调用单条更新接口（只改售价，不删除）
  const [priceOpen, setPriceOpen] = useState(false)
  const [newPrice, setNewPrice] = useState('')
  const [priceConfirmOpen, setPriceConfirmOpen] = useState(false)
  const [batchPricing, setBatchPricing] = useState(false)
  // 批量导入表格：解析在后端完成，这里只保存预览结果
  const [importOpen, setImportOpen] = useState(false)
  const [importAccount, setImportAccount] = useState('')
  const [importTemplate, setImportTemplate] = useState('')
  const [importFile, setImportFile] = useState<File | null>(null)
  // 已成功解析过的文件：与当前 importFile 不一致时禁止直接导入旧预览
  const [importParsedFile, setImportParsedFile] = useState<File | null>(null)
  const [importRows, setImportRows] = useState<ImportedTicketRow[]>([])
  const [importWarnings, setImportWarnings] = useState<string[]>([])
  const [importReplace, setImportReplace] = useState(false)
  const [importParsing, setImportParsing] = useState(false)
  const [importSaving, setImportSaving] = useState(false)

  const load = async () => {
    setLoading(true)
    setSelectedIds([])
    try {
      const [list, accs] = await Promise.all([
        listOwnedTickets(selectedAccount || undefined),
        getAccountDetails().catch(() => [] as any),
      ])
      setTickets(Array.isArray(list) ? list : [])
      const rows = Array.isArray(accs) ? accs : (accs as any)?.data || []
      setAccounts(rows.map((a: any) => ({ id: a.id, remark: a.remark || a.display_name })))
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '加载失败') })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() /* eslint-disable-next-line */ }, [selectedAccount])

  const openAdd = () => {
    setEditing(null)
    // 默认公共池（不填账号），需要时才指定账号
    setForm(emptyForm(''))
    setModalOpen(true)
  }
  const openEdit = (t: OwnedTicket) => {
    setEditing(t)
    setForm({
      account_id: t.account_id || '', template_name: t.template_name || '', day: t.day,
      tier: t.tier, face_value: String(t.face_value || ''), section: t.section,
      row: t.row, seat_no: t.seat_no || '', cost_price: String(t.cost_price || ''), sale_price: String(t.sale_price || ''),
      qty: String(t.qty), item_id: t.item_id, note: t.note,
    })
    setModalOpen(true)
  }
  const set = (k: keyof FormState, v: string) => setForm((f) => ({ ...f, [k]: v }))

  const save = async () => {
    if (!form.sale_price || Number(form.sale_price) <= 0) {
      addToast({ type: 'error', message: '对客售价必填且大于0' }); return
    }
    setSaving(true)
    try {
      const payload = {
        account_id: form.account_id, template_name: form.template_name.trim(),
        day: form.day.trim(), tier: form.tier.trim(), face_value: Number(form.face_value) || 0,
        section: form.section.trim(), row: form.row.trim(),
        seat_no: form.seat_no.trim(),
        cost_price: Number(form.cost_price) || 0, sale_price: Number(form.sale_price) || 0,
        qty: Number(form.qty) || 1, status: (editing?.status || 'available') as 'available' | 'sold',
        item_id: form.item_id.trim(), note: form.note.trim(),
      }
      const r = editing ? await updateOwnedTicket(editing.id, payload) : await createOwnedTicket(payload)
      if (r.success) {
        addToast({ type: 'success', message: editing ? '已更新' : '已添加' })
        setModalOpen(false)
        await load()
      } else {
        addToast({ type: 'error', message: r.message || '保存失败' })
      }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '保存失败') })
    } finally {
      setSaving(false)
    }
  }

  const doDelete = async () => {
    if (!deleteTarget) return
    try {
      const r = await deleteOwnedTicket(deleteTarget.id)
      if (r.success) {
        addToast({ type: 'success', message: '已删除' }); setDeleteTarget(null); await load()
      }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '删除失败') })
    }
  }

  const doBatchDelete = async () => {
    const targets = tickets.filter((t) => selectedIds.includes(t.id))
    if (!targets.length) { setBatchConfirmOpen(false); return }
    setBatchDeleting(true)
    let ok = 0
    let failed = 0
    for (const t of targets) {
      try {
        const r = await deleteOwnedTicket(t.id)
        if (r.success) ok += 1
        else failed += 1
      } catch (_) {
        failed += 1
      }
    }
    setBatchDeleting(false)
    setBatchConfirmOpen(false)
    setSelectedIds([])
    addToast({
      type: failed ? 'error' : 'success',
      message: failed ? `已删除 ${ok} 条，${failed} 条删除失败` : `已删除 ${ok} 条`,
    })
    await load()
  }

  const doBatchPrice = async () => {
    const targets = tickets.filter((t) => selectedIds.includes(t.id))
    const priceText = newPrice.trim()
    if (!targets.length || !/^\d+$/.test(priceText)) { setPriceConfirmOpen(false); return }
    const price = Number(priceText)
    if (!Number.isSafeInteger(price)) {
      setPriceConfirmOpen(false)
      addToast({ type: 'error', message: '售价数字过大，请重新输入' })
      return
    }
    setBatchPricing(true)
    let ok = 0
    const failures: string[] = []
    for (const t of targets) {
      const label = String(t.template_name || t.day || t.id)
      try {
        // 单条更新接口要求完整 payload：其余字段用原值回填，只覆盖 sale_price
        const r = await updateOwnedTicket(t.id, {
          account_id: t.account_id, template_name: t.template_name, day: t.day, tier: t.tier,
          face_value: t.face_value, section: t.section, row: t.row, seat_no: t.seat_no, cost_price: t.cost_price,
          sale_price: price, qty: t.qty, status: t.status, item_id: t.item_id, note: t.note,
        })
        if (r.success) ok += 1
        else failures.push(`${label}：${r.message || '更新失败'}`)
      } catch (e) {
        failures.push(`${label}：${getApiErrorMessage(e, '更新失败')}`)
      }
    }
    setBatchPricing(false)
    setPriceConfirmOpen(false)
    setPriceOpen(false)
    setNewPrice('')
    setSelectedIds([])
    if (failures.length) {
      addToast({
        type: 'error',
        message: `改价完成：成功 ${ok} 条，失败 ${failures.length} 条（${failures.slice(0, 3).join('；')}${failures.length > 3 ? ` 等 ${failures.length} 条` : ''}）`,
      })
    } else {
      addToast({ type: 'success', message: `已将 ${ok} 条票售价改为 ¥${price}` })
    }
    await load()
  }

  const doRestock = async (t: OwnedTicket) => {
    try {
      const r = await restockOwnedTicket(t.id, 1)
      if (r.success) { addToast({ type: 'success', message: '已补货1张' }); await load() }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '补货失败') })
    }
  }

  const openImport = () => {
    setImportAccount('')
    setImportTemplate('')
    setImportFile(null)
    setImportParsedFile(null)
    setImportRows([])
    setImportWarnings([])
    setImportReplace(false)
    setImportOpen(true)
  }

  const doImportPreview = async () => {
    if (!importFile) {
      addToast({ type: 'error', message: '请先选择 Excel/CSV 文件' })
      return
    }
    setImportParsing(true)
    try {
      const r = await importPreview(importFile, importAccount, importTemplate.trim())
      if (r.success && r.data) {
        setImportParsedFile(importFile)
        setImportRows(r.data.rows || [])
        setImportWarnings(r.data.warnings || [])
        if (!(r.data.rows || []).length) {
          addToast({ type: 'error', message: '没有解析到有效数据行，请检查表格格式' })
        }
      } else {
        addToast({ type: 'error', message: r.message || '表格解析失败' })
      }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '表格解析失败') })
    } finally {
      setImportParsing(false)
    }
  }

  const doImportCommit = async () => {
    if (!importParsedFile || importParsedFile !== importFile) {
      addToast({ type: 'error', message: '文件已更换，请先点『解析预览』' })
      return
    }
    if (!importRows.length) {
      addToast({ type: 'error', message: '请先解析预览，确认有数据后再导入' })
      return
    }
    setImportSaving(true)
    try {
      const r = await importCommit({
        rows: importRows,
        account_id: importAccount,
        template_name: importTemplate.trim(),
        replace: importReplace,
      })
      if (r.success) {
        addToast({ type: 'success', message: r.message || `成功导入 ${r.imported ?? importRows.length} 条` })
        setImportOpen(false)
        await load()
      } else {
        addToast({ type: 'error', message: r.message || '导入失败' })
      }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '导入失败') })
    } finally {
      setImportSaving(false)
    }
  }

  const accountOptions = [
    { value: '', label: '全部账号' },
    ...accounts.map((a) => ({ value: a.id, label: a.remark ? `${a.remark}（${a.id}）` : a.id })),
  ]

  // 明星名没有独立字段，实际落在备注名 / 票档 / 备注里，一并纳入模糊搜索
  const keyword = search.trim().toLowerCase()
  const filteredTickets = keyword
    ? tickets.filter((t) => [t.template_name, t.day, t.face_value, t.tier, t.section, t.row, t.seat_no, t.note]
      .some((v) => String(v ?? '').toLowerCase().includes(keyword)))
    : tickets
  const priceInvalid = newPrice.trim() === '' || !/^\d+$/.test(newPrice.trim())

  return (
    <div className="page-container space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold flex items-center gap-2">
            <Ticket className="w-5 h-5 text-emerald-500" /> 自有票库存
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            手上的现货优先报给客户。这里是公共库存池，不绑账号；
            哪个商品能卖哪几张，去「商品档案」里勾选。卖出后自动扣减。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={load} className="btn-ios-secondary flex items-center gap-1.5">
            <RefreshCw className="w-4 h-4" /> 刷新
          </button>
          <button onClick={openAdd} className="btn-ios-primary flex items-center gap-1.5">
            <Plus className="w-4 h-4" /> 添加票
          </button>
          <button onClick={openImport} className="btn-ios-secondary flex items-center gap-1.5">
            <FileSpreadsheet className="w-4 h-4" /> 批量导入表格
          </button>
          {selectedIds.length > 0 && (
            <button
              onClick={() => { setNewPrice(''); setPriceOpen(true) }}
              disabled={batchPricing}
              className="btn-ios-primary flex items-center gap-1.5 disabled:opacity-50"
            >
              <Tag className="w-4 h-4" /> 批量改价（{selectedIds.length}）
            </button>
          )}
          <button
            onClick={() => setBatchConfirmOpen(true)}
            disabled={!selectedIds.length || batchDeleting}
            className="btn-ios-secondary flex items-center gap-1.5 disabled:opacity-50"
          >
            <Trash2 className="w-4 h-4" /> 批量删除{selectedIds.length ? `（${selectedIds.length}）` : ''}
          </button>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <span className="text-sm text-slate-500">账号</span>
        <div className="w-64">
          <Select options={accountOptions} value={selectedAccount} onChange={setSelectedAccount} />
        </div>
        <div className="relative w-80">
          <Search className="w-4 h-4 absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜明星 / 备注名 / 日期 / 票面 / 区域 / 座位号 / 备注"
            aria-label="搜索自有票"
            className="w-full pl-8 pr-3 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent"
          />
        </div>
        <span className="text-sm text-slate-400">
          {keyword ? `命中 ${filteredTickets.length} 条 / 共 ${tickets.length} 条` : `共 ${tickets.length} 条库存`}
        </span>
      </div>

      <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 dark:bg-slate-900/50">
            <tr className="text-left text-slate-500">
              <th className="px-3 py-2.5">
                <input
                  type="checkbox"
                  aria-label="全选当前搜索结果"
                  checked={filteredTickets.length > 0 && filteredTickets.every((t) => selectedIds.includes(t.id))}
                  onChange={(e) => setSelectedIds((ids) => {
                    const visibleIds = filteredTickets.map((t) => t.id)
                    return e.target.checked
                      ? Array.from(new Set([...ids, ...visibleIds]))
                      : ids.filter((id) => !visibleIds.includes(id))
                  })}
                />
              </th>
              <th className="px-3 py-2.5">归属</th>
              <th className="px-3 py-2.5">备注名</th>
              <th className="px-3 py-2.5">日期</th>
              <th className="px-3 py-2.5">票档</th>
              <th className="px-3 py-2.5">区域/排位</th>
              <th className="px-3 py-2.5">拿货</th>
              <th className="px-3 py-2.5">售价</th>
              <th className="px-3 py-2.5">库存</th>
              <th className="px-3 py-2.5">状态</th>
              <th className="px-3 py-2.5">操作</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr><td colSpan={11} className="px-3 py-8 text-center text-slate-400">加载中...</td></tr>
            ) : filteredTickets.length === 0 ? (
              <tr><td colSpan={11} className="px-3 py-8 text-center text-slate-400">
                {keyword ? '没有匹配的票，换个关键词试试' : '还没有自有票，点"添加票"开始'}
              </td></tr>
            ) : filteredTickets.map((t) => (
              <tr key={t.id} className="border-t border-slate-100 dark:border-slate-700">
                <td className="px-3 py-2.5">
                  <input
                    type="checkbox"
                    aria-label={`选择 ${t.template_name || t.day || t.id} 这张票`}
                    checked={selectedIds.includes(t.id)}
                    onChange={(e) => setSelectedIds((ids) => e.target.checked ? [...ids, t.id] : ids.filter((x) => x !== t.id))}
                  />
                </td>
                <td className="px-3 py-2.5 text-xs">
                  {t.account_id
                    ? <span className="font-mono">{t.account_id}</span>
                    : <span className="px-1.5 py-0.5 rounded bg-blue-50 text-blue-600">公共池</span>}
                </td>
                <td className="px-3 py-2.5">{t.template_name || '—'}</td>
                <td className="px-3 py-2.5">{t.day || '—'}</td>
                <td className="px-3 py-2.5">{t.tier || '—'}</td>
                <td className="px-3 py-2.5">{[t.section, t.row, t.seat_no].filter(Boolean).join(' / ') || '—'}</td>
                <td className="px-3 py-2.5">¥{t.cost_price}</td>
                <td className="px-3 py-2.5 font-medium text-emerald-600">¥{t.sale_price}</td>
                <td className="px-3 py-2.5">{t.qty}</td>
                <td className="px-3 py-2.5">
                  <span className={`px-2 py-0.5 rounded text-xs ${t.status === 'sold' ? 'bg-slate-100 text-slate-500' : 'bg-emerald-50 text-emerald-600'}`}>
                    {t.status === 'sold' ? '已售完' : '在售'}
                  </span>
                </td>
                <td className="px-3 py-2.5">
                  <div className="flex items-center gap-1">
                    <button onClick={() => doRestock(t)} title="补货1张" className="p-1 text-slate-500 hover:text-emerald-600"><PackagePlus className="w-4 h-4" /></button>
                    <button onClick={() => openEdit(t)} title="编辑" className="p-1 text-slate-500 hover:text-blue-600"><Pencil className="w-4 h-4" /></button>
                    <button onClick={() => setDeleteTarget(t)} title="删除" className="p-1 text-slate-500 hover:text-red-600"><Trash2 className="w-4 h-4" /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {modalOpen && (
        <div className="modal-overlay">
          <div className="modal-content max-w-2xl">
            <div className="modal-header">
              <h2 className="modal-title">{editing ? '编辑自有票' : '添加自有票'}</h2>
              <button onClick={() => setModalOpen(false)} className="modal-close">×</button>
            </div>
            <div className="modal-body grid grid-cols-2 gap-3">
              <label className="block"><span className="text-xs text-slate-500">归属账号（选填，留空=公共池）</span>
                <div className="mt-1">
                  <Select
                    options={[
                      { value: '', label: '公共池（所有账号共用）' },
                      ...accounts.map((a) => ({ value: a.id, label: a.remark ? `${a.remark}（${a.id}）` : a.id })),
                    ]}
                    value={form.account_id}
                    onChange={(v) => set('account_id', v)}
                  />
                </div>
              </label>
              <label className="block"><span className="text-xs text-slate-500">备注名（选填）</span>
                <input value={form.template_name} onChange={(e) => set('template_name', e.target.value)} placeholder="如 容祖儿（只作备注，不参与匹配）" className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">日期（如 20号）</span>
                <input value={form.day} onChange={(e) => set('day', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">票档（如 980票面）</span>
                <input value={form.tier} onChange={(e) => set('tier', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">票面值</span>
                <input type="number" value={form.face_value} onChange={(e) => set('face_value', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">区域</span>
                <input value={form.section} onChange={(e) => set('section', e.target.value)} placeholder="如 内场 / 3区" className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">排位</span>
                <input value={form.row} onChange={(e) => set('row', e.target.value)} placeholder="如 3排 / 前5排" className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">座位号</span>
                <input value={form.seat_no} onChange={(e) => set('seat_no', e.target.value)} placeholder="如 88 / 12座" className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">拿货价</span>
                <input type="number" value={form.cost_price} onChange={(e) => set('cost_price', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">对客售价（必填）</span>
                <input type="number" value={form.sale_price} onChange={(e) => set('sale_price', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">库存张数</span>
                <input type="number" value={form.qty} onChange={(e) => set('qty', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block"><span className="text-xs text-slate-500">关联商品ID（卖出自动扣减用）</span>
                <input value={form.item_id} onChange={(e) => set('item_id', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
              <label className="block col-span-2"><span className="text-xs text-slate-500">备注</span>
                <input value={form.note} onChange={(e) => set('note', e.target.value)} className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" /></label>
            </div>
            <div className="modal-footer">
              <button onClick={() => setModalOpen(false)} className="btn-ios-secondary" disabled={saving}>取消</button>
              <button onClick={save} className="btn-ios-primary" disabled={saving}>{saving ? '保存中...' : '保存'}</button>
            </div>
          </div>
        </div>
      )}

      {importOpen && (
        <div className="modal-overlay">
          <div className="modal-content max-w-5xl">
            <div className="modal-header">
              <h2 className="modal-title">批量导入自有票表格</h2>
              <button onClick={() => setImportOpen(false)} className="modal-close">×</button>
            </div>
            <div className="modal-body space-y-3">
              <p className="text-xs text-slate-500">
                支持 Excel/CSV，按 日期/价位/区域/排数/座位/数量/售价/结算价 列；座位会写入独立的座位号字段。
              </p>
              <div className="grid grid-cols-2 gap-3">
                <label className="block"><span className="text-xs text-slate-500">归属账号（选填，留空=公共池）</span>
                  <div className="mt-1">
                    <Select
                      options={[
                        { value: '', label: '公共池（所有账号共用）' },
                        ...accounts.map((a) => ({ value: a.id, label: a.remark ? `${a.remark}（${a.id}）` : a.id })),
                      ]}
                      value={importAccount}
                      onChange={setImportAccount}
                      disabled={importParsing || importSaving}
                    />
                  </div>
                </label>
                <label className="block"><span className="text-xs text-slate-500">模板名（选填，用于区分不同票表；留空=公共备注）</span>
                  <input
                    value={importTemplate}
                    onChange={(e) => setImportTemplate(e.target.value)}
                    placeholder="如 香港刘德华演唱会·现货票位表"
                    className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent"
                  />
                </label>
              </div>
              <div className="flex items-end gap-2">
                <label className="block flex-1"><span className="text-xs text-slate-500">表格文件</span>
                  <input
                    type="file"
                    accept=".xlsx,.xls,.csv"
                    onChange={(e) => {
                      const file = e.target.files?.[0] || null
                      setImportFile(file)
                      setImportParsedFile(null)
                      setImportRows([])        // 清空上一份文件的预览，避免误导入
                      setImportWarnings([])
                    }}
                    className="mt-1 w-full text-sm"
                  />
                  <div className="mt-1 text-xs text-slate-500">
                    {importFile
                      ? `${importFile.name} · 大小 ${(importFile.size / 1024).toFixed(1)} KB（${importFile.size} bytes） · 修改时间 ${new Date(importFile.lastModified).toLocaleString()}`
                      : '未选择文件'}
                  </div>
                </label>
                <div className="flex flex-col items-end gap-1">
                  <button
                    onClick={doImportPreview}
                    disabled={importParsing || importSaving}
                    className="btn-ios-secondary whitespace-nowrap"
                  >
                    {importParsing ? '解析中...' : '解析预览'}
                  </button>
                  <span className="text-xs text-slate-400 whitespace-nowrap">换文件后需重新点解析预览</span>
                </div>
              </div>
              <label className="flex items-center gap-2 text-xs text-slate-500">
                <input type="checkbox" checked={importReplace} onChange={(e) => setImportReplace(e.target.checked)} />
                覆盖同名旧票（先把该账号+模板名下旧票标记为已移除，不物理删除）
              </label>
              {importWarnings.length > 0 && (
                <div className="text-xs text-amber-600 space-y-0.5">
                  {importWarnings.map((w, i) => <div key={i}>{w}</div>)}
                </div>
              )}
              {importRows.length > 0 && (
                <div className="overflow-x-auto border border-slate-200 dark:border-slate-700 rounded-lg">
                  <table className="w-full text-sm">
                    <thead className="bg-slate-50 dark:bg-slate-900/50">
                      <tr className="text-left text-slate-500">
                        <th className="px-2 py-2">日期</th>
                        <th className="px-2 py-2">价位</th>
                        <th className="px-2 py-2">区域</th>
                        <th className="px-2 py-2">排</th>
                        <th className="px-2 py-2">座位</th>
                        <th className="px-2 py-2">数量</th>
                        <th className="px-2 py-2">售价</th>
                        <th className="px-2 py-2">结算价</th>
                        <th className="px-2 py-2">状态</th>
                        <th className="px-2 py-2">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {importRows.map((row, i) => (
                        <tr key={i} className="border-t border-slate-100 dark:border-slate-700">
                          <td className="px-2 py-1.5">{row.day || '—'}</td>
                          <td className="px-2 py-1.5">{row.tier || row.face_value || '—'}</td>
                          <td className="px-2 py-1.5">{row.section || '—'}</td>
                          <td className="px-2 py-1.5">{row.row || '—'}</td>
                          <td className="px-2 py-1.5">{row.seat || '—'}</td>
                          <td className="px-2 py-1.5">{row.qty}</td>
                          <td className="px-2 py-1.5">¥{row.sale_price}</td>
                          <td className="px-2 py-1.5">¥{row.cost_price}</td>
                          <td className="px-2 py-1.5">{row.status === 'sold' ? '已售' : '在售'}</td>
                          <td className="px-2 py-1.5">
                            <button
                              onClick={() => setImportRows((rows) => rows.filter((_, idx) => idx !== i))}
                              title="删除该行"
                              className="p-1 text-slate-500 hover:text-red-600"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
            <div className="modal-footer">
              <button onClick={() => setImportOpen(false)} className="btn-ios-secondary" disabled={importParsing || importSaving}>取消</button>
              <button
                onClick={doImportCommit}
                disabled={!importRows.length || importParsing || importSaving}
                className="btn-ios-primary"
              >
                {importSaving ? '导入中...' : `确认导入 ${importRows.length} 条`}
              </button>
            </div>
          </div>
        </div>
      )}

      {priceOpen && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">批量改价（{selectedIds.length} 条）</h2>
              <button onClick={() => setPriceOpen(false)} className="modal-close">×</button>
            </div>
            <div className="modal-body space-y-3">
              <p className="text-xs text-slate-500">
                将选中的 {selectedIds.length} 条票的对客售价统一改为新价格；只改售价，不删除票。
              </p>
              <label className="block">
                <span className="text-xs text-slate-500">新售价（整数，≥0）</span>
                <input
                  type="number"
                  min={0}
                  step={1}
                  value={newPrice}
                  onChange={(e) => setNewPrice(e.target.value)}
                  placeholder="如 580"
                  className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent"
                />
              </label>
              {priceInvalid && newPrice !== '' && (
                <p className="text-xs text-red-500">请输入 ≥0 的整数</p>
              )}
            </div>
            <div className="modal-footer">
              <button onClick={() => setPriceOpen(false)} className="btn-ios-secondary" disabled={batchPricing}>取消</button>
              <button
                onClick={() => { if (!priceInvalid) setPriceConfirmOpen(true) }}
                disabled={priceInvalid || batchPricing}
                className="btn-ios-primary"
              >下一步 · 确认改价</button>
            </div>
          </div>
        </div>
      )}

      <ConfirmModal
        isOpen={priceConfirmOpen}
        title="确认批量改价"
        message={`确定把选中的 ${selectedIds.length} 条票的对客售价统一改为 ¥${newPrice.trim()} 吗？只改售价，会逐条执行。`}
        confirmText="确认改价"
        loading={batchPricing}
        onConfirm={doBatchPrice}
        onCancel={() => setPriceConfirmOpen(false)}
      />
      <ConfirmModal
        isOpen={!!deleteTarget}
        title="删除自有票"
        message={`确定删除「${deleteTarget?.template_name || ''} ${deleteTarget?.day || ''} ${deleteTarget?.tier || ''}」这条库存吗？`}
        onConfirm={doDelete}
        onCancel={() => setDeleteTarget(null)}
      />
      <ConfirmModal
        isOpen={batchConfirmOpen}
        title="批量删除自有票"
        message={`确定删除选中的 ${selectedIds.length} 条库存吗？删除后这些票不再参与报价，操作不可撤销。`}
        onConfirm={doBatchDelete}
        onCancel={() => setBatchConfirmOpen(false)}
      />
    </div>
  )
}
