/**
 * 客服配置（一个入口）
 *
 * 老板的原话："话术模板、位置与话术规则、AI 总控、AI 规则书，分成四个地方有点乱。"
 * 这个页面不搬逻辑、不删功能，只**按"什么时候用"重新分标签**，
 * 原来那几个页面组件原样搬进来用，老链接（/ai-global 等）仍然能打开。
 *
 * 标签划分依据，是这套系统里真正会分叉的两件事：
 *   ① 说话的底子  —— 所有模式共用（身份/语气/红线词/固定问答/沙盒）
 *   ② 报价话术    —— 分两套，看 AI 开没开（AI 话术 / AI 关闭时的模板）
 *   ③ 政策知识库  —— 退改取票这类口径，独立于价格
 *   ④ 账号微调    —— 只有某个账号要跟总控不一样时才动
 */
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { KeyRound, MessageSquareQuote, BookMarked, Bot, Sparkles } from 'lucide-react'
import { AIGlobal } from '@/pages/aiGlobal/AIGlobal'
import { AIPlaybook } from '@/pages/aiPlaybook/AIPlaybook'
import { SeatRulesPage } from '@/pages/seatRules/SeatRules'
import { QuoteTemplates } from '@/pages/quoteTemplates/QuoteTemplates'
import { PolicyKb } from '@/pages/policyKb/PolicyKb'

type TabKey = 'voice' | 'script' | 'policy' | 'account'

const TABS: Array<{
  key: TabKey
  icon: typeof KeyRound
  label: string
  hint: string
}> = [
  { key: 'voice', icon: KeyRound, label: '① 说话的底子', hint: '身份/语气/红线词/固定问答/沙盒试聊 · 所有模式共用' },
  { key: 'script', icon: MessageSquareQuote, label: '② 报价话术', hint: '怎么把价说出来 · 分 AI 开 / AI 关两套' },
  { key: 'policy', icon: BookMarked, label: '③ 政策知识库', hint: '退改、取票、真假这类口径 · 价格永远只查库' },
  { key: 'account', icon: Bot, label: '④ 账号微调', hint: '只有某个号要跟总控不一样时才动这里' },
]

const VALID: TabKey[] = ['voice', 'script', 'policy', 'account']

export function ServiceConfig() {
  const { tab } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const active: TabKey = VALID.includes(tab as TabKey) ? (tab as TabKey) : 'voice'
  const sub = searchParams.get('sub') === 'template' ? 'template' : 'ai'

  const jump = (id: string) => {
    const el = document.getElementById(id)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <div>
      {/* 头部：一个入口，四个标签 */}
      <div className="px-6 pt-6 pb-2 max-w-6xl mx-auto w-full">
        <div className="flex items-center gap-2 flex-wrap">
          <h1 className="text-xl font-semibold flex items-center gap-2">
            <Sparkles className="w-5 h-5 text-blue-500" /> 客服配置
          </h1>
          <span className="text-xs text-slate-400">想改"客户来了它怎么说话"，都在这里</span>
        </div>
        <p className="text-sm text-slate-500 mt-1">
          先想清楚要改的是<b>说话的底子</b>、<b>报价怎么说</b>、<b>口径政策</b>，还是<b>某个号的例外</b>——再进对应标签，不用记五个页面。
        </p>

        <div className="mt-4 flex flex-wrap gap-2">
          {TABS.map((t) => {
            const on = t.key === active
            const Icon = t.icon
            return (
              <Link
                key={t.key}
                to={`/service-config/${t.key}`}
                className={`flex items-start gap-2 rounded-xl border px-3 py-2 transition-colors ${
                  on
                    ? 'border-blue-400 bg-blue-50 dark:border-blue-500 dark:bg-blue-900/20'
                    : 'border-slate-200 dark:border-slate-700 hover:border-slate-300 dark:hover:border-slate-600'
                }`}
              >
                <Icon className={`w-4 h-4 mt-0.5 ${on ? 'text-blue-500' : 'text-slate-400'}`} />
                <span>
                  <span className={`block text-sm font-medium ${on ? 'text-blue-700 dark:text-blue-300' : 'text-slate-700 dark:text-slate-200'}`}>
                    {t.label}
                  </span>
                  <span className="block text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">{t.hint}</span>
                </span>
              </Link>
            )
          })}
        </div>
      </div>

      {/* ① 说话的底子 */}
      {active === 'voice' && (
        <>
          <div className="px-6 max-w-6xl mx-auto w-full">
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span>直接跳：</span>
              {[
                { id: 'ai-redline', label: '红线词' },
                { id: 'ai-faq', label: '固定问答' },
                { id: 'ai-sandbox', label: '沙盒试聊' },
              ].map((x) => (
                <button
                  key={x.id}
                  type="button"
                  onClick={() => jump(x.id)}
                  className="px-2 py-1 rounded border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  {x.label}
                </button>
              ))}
            </div>
          </div>
          <AIGlobal />
        </>
      )}

      {/* ② 报价话术：AI 开 / AI 关两套，别改错 */}
      {active === 'script' && (
        <>
          <div className="px-6 pt-4 max-w-6xl mx-auto w-full">
            <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-slate-500">当前改哪套：</span>
                <button
                  type="button"
                  onClick={() => setSearchParams({ sub: 'ai' })}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium border ${
                    sub === 'ai'
                      ? 'border-blue-400 bg-white text-blue-600 dark:bg-slate-900 dark:text-blue-300'
                      : 'border-transparent text-slate-500 hover:bg-white/60 dark:hover:bg-slate-900/40'
                  }`}
                >
                  AI 开着时（AI 话术）
                </button>
                <button
                  type="button"
                  onClick={() => setSearchParams({ sub: 'template' })}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium border ${
                    sub === 'template'
                      ? 'border-violet-400 bg-white text-violet-600 dark:bg-slate-900 dark:text-violet-300'
                      : 'border-transparent text-slate-500 hover:bg-white/60 dark:hover:bg-slate-900/40'
                  }`}
                >
                  AI 关闭时（模板话术）
                </button>
              </div>
              <p className="text-[11px] text-slate-500 mt-2">
                这两套只生效一套，取决于账号的「客服工作方式」：
                选「只报价，不接 AI」走模板话术，其余走 AI 话术。
              </p>
            </div>
          </div>
          {sub === 'template' ? <QuoteTemplates /> : <SeatRulesPage />}
        </>
      )}

      {/* ③ 政策知识库 */}
      {active === 'policy' && <PolicyKb />}

      {/* ④ 账号微调 */}
      {active === 'account' && <AIPlaybook />}
    </div>
  )
}
