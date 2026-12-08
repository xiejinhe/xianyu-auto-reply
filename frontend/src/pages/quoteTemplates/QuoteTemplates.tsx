/**
 * 话术模板管理页
 *
 * 不接 AI 时，问价由票务算价、这里的话术发出去。价格由系统填进 {core}，
 * 模板只负责"怎么说"，所以怎么改都不会改错价。
 */
import { useEffect, useState } from 'react'
import { RefreshCw, Plus, MessageSquareQuote, Pencil, Trash2, Copy, Info } from 'lucide-react'
import {
  getQuoteTemplates, saveQuoteTemplates,
  type QuoteTemplateItem, type QuoteTemplateResponse,
} from '@/api/quoteTemplates'
import { getAccountDetails } from '@/api/accounts'
import { useUIStore } from '@/store/uiStore'
import { Select } from '@/components/common/Select'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import { getApiErrorMessage } from '@/utils/request'

type EditorState = {
  index: number | null // null = 新增
  level: string
  scene: string
  content: string
}

const EMPTY_EDITOR: EditorState = { index: null, level: 'yes', scene: 'general', content: '' }

export function QuoteTemplates() {
  const { addToast } = useUIStore()
  const [accounts, setAccounts] = useState<Array<{ id: string; remark?: string }>>([])
  const [accountId, setAccountId] = useState('')
  const [data, setData] = useState<QuoteTemplateResponse | null>(null)
  const [items, setItems] = useState<QuoteTemplateItem[]>([])
  const [mode, setMode] = useState<'extend' | 'replace'>('extend')
  const [tab, setTab] = useState('yes')
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editor, setEditor] = useState<EditorState | null>(null)
  const [deleteIndex, setDeleteIndex] = useState<number | null>(null)

  useEffect(() => {
    getAccountDetails()
      .then((rows: any) => {
        const list = Array.isArray(rows) ? rows : rows?.data || []
        const mapped = list.map((a: any) => ({ id: a.id, remark: a.remark || a.display_name }))
        setAccounts(mapped)
        if (!accountId && mapped.length) setAccountId(mapped[0].id)
      })
      .catch(() => setAccounts([]))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!accountId) return
    load(accountId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId])

  const load = async (id: string) => {
    setLoading(true)
    try {
      const res = await getQuoteTemplates(id)
      setData(res)
      setItems(res.items || [])
      setMode(res.mode || 'extend')
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '加载失败') })
    } finally {
      setLoading(false)
    }
  }

  const accountOptions = accounts.map((a) => ({ value: a.id, label: a.remark ? `${a.remark}（${a.id}）` : a.id }))
  const levelOptions = data?.levels || []
  const sceneOptions = data?.scenes || []

  const currentLevelItems = items
    .map((it, idx) => ({ it, idx }))
    .filter(({ it }) => it.level === tab)

  const builtinForLevel = data?.builtin?.[tab] || {}

  const openAdd = () => setEditor({ ...EMPTY_EDITOR, level: tab })

  const openEdit = (idx: number) => {
    const it = items[idx]
    setEditor({ index: idx, level: it.level, scene: it.scene, content: it.content })
  }

  const copyBuiltin = (content: string, scene: string) => {
    setEditor({ index: null, level: tab, scene, content })
  }

  const commitEditor = () => {
    if (!editor) return
    const content = editor.content.trim()
    if (!content) {
      addToast({ type: 'warning', message: '内容不能为空' })
      return
    }
    const next: QuoteTemplateItem = {
      level: editor.level, scene: editor.scene, content, enabled: true,
    }
    if (editor.index === null) {
      setItems([...items, next])
    } else {
      const copy = [...items]
      copy[editor.index] = { ...copy[editor.index], ...next, enabled: copy[editor.index].enabled }
      setItems(copy)
    }
    setEditor(null)
  }

  const toggleEnabled = (idx: number) => {
    const copy = [...items]
    copy[idx] = { ...copy[idx], enabled: !copy[idx].enabled }
    setItems(copy)
  }

  const doDelete = () => {
    if (deleteIndex === null) return
    setItems(items.filter((_, i) => i !== deleteIndex))
    setDeleteIndex(null)
  }

  const handleSave = async () => {
    if (!accountId) return
    setSaving(true)
    try {
      const r = await saveQuoteTemplates(accountId, { mode, items })
      if (r.success) {
        addToast({ type: 'success', message: r.message || '已保存' })
        await load(accountId)
      } else {
        addToast({ type: 'error', message: r.message || '保存失败' })
      }
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '保存失败') })
    } finally {
      setSaving(false)
    }
  }

  const needsCore = editor ? (editor.level === 'yes' || editor.level === 'maybe') && editor.scene === 'general' : false
  const isYesTail = editor ? editor.level === 'yes' && editor.scene !== 'general' && !editor.content.includes('{core}') : false
  const insertCore = () => {
    if (!editor) return
    setEditor({ ...editor, content: `${editor.content}{core}` })
  }

  return (
    <div className="page-container space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold flex items-center gap-2">
            <MessageSquareQuote className="w-5 h-5 text-violet-500" /> AI 关闭时用的报价话术
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            客户问价时，价格由票务算好填进 {'{core}'}；这里只决定"怎么说"，怎么改都不会改错价。
          </p>
          <p className="text-xs text-amber-600 dark:text-amber-400 mt-1">
            只有「客服工作方式」选「只报价，不接 AI」时才用这里的模板；
            AI 开着的时候走的是「AI 话术」那一套，改这里不会生效。
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button onClick={() => accountId && load(accountId)} className="btn-ios-secondary flex items-center gap-1.5 whitespace-nowrap">
            <RefreshCw className="w-4 h-4" /> 刷新
          </button>
          <button onClick={handleSave} disabled={saving || !accountId} className="btn-ios-primary flex items-center gap-1.5">
            {saving ? '保存中…' : '保存模板'}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-slate-500">账号</span>
        <div className="w-64">
          <Select options={accountOptions} value={accountId} onChange={setAccountId} />
        </div>
        <div className="flex items-center gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 p-1">
          {([
            { v: 'extend', t: '内置 + 我的' },
            { v: 'replace', t: '只用我的' },
          ] as const).map((o) => (
            <button
              key={o.v}
              onClick={() => setMode(o.v)}
              className={`px-3 py-1.5 text-xs rounded-md transition-colors ${
                mode === o.v
                  ? 'bg-white dark:bg-slate-700 shadow-sm font-medium text-slate-800 dark:text-slate-100'
                  : 'text-slate-500'
              }`}
            >
              {o.t}
            </button>
          ))}
        </div>
        <span className="text-xs text-slate-400">
          {loading ? '加载中…' : `自定义 ${items.length} 条${mode === 'replace' ? '（没配的档位会自动回退内置，不会没话说）' : ''}`}
        </span>
      </div>

      <div className="flex items-center gap-1 border-b border-slate-200 dark:border-slate-700">
        {levelOptions.map((lv) => {
          const count = items.filter((i) => i.level === lv.value).length
          return (
            <button
              key={lv.value}
              onClick={() => setTab(lv.value)}
              className={`px-3 py-2 text-sm -mb-px border-b-2 transition-colors ${
                tab === lv.value
                  ? 'border-violet-500 text-violet-600 dark:text-violet-300 font-medium'
                  : 'border-transparent text-slate-500'
              }`}
            >
              {lv.label}
              {count > 0 && (
                <span className="ml-1 text-[11px] px-1.5 py-0.5 rounded-full bg-violet-100 text-violet-600 dark:bg-violet-900/40 dark:text-violet-300">
                  {count}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {tab === 'near' ? (
        <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-4 text-sm text-slate-500 flex items-start gap-2">
          <Info className="w-4 h-4 mt-0.5 shrink-0" />
          <span>
            「只有相近位置」的回复结构特殊（票务会说"您要的X没有，Y有…"），改写容易丢价格，
            系统直接原样发，不支持自定义。想改这类说法，请在票务侧调整报价文案。
          </span>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-100 dark:border-slate-700">
              <div className="text-sm font-medium">我的模板</div>
              <button onClick={openAdd} className="btn-ios-secondary text-xs flex items-center gap-1">
                <Plus className="w-3.5 h-3.5" /> 新增
              </button>
            </div>
            {currentLevelItems.length === 0 ? (
              <div className="px-4 py-8 text-center text-sm text-slate-400">
                还没有自定义模板，下面内置的可以直接用，也可以点「复制」改成自己的说法。
              </div>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-700">
                {currentLevelItems.map(({ it, idx }) => (
                  <div key={idx} className="px-4 py-3 flex items-start gap-3">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-500">
                          {sceneOptions.find((s) => s.value === it.scene)?.label || it.scene}
                        </span>
                        {!it.enabled && (
                          <span className="text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-400">
                            已停用
                          </span>
                        )}
                        {!it.content.includes('{core}') && (it.level === 'maybe' || (it.level === 'yes' && it.scene === 'general')) && (
                          <span className="text-[11px] px-1.5 py-0.5 rounded bg-rose-50 text-rose-600 dark:bg-rose-900/30 dark:text-rose-400">
                            缺少 {'{core}'}，会存不进去
                          </span>
                        )}
                        {!it.content.includes('{core}') && it.level === 'yes' && it.scene !== 'general' && (
                          <span className="text-[11px] px-1.5 py-0.5 rounded bg-sky-50 text-sky-600 dark:bg-sky-900/30 dark:text-sky-400">
                            补充句
                          </span>
                        )}
                      </div>
                      <p className="text-sm text-slate-700 dark:text-slate-200 break-all">{it.content}</p>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button onClick={() => toggleEnabled(idx)} className="text-xs px-2 py-1 rounded hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-500">
                        {it.enabled ? '停用' : '启用'}
                      </button>
                      <button onClick={() => openEdit(idx)} className="p-1.5 rounded hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-500">
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button onClick={() => setDeleteIndex(idx)} className="p-1.5 rounded hover:bg-rose-50 text-rose-500 dark:hover:bg-rose-900/30">
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
            <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700 flex items-center gap-2">
              <span className="text-sm font-medium">内置模板</span>
              <span className="text-xs text-slate-400">只读；点「复制」可以改成自己的</span>
            </div>
            <div className="p-4 space-y-4">
              {Object.entries(builtinForLevel).map(([scene, list]) => (
                <div key={scene}>
                  <div className="text-xs text-slate-400 mb-1.5">
                    {sceneOptions.find((s) => s.value === scene)?.label || scene}
                    {tab === 'yes' && scene !== 'general' && (
                      <span className="ml-1 text-slate-400">（补充句，接在报价后面）</span>
                    )}
                  </div>
                  <div className="space-y-1">
                    {(list as string[]).map((content, i) => (
                      <div key={i} className="flex items-start gap-2 text-sm text-slate-600 dark:text-slate-300">
                        <span className="text-slate-300 dark:text-slate-600 select-none">·</span>
                        <span className="flex-1 break-all">{content}</span>
                        <button
                          onClick={() => copyBuiltin(content, scene)}
                          className="text-[11px] px-1.5 py-0.5 rounded text-violet-500 hover:bg-violet-50 dark:hover:bg-violet-900/30 flex items-center gap-0.5 shrink-0"
                        >
                          <Copy className="w-3 h-3" /> 复制
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
              {Object.keys(builtinForLevel).length === 0 && (
                <p className="text-sm text-slate-400">这一档没有内置模板。</p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 编辑器 */}
      {editor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={() => setEditor(null)}>
          <div className="bg-white dark:bg-slate-800 rounded-xl w-full max-w-lg p-4 space-y-3" onClick={(e) => e.stopPropagation()}>
            <div className="text-base font-medium">{editor.index === null ? '新增模板' : '编辑模板'}</div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="input-label">档位</label>
                <Select
                  options={levelOptions}
                  value={editor.level}
                  onChange={(v) => setEditor({ ...editor, level: v })}
                />
              </div>
              <div>
                <label className="input-label">适用问法</label>
                <Select
                  options={sceneOptions}
                  value={editor.scene}
                  onChange={(v) => setEditor({ ...editor, scene: v })}
                />
              </div>
            </div>
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="input-label mb-0">内容</label>
                <button onClick={insertCore} className="text-[11px] px-2 py-1 rounded bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300">
                  插入 {'{core}'}
                </button>
              </div>
              <textarea
                value={editor.content}
                onChange={(e) => setEditor({ ...editor, content: e.target.value })}
                className="input-ios h-24 resize-none text-sm"
                placeholder="有的，{core}，要的话我帮您留。"
              />
              <p className="text-[11px] text-slate-400 mt-1 leading-relaxed">
                {'{core}'} 会被替换成票务给的"位置 + 票面 + 价格"，原样不动。
                {needsCore ? ' 这一档必须包含 {core}，否则报价会丢，保存会被拒绝。' : ''}
                {isYesTail ? ' 不带 {core} 时按"补充句"处理，会接在报价后面说（适合连座、单张这类）。' : ''}
                {editor.level === 'no' ? ' 没票的模板不能出现价格。' : ''}
                不能写成本、进价、同行价等内部信息。
              </p>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button onClick={() => setEditor(null)} className="btn-ios-secondary">取消</button>
              <button onClick={commitEditor} className="btn-ios-primary">确定</button>
            </div>
          </div>
        </div>
      )}

      <ConfirmModal
        isOpen={deleteIndex !== null}
        title="删除模板"
        message="确定删除这条话术？删完记得点右上角「保存模板」才会生效。"
        onConfirm={doDelete}
        onCancel={() => setDeleteIndex(null)}
      />
    </div>
  )
}
