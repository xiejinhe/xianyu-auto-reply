/**
 * 商品档案页：给 AI 看的商品事实与代拍价目表。
 *
 * 一份档案可关联多个 (账号, 商品)：比如「汪苏泷代拍」填一份价目表，
 * 勾选两个账号上的商品即可，两处报价完全一致。
 * 纸质票走微信群实时行情；代拍走本页价目表，不查群。
 */
import { useState, useEffect, useMemo } from 'react'
import {
  RefreshCw, Plus, Trash2, Save, Upload, Shield, Eye, X, FileDown, BookOpen,
  Link2, Check,
} from 'lucide-react'
import {
  listProfiles, itemOptions, getProfileById, saveProfile, deleteProfileById,
  templateOptions, getPermission, setPermission, batchImportCsv,
  emptyProfile, type ItemProfile, type ItemOption, type ProfileTarget,
  type PriceRow, type PermissionInfo,
} from '@/api/itemProfiles'
import { useUIStore } from '@/store/uiStore'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { getApiErrorMessage } from '@/utils/request'

const ROUNDS = ['一开', '二开', '三开']
const SEATS = ['单机', '二连', '三连', '四连']

export function ItemProfiles() {
  const { addToast } = useUIStore()
  const [loading, setLoading] = useState(true)
  const [profiles, setProfiles] = useState<ItemProfile[]>([])
  const [options, setOptions] = useState<ItemOption[]>([])
  const [templates, setTemplates] = useState<Array<{ id: string; name: string }>>([])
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

  const optionMap = useMemo(() => {
    const m = new Map<string, ItemOption>()
    options.forEach(o => m.set(`${o.account_id}|${o.item_id}`, o))
    return m
  }, [options])

  const load = async () => {
    setLoading(true)
    try {
      const [profs, opts, tpls, perm] = await Promise.all([
        listProfiles(), itemOptions(), templateOptions().catch(() => []), getPermission().catch(() => null),
      ])
      setProfiles(profs)
      setOptions(opts)
      setTemplates(tpls)
      setPermInfo(perm)
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '操作失败') })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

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
      setForm(p)
      setDirty(false)
    }
  }

  const newProfile = () => {
    setSelectedId(-1) // -1 = 新建，尚未保存
    setForm(emptyProfile())
    setDirty(false)
    setPickerOpen(true)
  }

  const update = <K extends keyof ItemProfile>(key: K, value: ItemProfile[K]) => {
    setForm(prev => ({ ...prev, [key]: value }))
    setDirty(true)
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

  const showPreview = () => {
    const lines: string[] = []
    lines.push('【这个商品的事实】')
    if (form.artist) lines.push(`艺人或演出：${form.artist}`)
    if (form.venue) lines.push(`场馆：${form.venue}`)
    if (form.show_dates.length) lines.push(`演出日期：${form.show_dates.join('、')}`)
    if (form.face_values.length) lines.push(`票面与票档：${form.face_values.map((f: any) => typeof f === 'object' ? f.label || f.value : f).join('、')}`)
    if (form.seat_notes) lines.push(`座位说明：${form.seat_notes}`)
    if (form.area_notes) lines.push(`区域说明：${form.area_notes}`)
    if (form.extra_notes) lines.push(`补充：${form.extra_notes}`)
    if (form.business_type === 'daipai') {
      lines.push('')
      lines.push('【代拍价目表】')
      form.price_table.forEach(r => {
        lines.push(`${r.face} ${r.round} ${r.seat_type}：${r.min === r.max ? r.max : `${r.min}~${r.max}`}`)
      })
      lines.push('')
      lines.push('【代拍规则答案】')
      Object.values(form.rule_answers).forEach(v => { if (v) lines.push(String(v)) })
    }
    setPreviewText(lines.join('\n'))
    setPreviewOpen(true)
  }

  const addPriceRow = () => {
    update('price_table', [...form.price_table, { face: '', round: '一开', seat_type: '单机', min: 0, max: 0 }])
  }
  const updatePriceRow = (i: number, key: keyof PriceRow, value: any) => {
    const rows = form.price_table.map((r, idx) => idx === i ? { ...r, [key]: value } : r)
    update('price_table', rows)
  }
  const removePriceRow = (i: number) => {
    update('price_table', form.price_table.filter((_, idx) => idx !== i))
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

  return (
    <div style={{ padding: '20px 24px', maxWidth: 1280 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
        <div>
          <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>商品档案</h1>
          <p style={{ fontSize: 13, color: 'var(--text-secondary)', margin: '4px 0 0' }}>
            共 {profiles.length} 份档案，覆盖 {linkedCount} 个商品。一份档案可勾选多个账号的商品共用。
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button onClick={newProfile}><Plus size={14} /> 新建档案</button>
          <button onClick={() => setPermOpen(true)}><Shield size={14} /> 编辑权限</button>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 12px', border: '1px solid var(--border)', borderRadius: 6, cursor: 'pointer' }}>
            <Upload size={14} /> 批量导入 CSV
            <input type="file" accept=".csv" onChange={handleCsv} style={{ display: 'none' }} />
          </label>
          <a href="/api/v1/item-profiles/csv-template" download style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 12px', border: '1px solid var(--border)', borderRadius: 6, textDecoration: 'none' }}>
            <FileDown size={14} /> 模板
          </a>
          <button onClick={load}><RefreshCw size={14} /> 刷新</button>
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '340px 1fr', gap: 16, alignItems: 'start' }}>
        {/* 左：档案列表 */}
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 12 }}>
          <input
            value={search} onChange={e => setSearch(e.target.value)}
            placeholder="搜档案名 / 艺人 / 关联商品"
            style={{ width: '100%', padding: '8px 10px', marginBottom: 8, boxSizing: 'border-box' }}
          />
          <div style={{ display: 'flex', gap: 4, marginBottom: 8 }}>
            {(['all', 'paper', 'daipai'] as const).map(t => (
              <button key={t} onClick={() => setFilterType(t)}
                style={{ flex: 1, fontSize: 12, padding: '4px 0', background: filterType === t ? 'var(--primary)' : 'transparent' }}>
                {t === 'all' ? '全部' : t === 'paper' ? '纸质票' : '代拍'}
              </button>
            ))}
          </div>
          <div style={{ maxHeight: 640, overflowY: 'auto' }}>
            {loading && <div style={{ padding: 16, color: 'var(--text-secondary)' }}>加载中…</div>}
            {!loading && filtered.length === 0 && <div style={{ padding: 16, color: 'var(--text-secondary)' }}>还没有档案，点「新建档案」开始</div>}
            {filtered.map(p => {
              const active = selectedId === p.id
              return (
                <div key={p.id} onClick={() => openProfile(p.id!)}
                  style={{ padding: '8px 10px', borderRadius: 6, cursor: 'pointer', marginBottom: 4,
                    background: active ? 'var(--primary-bg)' : 'transparent',
                    border: '1px solid ' + (active ? 'var(--primary)' : 'transparent') }}>
                  <div style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {p.name || p.artist || '未命名档案'}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-secondary)', marginTop: 2 }}>
                    <Link2 size={11} style={{ verticalAlign: -1, marginRight: 3 }} />
                    {p.targets.length} 个商品
                    <span style={{ marginLeft: 6, color: p.business_type === 'daipai' ? '#d97706' : '#2563eb' }}>
                      {p.business_type === 'daipai' ? '代拍' : '纸质票'}
                    </span>
                  </div>
                </div>
              )
            })}
          </div>
        </div>

        {/* 右：配置表单 */}
        <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 20 }}>
          {selectedId === null ? (
            <div style={{ padding: 60, textAlign: 'center', color: 'var(--text-secondary)' }}>
              <BookOpen size={40} style={{ opacity: 0.4, marginBottom: 12 }} />
              <div>从左边选一份档案，或点「新建档案」</div>
              <div style={{ fontSize: 12, marginTop: 8 }}>档案只给 AI 看，不会影响商品在闲鱼上的展示</div>
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                <div style={{ flex: 1 }}>
                  <input
                    value={form.name} onChange={e => update('name', e.target.value)}
                    placeholder="档案名称，如：汪苏泷代拍"
                    style={{ fontSize: 16, fontWeight: 600, border: 'none', background: 'transparent', padding: 0, width: '100%' }}
                  />
                  <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 4 }}>
                    关联 {form.targets.length} 个商品 · 改一份，所有勾选的商品都生效
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button onClick={showPreview}><Eye size={14} /> 看 AI 收到什么</button>
                  {form.id && <button onClick={() => setDeleteTarget(form)}><Trash2 size={14} /> 删除</button>}
                </div>
              </div>

              <Section title="关联商品（可多选，同一份档案共用规则）">
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>
                  {form.targets.map(t => {
                    const o = optionMap.get(`${t.account_id}|${t.item_id}`)
                    return (
                      <span key={`${t.account_id}|${t.item_id}`} style={{
                        display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12,
                        padding: '4px 8px', borderRadius: 12, background: 'var(--primary-bg)',
                      }}>
                        {o?.title || t.item_id}
                        <span style={{ color: 'var(--text-secondary)' }}>({o?.account_name || t.account_id})</span>
                        <button onClick={() => handleTargets(form.targets.filter(x => x !== t))} title="移除"
                          style={{ padding: 0, border: 'none', background: 'transparent' }}><X size={11} /></button>
                      </span>
                    )
                  })}
                  {!form.targets.length && <span style={{ fontSize: 12, color: '#dc2626' }}>尚未勾选商品</span>}
                </div>
                <button onClick={() => setPickerOpen(true)}><Link2 size={14} /> {form.targets.length ? '修改勾选' : '勾选商品'}</button>
              </Section>

              <Section title="业务类型">
                <div style={{ display: 'flex', gap: 8 }}>
                  <TypeCard active={!isDaipai} onClick={() => update('business_type', 'paper')}
                    title="纸质票 · 查群" desc="价格来自微信群实时行情，继续走票务系统" />
                  <TypeCard active={isDaipai} onClick={() => update('business_type', 'daipai')}
                    title="代拍 · 自带价" desc="价格来自下方价目表，不查群、不查票务" />
                </div>
              </Section>

              <Section title="基础事实（AI 靠这些听懂客户）">
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <Field label="艺人 / 演出名"><input value={form.artist} onChange={e => update('artist', e.target.value)} placeholder="如 边伯贤" /></Field>
                  <Field label="场馆"><input value={form.venue} onChange={e => update('venue', e.target.value)} placeholder="如 亚洲博览馆" /></Field>
                </div>
                <Field label="演出日期（逗号分隔）">
                  <input value={form.show_dates.join(', ')} onChange={e => update('show_dates', e.target.value.split(/[,，]/).map(s => s.trim()).filter(Boolean))} placeholder="12/20, 12/24" />
                </Field>
                <Field label="票面 / 票档（逗号分隔，含 VIP/SVIP）">
                  <input value={form.face_values.map((f: any) => typeof f === 'object' ? f.label || f.value : f).join(', ')}
                    onChange={e => update('face_values', e.target.value.split(/[,，]/).map(s => s.trim()).filter(Boolean))}
                    placeholder="980, 1680, VIP, SVIP" />
                </Field>
                <Field label="座位说明（单机 / 三连 / 四连等）">
                  <textarea value={form.seat_notes} onChange={e => update('seat_notes', e.target.value)} rows={2}
                    placeholder="如：单机=1张；三连=3张连座；四连=4张连座" />
                </Field>
                <Field label="区域 / 座次说明">
                  <textarea value={form.area_notes} onChange={e => update('area_notes', e.target.value)} rows={2}
                    placeholder="如：内场、看台、VIP 区的区别" />
                </Field>
                <Field label="其它补充事实">
                  <textarea value={form.extra_notes} onChange={e => update('extra_notes', e.target.value)} rows={2} />
                </Field>
              </Section>

              {isDaipai ? (
                <>
                  <Section title="代拍价目表（帮抢服务费，不含票面本金）">
                    <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 8 }}>
                      AI 先报上限，客户不接受可让到下限，但不低于下限、不把区间甩给客户。
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 0.7fr 0.7fr 32px', gap: 6, fontSize: 12, marginBottom: 4 }}>
                      <span>票面</span><span>批次</span><span>座位</span><span>下限</span><span>上限</span><span />
                    </div>
                    {form.price_table.map((row, i) => (
                      <div key={i} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 0.7fr 0.7fr 32px', gap: 6, marginBottom: 6 }}>
                        <input value={row.face} onChange={e => updatePriceRow(i, 'face', e.target.value)} placeholder="980" />
                        <select value={row.round} onChange={e => updatePriceRow(i, 'round', e.target.value)}>
                          {ROUNDS.map(r => <option key={r}>{r}</option>)}
                        </select>
                        <select value={row.seat_type} onChange={e => updatePriceRow(i, 'seat_type', e.target.value)}>
                          {SEATS.map(r => <option key={r}>{r}</option>)}
                        </select>
                        <input type="number" value={row.min} onChange={e => updatePriceRow(i, 'min', Number(e.target.value))} />
                        <input type="number" value={row.max} onChange={e => updatePriceRow(i, 'max', Number(e.target.value))} />
                        <button onClick={() => removePriceRow(i)} title="删除"><X size={14} /></button>
                      </div>
                    ))}
                    <button onClick={addPriceRow}><Plus size={14} /> 加一行</button>
                  </Section>

                  <Section title="代拍规则答案">
                    <RuleField label="一开退票" value={form.rule_answers?.refund_1} placeholder="一开规定时间内可免费退，只收帮抢服务费" onChange={v => update('rule_answers', { ...form.rule_answers, refund_1: v })} />
                    <RuleField label="二开退票" value={form.rule_answers?.refund_2} placeholder="二开退票扣约 30% 手续费，各场不同" onChange={v => update('rule_answers', { ...form.rule_answers, refund_2: v })} />
                    <RuleField label="三开退票" value={form.rule_answers?.refund_3} placeholder="三开完全不退，需收帮抢服务费加票面本金" onChange={v => update('rule_answers', { ...form.rule_answers, refund_3: v })} />
                    <RuleField label="成功率" value={form.rule_answers?.success_rate} placeholder="成功率约 80% 到 90%，不承诺百分百抢到" onChange={v => update('rule_answers', { ...form.rule_answers, success_rate: v })} />
                    <RuleField label="报价性质" value={form.rule_answers?.price_nature} placeholder="这是帮您抢票的服务费，票面本金我做链接时一起放进去" onChange={v => update('rule_answers', { ...form.rule_answers, price_nature: v })} />
                  </Section>
                </>
              ) : (
                <Section title="绑定票务模板">
                  <Field label="票务模板（绑定后不用靠标题猜艺人）">
                    <select value={form.template_id} onChange={e => update('template_id', e.target.value)}>
                      <option value="">不绑定（按标题自动识别）</option>
                      {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                    </select>
                  </Field>
                </Section>
              )}

              <div style={{ display: 'flex', gap: 8, marginTop: 20, paddingTop: 16, borderTop: '1px solid var(--border)' }}>
                <button onClick={handleSave} disabled={saving || !permission?.can_edit}
                  style={{ background: 'var(--primary)', color: '#fff' }}>
                  <Save size={14} /> {saving ? '保存中…' : '保存档案'}
                </button>
                {dirty && <span style={{ fontSize: 12, color: '#d97706', alignSelf: 'center' }}>有未保存的修改</span>}
                {permission?.can_edit === false && <span style={{ fontSize: 12, color: '#dc2626', alignSelf: 'center' }}>你没有编辑权限</span>}
              </div>
            </>
          )}
        </div>
      </div>

      {deleteTarget && (
        <ConfirmModal isOpen title="删除档案"
          message={`确定删除「${deleteTarget.name || deleteTarget.artist || deleteTarget.item_id}」吗？其关联的 ${deleteTarget.targets.length} 个商品都会失去这份档案。`}
          onConfirm={handleDelete} onCancel={() => setDeleteTarget(null)} />
      )}

      {previewOpen && (
        <Modal title="AI 将收到什么" onClose={() => setPreviewOpen(false)}>
          <pre style={{ whiteSpace: 'pre-wrap', fontSize: 13, lineHeight: 1.7, background: 'var(--bg-secondary)', padding: 16, borderRadius: 6 }}>
            {previewText}
          </pre>
        </Modal>
      )}

      {permOpen && permission && (
        <Modal title="商品档案编辑权限" onClose={() => setPermOpen(false)}>
          <p style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
            不勾选任何人 = 所有登录用户都能改（当前状态）。勾选后只有名单内用户能改。
          </p>
          {permission.users.map(u => (
            <label key={u.id} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0', cursor: 'pointer' }}>
              <input type="checkbox" checked={permission.editable_user_ids.includes(u.id)} onChange={() => togglePerm(u.id)} />
              <span>{u.username || `用户 ${u.id}`}</span>
              <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{u.role}</span>
            </label>
          ))}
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

/** 商品多选弹窗：一个商品只能属于一份档案，已被别家占用的禁用 */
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
    setPicked(prev => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }
  const confirm = () => {
    const targets = options
      .filter(o => picked.has(`${o.account_id}|${o.item_id}`))
      .map(o => ({ account_id: o.account_id, item_id: o.item_id }))
    onConfirm(targets)
  }
  return (
    <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }} onClick={onClose}>
      <div style={{ background: 'var(--bg-primary)', borderRadius: 10, padding: 24, width: 'min(720px, 92vw)', maxHeight: '85vh', display: 'flex', flexDirection: 'column' }} onClick={e => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <h2 style={{ fontSize: 16, margin: 0 }}>勾选关联商品（可多选）</h2>
          <button onClick={onClose}><X size={16} /></button>
        </div>
        <p style={{ fontSize: 12, color: 'var(--text-secondary)', margin: '0 0 10px' }}>
          已选 {picked.size} 个。灰色项已被其它档案占用，需先到那份档案里移除。
        </p>
        <input value={search} onChange={e => setSearch(e.target.value)} placeholder="搜商品标题 / ID / 账号"
          style={{ padding: '8px 10px', marginBottom: 8, boxSizing: 'border-box' }} />
        <div style={{ flex: 1, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
          {list.map(o => {
            const key = `${o.account_id}|${o.item_id}`
            const owner = ownerMap.get(key)
            return (
              <label key={key} onClick={() => toggle(key)} style={{
                display: 'flex', alignItems: 'center', gap: 10, padding: '8px 10px', cursor: owner ? 'not-allowed' : 'pointer',
                opacity: owner ? 0.45 : 1, borderBottom: '1px solid var(--border)',
              }}>
                <input type="checkbox" checked={picked.has(key)} disabled={!!owner} onChange={() => {}} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{o.title || '（无标题）'}</div>
                  <div style={{ fontSize: 11, color: 'var(--text-secondary)' }}>{o.account_name} · {o.item_id}</div>
                </div>
                {owner && <span style={{ fontSize: 11, color: '#dc2626' }}>已在「{owner}」</span>}
                {picked.has(key) && !owner && <Check size={14} color="var(--primary)" />}
              </label>
            )
          })}
          {!list.length && <div style={{ padding: 16, color: 'var(--text-secondary)', fontSize: 13 }}>没有匹配商品</div>}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 14 }}>
          <button onClick={onClose}>取消</button>
          <button onClick={confirm} style={{ background: 'var(--primary)', color: '#fff' }}>
            <Check size={14} /> 确定（{picked.size}）
          </button>
        </div>
      </div>
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div style={{ marginTop: 20 }}>
      <h3 style={{ fontSize: 14, fontWeight: 500, margin: '0 0 10px', paddingBottom: 6, borderBottom: '1px solid var(--border)' }}>{title}</h3>
      {children}
    </div>
  )
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>{label}</div>
      {children}
    </div>
  )
}

function RuleField({ label, value, placeholder, onChange }: { label: string; value?: string; placeholder?: string; onChange: (v: string) => void }) {
  return (
    <div style={{ marginBottom: 10 }}>
      <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 4 }}>{label}</div>
      <textarea value={value || ''} onChange={e => onChange(e.target.value)} placeholder={placeholder} rows={2} />
    </div>
  )
}

function TypeCard({ active, onClick, title, desc }: { active: boolean; onClick: () => void; title: string; desc: string }) {
  return (
    <div onClick={onClick} style={{ flex: 1, padding: 12, borderRadius: 8, cursor: 'pointer',
      border: `1px solid ${active ? 'var(--primary)' : 'var(--border)'}`,
      background: active ? 'var(--primary-bg)' : 'transparent' }}>
      <div style={{ fontSize: 13, fontWeight: 500 }}>{title}</div>
      <div style={{ fontSize: 11, color: 'var(--text-secondary)', marginTop: 4 }}>{desc}</div>
    </div>
  )
}

function Modal({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}
      onClick={onClose}>
      <div style={{ background: 'var(--bg-primary)', borderRadius: 10, padding: 24, width: 'min(640px, 90vw)', maxHeight: '85vh', overflowY: 'auto' }}
        onClick={e => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
          <h2 style={{ fontSize: 16, margin: 0 }}>{title}</h2>
          <button onClick={onClose}><X size={16} /></button>
        </div>
        {children}
      </div>
    </div>
  )
}
