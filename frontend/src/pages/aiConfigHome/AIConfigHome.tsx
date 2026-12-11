/**
 * AI 配置首页（v7 方案落地）
 *
 * 目标：把散落在多个页面的 AI 配置，用一个"看得懂"的总页面串起来。
 * 原则：老页面一个不动；这里能改的核心项直接读写全局配置，
 *      复杂的（位置规则/账号微调/商品档案）给入口跳老页面。
 * 新增：导出/导入配置——本地配好导出成文件，部署到服务器导入恢复。
 *
 * 这是全新页面，不改任何老页面逻辑。
 */
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Bot,
  ChevronRight,
  Download,
  Eye,
  FileText,
  Key,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Upload,
} from 'lucide-react'
import {
  getGlobalAI,
  saveGlobalAI,
  uploadGlobalRules,
  type GlobalAIConfig,
} from '@/api/aiGlobal'
import { exportAiConfig, importAiConfig } from '@/api/aiConfigTransfer'
import { useUIStore } from '@/store/uiStore'

const card: React.CSSProperties = {
  background: 'var(--card-bg, #fff)',
  border: '1px solid var(--border, #e5e7eb)',
  borderRadius: 14,
  padding: 18,
  marginBottom: 16,
}
const muted: React.CSSProperties = { color: 'var(--text-3, #6b7280)', fontSize: 13 }

const WORK_MODES = [
  { key: 'off', label: '全人工', desc: '什么都不自动发，你自己聊' },
  { key: 'quote_only', label: '只报价，不接 AI', desc: '客户问价自动回，别的消息不回' },
  { key: 'quote_guide', label: 'AI 报价 + 引导下单', desc: '报完价顺一句"要几张/直接拍"' },
  { key: 'full', label: 'AI 全程接管', desc: '取票、真假、闲聊都由 AI 答' },
]

export function AIConfigHome() {
  const navigate = useNavigate()
  const { addToast } = useUIStore()
  const showToast = (message: string, type: 'success' | 'error' | 'warning' | 'info' = 'info') =>
    addToast({ message, type })
  const [cfg, setCfg] = useState<GlobalAIConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [draft, setDraft] = useState({
    rules: '',
    bannedText: '',
    faqText: '',
    workMode: 'quote_guide',
  })
  const fileRef = useRef<HTMLInputElement>(null)

  const load = async () => {
    setLoading(true)
    try {
      const data = await getGlobalAI()
      setCfg(data)
      setDraft({
        rules: data.rules || '',
        bannedText: (data.banned_words || []).join('\n'),
        faqText: (data.faq || [])
          .map((f) => `${(f.keywords || []).join(',')} => ${f.answer || ''}`)
          .join('\n'),
        workMode: 'quote_guide',
      })
    } catch (e: any) {
      showToast(e?.message || '读取配置失败', 'error')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSave = async () => {
    if (!cfg) return
    setSaving(true)
    try {
      const banned = draft.bannedText
        .split(/[\n,，]+/)
        .map((s) => s.trim())
        .filter(Boolean)
      const faq = draft.faqText
        .split('\n')
        .map((line) => {
          const [k, ...rest] = line.split('=>')
          const answer = rest.join('=>').trim()
          const keywords = (k || '')
            .split(/[,，、\s]+/)
            .map((s) => s.trim())
            .filter(Boolean)
          return keywords.length && answer ? { keywords, answer } : null
        })
        .filter(Boolean) as Array<{ keywords: string[]; answer: string }>
      await saveGlobalAI({
        enabled: cfg.enabled,
        provider_type: cfg.provider_type,
        base_url: cfg.base_url,
        model_name: cfg.model_name,
        api_key: '',
        rules: draft.rules,
        playbook: cfg.playbook || {},
        banned_words: banned,
        faq,
      })
      showToast('已保存，所有账号下一轮生效', 'success')
    } catch (e: any) {
      showToast(e?.message || '保存失败', 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleUploadRules = async (file: File) => {
    try {
      const res = await uploadGlobalRules(file)
      setDraft((d) => ({ ...d, rules: res.rules }))
      showToast('Word 已解析，内容填进下方，记得点保存', 'success')
    } catch (e: any) {
      showToast(e?.message || '上传失败', 'error')
    }
  }

  const handleExport = async () => {
    try {
      const { blob, filename } = await exportAiConfig()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      showToast('配置已导出（含 API Key，请妥善保管这个文件）', 'success')
    } catch (e: any) {
      showToast(e?.message || '导出失败', 'error')
    }
  }

  const handleImport = async (file: File) => {
    try {
      const res = await importAiConfig(file)
      if (!res.success) {
        showToast(res.message || '导入失败', 'error')
        return
      }
      showToast(res.message || '导入成功', 'success')
      await load()
    } catch (e: any) {
      showToast(e?.message || '导入失败', 'error')
    }
  }

  const goto = (path: string) => navigate(path)

  const entry = (icon: React.ReactNode, title: string, desc: string, path: string) => (
    <button
      key={path}
      onClick={() => goto(path)}
      className="w-full text-left flex items-center gap-3 px-3 py-2.5 rounded-lg border hover:border-blue-400 transition-colors"
      style={{ borderColor: 'var(--border, #e5e7eb)', background: 'transparent' }}
    >
      <span style={{ color: 'var(--primary, #2563eb)' }}>{icon}</span>
      <span className="flex-1">
        <b className="block text-sm">{title}</b>
        <span style={muted}>{desc}</span>
      </span>
      <ChevronRight size={16} style={{ color: 'var(--text-3, #9ca3af)' }} />
    </button>
  )

  return (
    <div style={{ maxWidth: 1000, margin: '0 auto', padding: '8px 4px 60px' }}>
      <div className="flex items-center justify-between flex-wrap gap-3" style={{ marginBottom: 18 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, display: 'flex', alignItems: 'center', gap: 10 }}>
            <Bot size={24} color="var(--primary, #2563eb)" /> AI 配置首页
          </h1>
          <p style={muted}>从上往下配一遍；看不懂的每块都写了"它干嘛、什么时候用"。</p>
        </div>
        <div className="flex gap-2">
          <button className="btn-ios-secondary flex items-center gap-1.5" onClick={handleExport}>
            <Download size={15} /> 导出配置
          </button>
          <button className="btn-ios-secondary flex items-center gap-1.5" onClick={() => fileRef.current?.click()}>
            <Upload size={15} /> 导入配置
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="application/json,.json"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) handleImport(f)
              e.target.value = ''
            }}
          />
          <button className="btn-ios-primary flex items-center gap-1.5" onClick={handleSave} disabled={saving || loading}>
            <Save size={15} /> {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>

      <div
        style={{
          ...card,
          background: 'rgba(37,99,235,0.06)',
          borderColor: 'rgba(37,99,235,0.3)',
        }}
      >
        <b style={{ fontSize: 14 }}>换机器 / 上服务器不丢配置：</b>
        <span style={{ ...muted, marginLeft: 6 }}>
          本地配好点「导出配置」存成文件，到服务器上点「导入配置」选这个文件，配置原样恢复。
          导出的文件含 API Key，别发给别人。
        </span>
      </div>

      {loading ? (
        <div style={card}><RefreshCw size={18} className="animate-spin" /> 读取配置中…</div>
      ) : (
        <>
          {/* 0. 客户来了怎么办 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4 }}>0. 客户来了怎么办</h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              "客户发消息过来，你要它怎么办"——这是<b>客服工作方式</b>，选一次全账号共用。
              这个总开关在账号列表里也能单独改某个号。
            </p>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(200px,1fr))', gap: 10 }}>
              {WORK_MODES.map((m) => (
                <div
                  key={m.key}
                  onClick={() => {
                    setDraft((d) => ({ ...d, workMode: m.key }))
                    showToast(`已选「${m.label}」——注意：真正生效的档位在账号列表「客服工作方式」里设，这里先做展示`, 'info')
                  }}
                  style={{
                    border: `2px solid ${draft.workMode === m.key ? 'var(--primary,#2563eb)' : 'var(--border,#e5e7eb)'}`,
                    borderRadius: 10, padding: 12, cursor: 'pointer',
                    background: draft.workMode === m.key ? 'rgba(37,99,235,0.06)' : 'transparent',
                  }}
                >
                  <b className="block text-sm">{m.label}</b>
                  <span style={muted}>{m.desc}</span>
                </div>
              ))}
            </div>
          </div>

          {/* 系统级默认 */}
          <div style={{ ...card, borderColor: 'rgba(37,99,235,0.4)' }}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4 }}>1. 系统级默认（配一次，所有账号跟着）</h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              启用时间、人工回复后暂停、议价、防风控这些是"全公司规矩"，在账号「AI设置」里配好后所有账号共用；
              这里放一个说明和入口，避免你每个号重复配。
            </p>
            {entry(<SlidersHorizontal size={18} />, '系统级默认（时间段 / 暂停 / 议价 / 防风控）', '在账号「AI设置」与「客服工作方式·防风控」里', '/accounts')}
          </div>

          {/* 2. 票务总知识 + 说话规则 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4 }}>2. 票务总知识 / 怎么说话</h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              所有票都守的规矩、让 AI 像什么样的人说话。发现它老说错某件事，就来这里加一句纠正。
            </p>
            <textarea
              className="input-ios w-full"
              style={{ minHeight: 120, fontSize: 13 }}
              value={draft.rules}
              onChange={(e) => setDraft((d) => ({ ...d, rules: e.target.value }))}
              placeholder="票面数字是面值不是售价；客户问哪天就报哪天；拿货价不许直接发客户……"
            />
            <div style={{ marginTop: 8, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <label className="btn-ios-secondary" style={{ cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <FileText size={15} /> 上传 Word 总说明
                <input
                  type="file"
                  accept=".docx,.doc"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (f) handleUploadRules(f)
                    e.target.value = ''
                  }}
                />
              </label>
              <span style={muted}>也能整份传上来</span>
            </div>
            <div style={{ marginTop: 12 }}>
              <button className="btn-ios-secondary flex items-center gap-1.5" onClick={() => goto('/ai-global')}>
                <Sparkles size={15} /> 高级：跟它聊改补充说明 / 主规则书（去 AI 总控）
              </button>
            </div>
          </div>

          {/* 3. 红线词 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
              <ShieldAlert size={18} color="#dc2626" /> 3. 不许说什么（红线词）
            </h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              AI 一说出这些词，整句作废、改发系统算好的原话。一行一个词。闲鱼冒出新敏感词时才来加。
            </p>
            <textarea
              className="input-ios w-full"
              style={{ minHeight: 100, fontSize: 13 }}
              value={draft.bannedText}
              onChange={(e) => setDraft((d) => ({ ...d, bannedText: e.target.value }))}
              placeholder="一行一个词"
            />
          </div>

          {/* 4. 标准问答 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
              <FileText size={18} color="#059669" /> 4. 标准问题（固定答案）
            </h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              "怎么取票""能退吗"这种不涉及价格的问题，客户一问就按你写的答案回。格式：<code>关键词 =&gt; 答案</code>，一行一条。
            </p>
            <textarea
              className="input-ios w-full"
              style={{ minHeight: 100, fontSize: 13 }}
              value={draft.faqText}
              onChange={(e) => setDraft((d) => ({ ...d, faqText: e.target.value }))}
              placeholder={'怎么取票,取票 => 开场前平台出票，凭订单取\n能改期吗 => 以票务规则为准，我帮你确认'}
            />
          </div>

          {/* 5. 沙盒 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
              <Eye size={18} color="#059669" /> 5. 改完试一句（沙盒）
            </h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              跟线上同一条链路，不发真消息、不写数据库。改完任何东西先在这试一句再放心。
            </p>
            {entry(<Eye size={18} />, '沙盒试聊', '在 AI 总控页最下面', '/ai-global')}
          </div>

          {/* 6. 防风控 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 8 }}>
              <ShieldCheck size={18} color="#dc2626" /> 6. 防风控（别让闲鱼封号）
            </h2>
            <p style={{ ...muted, marginBottom: 12 }}>
              让回复有快有慢、话术轮换，像真人在聊，避免闲鱼弹"安全问卷"。每个号单独配，改一次长期有效。
            </p>
            {entry(<ShieldCheck size={18} />, '客服工作方式 · 防风控', '账号列表 → 某个账号 → 更多', '/accounts')}
          </div>

          {/* 高级入口 */}
          <div style={card}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 12 }}>高级设置（没事别动）</h2>
            <div style={{ display: 'grid', gap: 8 }}>
              {entry(<Key size={18} />, 'AI 接口 / 模型 / Key', '填一次就行，换模型才动', '/ai-global')}
              {entry(<SlidersHorizontal size={18} />, '位置与话术规则（闸门 / 区域词）', '报错价、乱承诺才来拨', '/seat-rules')}
              {entry(<Bot size={18} />, '账号 AI 设置微调', '单个号特别才动，留空＝跟随总控', '/ai-playbook')}
              {entry(<FileText size={18} />, '政策知识库', '取票/退改/实名，不参与价格', '/policy-kb')}
              {entry(<FileText size={18} />, '商品档案', '艺人/场次/票面/代拍价目表', '/item-profiles')}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
