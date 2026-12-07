/**
 * 政策知识库页
 *
 * 只服务「条款类」问答：取票、改期、退票、实名、位置随机、发票、儿童票。
 * 价格一律走票务精确查库，所以问题里出现价格意图时这里检索故意不命中。
 *
 * 支持：条款列表（分类 / 关键词 / 答案 / 优先级 / 启用开关）、新增、编辑、删除、保存，
 * 以及「试一下检索」调 match 接口看命中结果。
 * 说完改完都要点右上角「保存」才会写入后端（管理员权限）。
 */
import { useEffect, useState } from 'react'
import {
  AlertCircle,
  BookMarked,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import {
  getPolicyKb,
  matchPolicy,
  savePolicyKb,
  type PolicyKbItem,
  type PolicyMatchHit,
} from '@/api/policyKb'
import { useAuthStore } from '@/store/authStore'
import { useUIStore } from '@/store/uiStore'
import { getApiErrorMessage } from '@/utils/request'

interface EditorState {
  index: number | null // null = 新增
  id: string
  category: string
  keywordsText: string
  answer: string
  priority: number
  enabled: boolean
}

const PRIORITY_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

const createLocalId = (): string =>
  `policy-local-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

const splitKeywords = (text: string): string[] =>
  text
    .split(/[,，、\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)

/** 404 时后端可能还没重启加载新路由，给一句能看懂的话 */
const friendlyError = (reason: unknown, fallback: string): string => {
  const message = getApiErrorMessage(reason, fallback)
  if (message === 'Not Found') return '后端接口尚未生效（404），等后端服务重启后再试'
  return message
}

export function PolicyKb() {
  const { addToast } = useUIStore()
  const { user } = useAuthStore()
  const isAdmin = Boolean(user?.is_admin)

  const [items, setItems] = useState<PolicyKbItem[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [editor, setEditor] = useState<EditorState | null>(null)
  const [deleteIndex, setDeleteIndex] = useState<number | null>(null)

  const [question, setQuestion] = useState('')
  const [matching, setMatching] = useState(false)
  const [matches, setMatches] = useState<PolicyMatchHit[] | null>(null)
  const [matchError, setMatchError] = useState('')

  const load = async () => {
    setLoading(true)
    try {
      const list = await getPolicyKb()
      setItems(list)
      setError('')
    } catch (reason) {
      setItems([])
      setError(friendlyError(reason, '加载政策知识库失败'))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const openAdd = () => {
    setEditor({
      index: null,
      id: createLocalId(),
      category: '',
      keywordsText: '',
      answer: '',
      priority: 5,
      enabled: true,
    })
  }

  const openEdit = (index: number) => {
    const item = items[index]
    if (!item) return
    setEditor({
      index,
      id: item.id,
      category: item.category,
      keywordsText: item.keywords.join('、'),
      answer: item.answer,
      priority: item.priority,
      enabled: item.enabled,
    })
  }

  const commitEditor = () => {
    if (!editor) return
    const answer = editor.answer.trim()
    const keywords = splitKeywords(editor.keywordsText)
    if (!answer) {
      addToast({ type: 'warning', message: '答案不能为空' })
      return
    }
    if (keywords.length === 0) {
      addToast({ type: 'warning', message: '关键词至少填一个，用逗号或顿号分隔' })
      return
    }
    const next: PolicyKbItem = {
      id: editor.id,
      category: editor.category.trim() || '其他',
      keywords,
      answer,
      priority: editor.priority,
      enabled: editor.enabled,
    }
    if (editor.index === null) {
      setItems((prev) => [...prev, next])
    } else {
      setItems((prev) => prev.map((item, index) => (index === editor.index ? next : item)))
    }
    setEditor(null)
    addToast({ type: 'success', message: '已加入列表，记得点右上角「保存」' })
  }

  const toggleEnabled = (index: number) => {
    setItems((prev) =>
      prev.map((item, i) => (i === index ? { ...item, enabled: !item.enabled } : item)),
    )
  }

  const doDelete = () => {
    if (deleteIndex === null) return
    setItems((prev) => prev.filter((_, index) => index !== deleteIndex))
    setDeleteIndex(null)
  }

  const handleSave = async () => {
    if (items.length === 0) {
      addToast({ type: 'warning', message: '至少保留 1 条条款；不想用某条就把开关关掉' })
      return
    }
    const invalid = items.find((item) => !item.answer.trim() || item.keywords.length === 0)
    if (invalid) {
      addToast({
        type: 'warning',
        message: `条款「${invalid.category || invalid.id}」缺少答案或关键词，请先补全`,
      })
      return
    }
    setSaving(true)
    try {
      const saved = await savePolicyKb(items)
      setItems(saved)
      setError('')
      addToast({ type: 'success', message: `已保存 ${saved.length} 条条款` })
    } catch (reason) {
      addToast({ type: 'error', message: friendlyError(reason, '保存政策知识库失败') })
    } finally {
      setSaving(false)
    }
  }

  const handleMatch = async () => {
    const text = question.trim()
    if (!text) {
      addToast({ type: 'warning', message: '先输入一句话再试检索' })
      return
    }
    setMatching(true)
    setMatchError('')
    try {
      const hits = await matchPolicy(text)
      setMatches(hits)
    } catch (reason) {
      setMatches(null)
      setMatchError(friendlyError(reason, '检索失败'))
    } finally {
      setMatching(false)
    }
  }

  return (
    <div className="page-container space-y-4">
      {/* 页头 */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold flex items-center gap-2 text-slate-800 dark:text-slate-100">
            <BookMarked className="w-5 h-5 text-violet-500" /> 政策知识库
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
            只回答条款类问题（取票、改期、退票、实名、位置随机、发票、儿童票）。价格必须走票务精确查库，
            这里刻意不参与价格匹配，避免拿条款编价格。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={openAdd} className="btn-ios-secondary flex items-center gap-1.5">
            <Plus className="w-4 h-4" /> 新增条款
          </button>
          <button onClick={() => void load()} className="btn-ios-secondary flex items-center gap-1.5">
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} /> 刷新
          </button>
          <button
            onClick={handleSave}
            disabled={saving || loading || !isAdmin}
            className="btn-ios-primary flex items-center gap-1.5 disabled:opacity-50"
            title={isAdmin ? '' : '仅管理员可保存'}
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>

      {!isAdmin && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 dark:border-amber-900/40 dark:bg-amber-900/20 px-4 py-2.5 text-xs text-amber-700 dark:text-amber-300">
          当前账号不是管理员：可以查看和试检索，保存会被后端拒绝。
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900/40 dark:bg-rose-900/20 px-4 py-3 text-sm text-rose-600 dark:text-rose-300">
          <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
          <span className="flex-1">{error}</span>
        </div>
      )}

      {/* 条款列表 */}
      <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
        <div className="flex items-center justify-between px-4 py-3 border-b border-slate-100 dark:border-slate-700">
          <span className="text-sm font-medium text-slate-700 dark:text-slate-200">
            条款列表
          </span>
          <span className="text-xs text-slate-400">
            {loading ? '加载中…' : `共 ${items.length} 条，启用 ${items.filter((item) => item.enabled).length} 条`}
          </span>
        </div>

        {loading ? (
          <div className="flex items-center justify-center py-12">
            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
            <span className="ml-3 text-sm text-slate-500 dark:text-slate-400">加载中…</span>
          </div>
        ) : items.length === 0 ? (
          <div className="px-4 py-10 text-center text-sm text-slate-400">
            还没有条款。点「新增条款」加一条（答案 + 关键词），再点「保存」。
          </div>
        ) : (
          <div className="divide-y divide-slate-100 dark:divide-slate-700">
            {items.map((item, index) => (
              <div key={`${item.id}-${index}`} className="px-4 py-3 flex items-start gap-3">
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 mb-1.5">
                    <span className="text-xs px-2 py-0.5 rounded-full bg-violet-100 text-violet-600 dark:bg-violet-900/40 dark:text-violet-300">
                      {item.category}
                    </span>
                    <span className="text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-500">
                      优先级 {item.priority}
                    </span>
                    {!item.enabled && (
                      <span className="text-[11px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-400">
                        已停用
                      </span>
                    )}
                    <span className="text-[11px] text-slate-400 truncate max-w-[16rem]">
                      关键词：{item.keywords.join('、')}
                    </span>
                  </div>
                  <p className="text-sm text-slate-700 dark:text-slate-200 break-all leading-relaxed">
                    {item.answer}
                  </p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    onClick={() => toggleEnabled(index)}
                    title={item.enabled ? '点击停用' : '点击启用'}
                    className={`relative w-9 h-5 rounded-full transition-colors ${
                      item.enabled ? 'bg-green-500' : 'bg-slate-300 dark:bg-slate-600'
                    }`}
                  >
                    <span
                      className={`absolute top-0.5 w-4 h-4 rounded-full bg-white shadow transition-all ${
                        item.enabled ? 'left-[1.1rem]' : 'left-0.5'
                      }`}
                    />
                  </button>
                  <button
                    onClick={() => openEdit(index)}
                    className="p-1.5 rounded hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-500"
                    title="编辑"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                  </button>
                  <button
                    onClick={() => setDeleteIndex(index)}
                    className="p-1.5 rounded hover:bg-rose-50 text-rose-500 dark:hover:bg-rose-900/30"
                    title="删除"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 试一下检索 */}
      <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
        <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700">
          <span className="text-sm font-medium text-slate-700 dark:text-slate-200">
            试一下检索
          </span>
          <span className="ml-2 text-xs text-slate-400">
            用真实客户问法试试，看会命中哪条（只匹配启用中的条款）
          </span>
        </div>
        <div className="px-4 py-3 space-y-3">
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') void handleMatch()
              }}
              placeholder="例如：可以改期吗？ / 怎么取票 / 要身份证吗"
              className="input-ios flex-1 text-sm"
              maxLength={500}
            />
            <button
              onClick={handleMatch}
              disabled={matching}
              className="btn-ios-primary flex items-center justify-center gap-1.5 disabled:opacity-50"
            >
              <Search className={`w-4 h-4 ${matching ? 'animate-pulse' : ''}`} />
              {matching ? '检索中…' : '检索'}
            </button>
          </div>

          {matchError && (
            <p className="text-sm text-rose-500">检索失败：{matchError}</p>
          )}

          {matches !== null && !matchError && (
            matches.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-300 dark:border-slate-600 px-3 py-4 text-sm text-slate-400">
                没有命中任何条款。命中不了通常是：问题是价格类（价格走票务查库，这里故意不答），
                或者问题里没有出现条款的关键词。
              </div>
            ) : (
              <div className="space-y-2">
                {matches.map((hit, index) => (
                  <div
                    key={`${hit.id}-${index}`}
                    className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-700/40 px-3 py-2.5"
                  >
                    <div className="flex items-center gap-2 mb-1">
                      <span className="text-xs px-2 py-0.5 rounded-full bg-violet-100 text-violet-600 dark:bg-violet-900/40 dark:text-violet-300">
                        {hit.category}
                      </span>
                      <span className="text-[11px] text-slate-400">得分 {hit.score}</span>
                    </div>
                    <p className="text-sm text-slate-700 dark:text-slate-200 break-all">
                      {hit.answer}
                    </p>
                  </div>
                ))}
              </div>
            )
          )}
        </div>
      </div>

      {/* 编辑器 */}
      {editor && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
          onClick={() => setEditor(null)}
        >
          <div
            className="bg-white dark:bg-slate-800 rounded-xl w-full max-w-lg p-4 space-y-3"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="text-base font-medium text-slate-800 dark:text-slate-100">
              {editor.index === null ? '新增条款' : '编辑条款'}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="input-label">分类</label>
                <input
                  value={editor.category}
                  onChange={(event) => setEditor({ ...editor, category: event.target.value })}
                  className="input-ios text-sm"
                  placeholder="如：退票 / 改期 / 取票方式"
                  maxLength={40}
                />
              </div>
              <div>
                <label className="input-label">优先级（越大越优先）</label>
                <select
                  value={editor.priority}
                  onChange={(event) =>
                    setEditor({ ...editor, priority: Number(event.target.value) })
                  }
                  className="input-ios text-sm"
                >
                  {PRIORITY_OPTIONS.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="input-label">关键词（逗号或顿号分隔）</label>
              <input
                value={editor.keywordsText}
                onChange={(event) => setEditor({ ...editor, keywordsText: event.target.value })}
                className="input-ios text-sm"
                placeholder="退票、退款、能退吗"
              />
            </div>
            <div>
              <label className="input-label">答案（尽量短，20~60 字，不要写具体价格）</label>
              <textarea
                value={editor.answer}
                onChange={(event) => setEditor({ ...editor, answer: event.target.value })}
                className="input-ios h-24 resize-none text-sm"
                placeholder="退票要看场次和出票方规则，我先帮你问清楚再答复。"
                maxLength={200}
              />
              <p className="text-[11px] text-slate-400 mt-1">
                已输入 {editor.answer.length}/200 字。写成本、进价、同行价会被客户看到，不要写。
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={editor.enabled}
                onChange={(event) => setEditor({ ...editor, enabled: event.target.checked })}
              />
              启用这条条款
            </label>
            <div className="flex justify-end gap-2 pt-1">
              <button onClick={() => setEditor(null)} className="btn-ios-secondary">
                取消
              </button>
              <button onClick={commitEditor} className="btn-ios-primary">
                确定
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmModal
        isOpen={deleteIndex !== null}
        title="删除条款"
        message="确定删除这条条款？删完记得点右上角「保存」才会生效。"
        type="danger"
        onConfirm={doDelete}
        onCancel={() => setDeleteIndex(null)}
      />
    </div>
  )
}
