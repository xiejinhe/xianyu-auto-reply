/**
 * 自有票库存管理页（公共池）
 *
 * 老板手上的现货，优先于微信群行情报给客户。**库存不绑账号**：好几个号
 * 卖同几张票，只需要在「商品档案」里勾选，不用一张票一张票填账号。
 * 与微信数据解耦：不接票务/微信行情也能管库存、卖票自动扣减。
 */
import { useState, useEffect } from 'react'
import { RefreshCw, Plus, Ticket, PackagePlus, Trash2, Pencil } from 'lucide-react'
import {
  listOwnedTickets, createOwnedTicket, updateOwnedTicket,
  deleteOwnedTicket, restockOwnedTicket, type OwnedTicket,
} from '@/api/ownedTickets'
import { getAccountDetails } from '@/api/accounts'
import { useUIStore } from '@/store/uiStore'
import { Select } from '@/components/common/Select'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { getApiErrorMessage } from '@/utils/request'

type FormState = {
  account_id: string
  template_name: string
  day: string
  tier: string
  face_value: string
  section: string
  row: string
  cost_price: string
  sale_price: string
  qty: string
  item_id: string
  note: string
}

const emptyForm = (accountId: string): FormState => ({
  account_id: accountId, template_name: '', day: '', tier: '', face_value: '',
  section: '', row: '', cost_price: '', sale_price: '', qty: '1', item_id: '', note: '',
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

  const load = async () => {
    setLoading(true)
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
      row: t.row, cost_price: String(t.cost_price || ''), sale_price: String(t.sale_price || ''),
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

  const doRestock = async (t: OwnedTicket) => {
    try {
      const r = await restockOwnedTicket(t.id, 1)
      if (r.success) { addToast({ type: 'success', message: '已补货1张' }); await load() }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '补货失败') })
    }
  }

  const accountOptions = [
    { value: '', label: '全部账号' },
    ...accounts.map((a) => ({ value: a.id, label: a.remark ? `${a.remark}（${a.id}）` : a.id })),
  ]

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
        </div>
      </div>

      <div className="flex items-center gap-3">
        <span className="text-sm text-slate-500">账号</span>
        <div className="w-64">
          <Select options={accountOptions} value={selectedAccount} onChange={setSelectedAccount} />
        </div>
        <span className="text-sm text-slate-400">共 {tickets.length} 条库存</span>
      </div>

      <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 dark:bg-slate-900/50">
            <tr className="text-left text-slate-500">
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
              <tr><td colSpan={10} className="px-3 py-8 text-center text-slate-400">加载中...</td></tr>
            ) : tickets.length === 0 ? (
              <tr><td colSpan={10} className="px-3 py-8 text-center text-slate-400">还没有自有票，点"添加票"开始</td></tr>
            ) : tickets.map((t) => (
              <tr key={t.id} className="border-t border-slate-100 dark:border-slate-700">
                <td className="px-3 py-2.5 text-xs">
                  {t.account_id
                    ? <span className="font-mono">{t.account_id}</span>
                    : <span className="px-1.5 py-0.5 rounded bg-blue-50 text-blue-600">公共池</span>}
                </td>
                <td className="px-3 py-2.5">{t.template_name || '—'}</td>
                <td className="px-3 py-2.5">{t.day || '—'}</td>
                <td className="px-3 py-2.5">{t.tier || '—'}</td>
                <td className="px-3 py-2.5">{[t.section, t.row].filter(Boolean).join(' / ') || '—'}</td>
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

      <ConfirmModal
        isOpen={!!deleteTarget}
        title="删除自有票"
        message={`确定删除「${deleteTarget?.template_name || ''} ${deleteTarget?.day || ''} ${deleteTarget?.tier || ''}」这条库存吗？`}
        onConfirm={doDelete}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  )
}
