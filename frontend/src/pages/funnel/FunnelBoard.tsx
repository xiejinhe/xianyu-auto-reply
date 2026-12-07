/**
 * 数据看板页（询价漏斗）
 *
 * 展示：核心数字卡片（报价总数 / 已报价 / 被拦 / 成交 / 估算毛利）、按天趋势、
 * 按档位分布、按模板 Top、闸门拦截原因 Top，底部展示后端给的统计口径说明。
 *
 * 只读页面：接口空数据、报错都有兜底展示，不白屏。
 */
import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  AlertCircle,
  CheckCircle2,
  Coins,
  MessageSquareQuote,
  RefreshCw,
  ShieldAlert,
  ShoppingCart,
} from 'lucide-react'
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { getAccountDetails } from '@/api/accounts'
import { getFunnelStats, type FunnelStats } from '@/api/funnel'
import { useUIStore } from '@/store/uiStore'
import { getApiErrorMessage } from '@/utils/request'

/** 404 时后端可能还没重启加载新路由，给一句能看懂的话 */
const friendlyError = (reason: unknown, fallback: string): string => {
  const message = getApiErrorMessage(reason, fallback)
  if (message === 'Not Found') return '后端接口尚未生效（404），等后端服务重启后再试'
  return message
}

/** 天数选项 */
const DAY_OPTIONS = [
  { value: 7, label: '近 7 天' },
  { value: 14, label: '近 14 天' },
  { value: 30, label: '近 30 天' },
] as const

/** 档位中文名（与后端 LEVEL_LABELS 保持一致） */
const LEVEL_LABELS: Record<string, string> = {
  yes: '确定有票',
  maybe: '需要确认',
  no: '暂时没票',
  near: '只有相近位置',
}

type CardColor = 'primary' | 'success' | 'warning' | 'info' | 'purple'

const CARD_COLORS: Record<CardColor, string> = {
  primary: 'bg-blue-100 text-blue-600 dark:bg-blue-900/30 dark:text-blue-400',
  success: 'bg-green-100 text-green-600 dark:bg-green-900/30 dark:text-green-400',
  warning: 'bg-amber-100 text-amber-600 dark:bg-amber-900/30 dark:text-amber-400',
  info: 'bg-cyan-100 text-cyan-600 dark:bg-cyan-900/30 dark:text-cyan-400',
  purple: 'bg-purple-100 text-purple-600 dark:bg-purple-900/30 dark:text-purple-400',
}

interface MetricCard {
  icon: typeof MessageSquareQuote
  label: string
  value: string
  hint?: string
  color: CardColor
}

/** 条形列表：按最大值算宽度，纯 CSS，不引入额外图表依赖 */
function RatioBarList({
  rows,
  emptyText,
}: {
  rows: Array<{ label: string; value: number; extra?: string }>
  emptyText: string
}) {
  if (rows.length === 0) {
    return <p className="px-4 py-6 text-center text-sm text-slate-400">{emptyText}</p>
  }
  const maxValue = Math.max(1, ...rows.map((row) => row.value))
  return (
    <div className="px-4 py-3 space-y-2">
      {rows.map((row, index) => (
        <div key={`${row.label}-${index}`} className="space-y-1">
          <div className="flex items-center justify-between gap-3 text-xs">
            <span className="text-slate-600 dark:text-slate-300 truncate" title={row.label}>
              {row.label}
            </span>
            <span className="text-slate-500 dark:text-slate-400 shrink-0">
              {row.value}
              {row.extra ? `（${row.extra}）` : ''}
            </span>
          </div>
          <div className="h-1.5 rounded-full bg-slate-100 dark:bg-slate-700 overflow-hidden">
            <div
              className="h-full rounded-full bg-blue-500/80 dark:bg-blue-400/80"
              style={{ width: `${Math.max(2, Math.round((row.value / maxValue) * 100))}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  )
}

export function FunnelBoard() {
  const { addToast } = useUIStore()
  const [days, setDays] = useState<number>(7)
  const [accountId, setAccountId] = useState('')
  const [accounts, setAccounts] = useState<Array<{ id: string; label: string }>>([])
  const [stats, setStats] = useState<FunnelStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    getAccountDetails()
      .then((rows) => {
        const mapped = (Array.isArray(rows) ? rows : [])
          .filter((row) => Boolean(row?.id))
          .map((row) => ({
            id: row.id,
            label: `${row.note || row.id}${row.enabled ? '' : '（已禁用）'}`,
          }))
        setAccounts(mapped)
      })
      .catch(() => setAccounts([]))
  }, [])

  useEffect(() => {
    let cancelled = false
    const load = async (silent: boolean) => {
      if (silent) setRefreshing(true)
      else setLoading(true)
      try {
        const result = await getFunnelStats({ days, accountId })
        if (cancelled) return
        setStats(result)
        setError('')
      } catch (reason) {
        if (cancelled) return
        setStats(null)
        setError(friendlyError(reason, '加载数据看板失败'))
      } finally {
        if (!cancelled) {
          setLoading(false)
          setRefreshing(false)
        }
      }
    }
    void load(false)
    return () => {
      cancelled = true
    }
  }, [days, accountId])

  const reload = async () => {
    setRefreshing(true)
    try {
      const result = await getFunnelStats({ days, accountId })
      setStats(result)
      setError('')
    } catch (reason) {
      setStats(null)
      setError(friendlyError(reason, '加载数据看板失败'))
      addToast({ type: 'error', message: friendlyError(reason, '加载数据看板失败') })
    } finally {
      setRefreshing(false)
    }
  }

  const totals = stats?.totals
  const cards: MetricCard[] = [
    {
      icon: MessageSquareQuote,
      label: '报价总数（询价次数）',
      value: String(totals?.quotes ?? 0),
      color: 'primary',
      hint: '所选区间累计',
    },
    {
      icon: CheckCircle2,
      label: '已报价（确定有票）',
      value: String(totals?.quoted_yes ?? 0),
      color: 'success',
      hint: `其它档位 ${totals?.quoted_other ?? 0} 次`,
    },
    {
      icon: ShieldAlert,
      label: '被拦（未发出）',
      value: String(totals?.blocked ?? 0),
      color: 'warning',
      hint: '闸门判定为拦截',
    },
    {
      icon: ShoppingCart,
      label: '成交',
      value: String(totals?.orders ?? 0),
      color: 'info',
      hint: '已回填订单号',
    },
    {
      icon: Coins,
      label: '估算毛利（元）',
      value: Number(totals?.gross_profit ?? 0).toFixed(2),
      color: 'purple',
      hint: '仅算有成本价的报价',
    },
  ]

  const trendData = (stats?.by_day ?? []).map((row) => ({
    date: row.date ? row.date.slice(5) : '',
    询价: row.count,
    已报价: row.quoted,
    拦截: row.blocked,
  }))

  const hasAnyData = Boolean(totals && (totals.quotes > 0 || totals.blocked > 0))

  const levelRows = (stats?.by_level ?? []).map((row) => ({
    label: LEVEL_LABELS[row.level] || row.level || '未记录档位',
    value: row.count,
  }))

  const templateRows = [...(stats?.by_template ?? [])]
    .sort((a, b) => b.count - a.count)
    .slice(0, 10)
    .map((row) => ({
      label: row.template_id || '未记录模板',
      value: row.count,
      extra: `报价 ${row.quoted}`,
    }))

  const blockRows = [...(stats?.block_reasons ?? [])]
    .sort((a, b) => b.count - a.count)
    .slice(0, 10)
    .map((row) => ({
      label: row.reason || '未记录原因',
      value: row.count,
    }))

  return (
    <div className="page-container space-y-4">
      {/* 页头 + 筛选 */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 bg-white dark:bg-slate-800 rounded-xl p-4 shadow-sm border border-slate-200 dark:border-slate-700">
        <div>
          <h1 className="text-xl font-semibold flex items-center gap-2 text-slate-800 dark:text-slate-100">
            <MessageSquareQuote className="w-5 h-5 text-blue-500" /> 数据看板
          </h1>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
            从「客户询价」到「报出」「下单」的转化情况，被闸门拦下的询价单独统计。
            {stats?.range?.from ? ` 统计区间：${stats.range.from} ~ ${stats.range.to}` : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex rounded-md overflow-hidden border border-slate-300 dark:border-slate-600">
            {DAY_OPTIONS.map((option) => (
              <button
                key={option.value}
                onClick={() => setDays(option.value)}
                className={`px-3 py-1.5 text-sm transition-colors ${
                  days === option.value
                    ? 'bg-blue-500 text-white'
                    : 'bg-white dark:bg-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-600'
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>
          <select
            value={accountId}
            onChange={(event) => setAccountId(event.target.value)}
            className="px-3 py-1.5 text-sm border border-slate-300 dark:border-slate-600 rounded-md bg-white dark:bg-slate-700 text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-blue-500 max-w-[16rem]"
          >
            <option value="">全部账号</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {account.label}
              </option>
            ))}
          </select>
          <button
            onClick={reload}
            disabled={loading || refreshing}
            className="btn-ios-secondary flex items-center gap-1.5 disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${refreshing ? 'animate-spin' : ''}`} /> 刷新
          </button>
        </div>
      </div>

      {/* 报错兜底 */}
      {error && (
        <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900/40 dark:bg-rose-900/20 px-4 py-3 text-sm text-rose-600 dark:text-rose-300">
          <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
          <div className="flex-1">
            <p>数据加载失败：{error}</p>
            <p className="text-xs text-rose-500/80 dark:text-rose-300/70 mt-1">
              可能是后端接口未就绪或登录状态过期，点右上角「刷新」重试。
            </p>
          </div>
        </div>
      )}

      {loading && !stats ? (
        <div className="flex items-center justify-center py-16 bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
          <span className="ml-3 text-sm text-slate-500 dark:text-slate-400">加载中…</span>
        </div>
      ) : (
        <>
          {/* 核心数字卡片 */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3 sm:gap-4">
            {cards.map((card, index) => {
              const Icon = card.icon
              return (
                <motion.div
                  key={card.label}
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: index * 0.04, duration: 0.25 }}
                  className="flex items-center gap-3 p-3 sm:p-4 rounded-xl border border-slate-100 dark:border-slate-700 bg-white dark:bg-slate-800 shadow-sm"
                >
                  <div
                    className={`w-11 h-11 flex items-center justify-center rounded-full shrink-0 ${CARD_COLORS[card.color]}`}
                  >
                    <Icon className="w-5 h-5" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-xl font-bold text-slate-800 dark:text-slate-100 truncate">
                      {card.value}
                    </p>
                    <p
                      className="text-xs text-slate-500 dark:text-slate-400 truncate"
                      title={card.label}
                    >
                      {card.label}
                    </p>
                    {card.hint && (
                      <p className="text-[11px] text-slate-400 dark:text-slate-500 truncate">
                        {card.hint}
                      </p>
                    )}
                  </div>
                </motion.div>
              )
            })}
          </div>

          {!hasAnyData && !error && (
            <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-600 px-4 py-6 text-center text-sm text-slate-400">
              所选区间还没有询价记录。等客户问价后这里会自动有数据；也可以换「近 14 / 30 天」或切换账号看看。
            </div>
          )}

          {/* 按天趋势 */}
          <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-100 dark:border-slate-700">
              <span className="text-sm font-medium text-slate-700 dark:text-slate-200">
                按天趋势
              </span>
              <span className="text-xs text-slate-400">柱=询价次数，折线=拦截次数</span>
            </div>
            <div className="px-2 py-3">
              {trendData.length === 0 ? (
                <p className="px-4 py-8 text-center text-sm text-slate-400">暂无按天数据</p>
              ) : (
                <div className="w-full h-[260px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={trendData} margin={{ top: 8, right: 16, bottom: 0, left: -12 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                      <XAxis dataKey="date" tick={{ fontSize: 11 }} tickLine={false} />
                      <YAxis tick={{ fontSize: 11 }} tickLine={false} allowDecimals={false} />
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Bar dataKey="询价" fill="#3b82f6" radius={[4, 4, 0, 0]} maxBarSize={26} />
                      <Bar dataKey="已报价" fill="#22c55e" radius={[4, 4, 0, 0]} maxBarSize={26} />
                      <Line dataKey="拦截" stroke="#f59e0b" strokeWidth={2} dot={false} />
                    </ComposedChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          {/* 档位分布 / 模板 Top / 拦截原因 Top */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700 text-sm font-medium text-slate-700 dark:text-slate-200">
                按档位分布
              </div>
              <RatioBarList rows={levelRows} emptyText="暂无档位数据" />
            </div>
            <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700 text-sm font-medium text-slate-700 dark:text-slate-200">
                按模板 Top 10
              </div>
              <RatioBarList rows={templateRows} emptyText="暂无模板命中数据" />
            </div>
            <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700 text-sm font-medium text-slate-700 dark:text-slate-200">
                闸门拦截原因 Top 10
              </div>
              <RatioBarList rows={blockRows} emptyText="所选区间没有被拦截的询价" />
            </div>
          </div>

          {/* 命中来源（后端有就展示，没有不占位） */}
          {(stats?.by_hit_source?.length ?? 0) > 0 && (
            <div className="bg-white dark:bg-slate-800 rounded-xl border border-slate-200 dark:border-slate-700">
              <div className="px-4 py-3 border-b border-slate-100 dark:border-slate-700 text-sm font-medium text-slate-700 dark:text-slate-200">
                按命中来源
              </div>
              <RatioBarList
                rows={(stats?.by_hit_source ?? []).map((row) => ({
                  label: row.hit_source || '未记录来源',
                  value: row.count,
                  extra: `报价 ${row.quoted}`,
                }))}
                emptyText="暂无命中来源数据"
              />
            </div>
          )}

          {/* 统计口径说明 */}
          <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 px-4 py-3 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
            <span className="font-medium text-slate-600 dark:text-slate-300">统计口径：</span>
            {stats?.knowledge_note || '数据来自询价事件表，空数据表示所选区间没有记录。'}
          </div>
        </>
      )}
    </div>
  )
}
