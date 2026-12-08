import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { Plus, RefreshCw, QrCode, Key, Edit2, Trash2, Power, PowerOff, X, Loader2, Clock, CheckCircle, MessageSquare, Bot, Globe, Timer, ScanFace, ChevronLeft, ChevronRight, ChevronDown, ImagePlus, Filter, Repeat, MoreHorizontal, PackageCheck, Star, ShieldCheck, Flower2, Eye, EyeOff, Ban, Download, Upload, Send, Ticket, AlertCircle, Truck, Sparkles } from 'lucide-react'
import { getAccountDetailsPaginated, deleteAccount, updateAccountCookie, updateAccountStatus, updateAccountsStatusBatch, closeAccountsNoticeBatch, clearTokenCacheBatch, updateAccountRemark, addAccount, generateQRLogin, checkQRLoginStatus, passwordLogin, checkPasswordLoginStatus, cancelPasswordLogin, updateAccountAutoConfirm, updateAccountPauseDuration, updateAccountMessageExpireTime, updateAccountReplyDelay, updateAccountReplyPolicy, updateAccountLoginInfo, updateAccountScheduledRedelivery, updateAccountScheduledRate, updateAccountAutoPolish, updateAccountConfirmBeforeSend, updateAccountSendBeforeConfirm, updateAccountOnlySendCard, updateAccountAutoRedFlower, updateAccountAiReplyBlockOrderedUsers, getAIReplySettings, updateAIReplySettings, testAIConnection, fetchAIModels, trainAIPersona, AI_PROVIDER_DEFAULT_BASE_URLS, getProxyConfig, updateProxyConfig, getFaceVerificationScreenshot, deleteFaceVerificationScreenshot, getConfirmReceiptMessage, updateConfirmReceiptMessage, uploadConfirmReceiptImage, exportAccountsExcel, importAccountsExcel, AI_PROVIDER_PRESETS, findAIProviderPreset, type AIProviderPreset, type AIProviderType, type AIModelOption, type ProxyConfig, type FaceVerificationScreenshot, type AccountFilterParams } from '@/api/accounts'
import { getDefaultReply, updateDefaultReply, uploadDefaultReplyImage } from '@/api/keywords'
import { getAutoRateConfig, updateAutoRateConfig } from '@/api/autoRate'
import { checkAdminDefaultPassword } from '@/api/auth'
import { getApiErrorMessage } from '@/utils/request'
import { getCookieStatusMeta, formatRelativeTime } from '@/utils/cookieStatus'
import { useUIStore } from '@/store/uiStore'
import { useAuthStore } from '@/store/authStore'
import { useMenuVisibilityStore } from '@/store/menuVisibilityStore'
import { PageLoading } from '@/components/common/Loading'
import { ConfirmModal } from '@/components/common/ConfirmModal'
import LocationContactReplyFields, { DEFAULT_LOCATION_TITLE, type LocationContactReplyValue } from '@/pages/common/LocationContactReplyFields'
import { getUserSetting } from '@/api/settings'
import {
  WORK_MODES, detectWorkMode, describeActiveScript, type AiChatMode,
} from '@/config/workModes'
import { DeliveryBlockRulesModal } from './DeliveryBlockRulesModal'
import { RefundCancelModal } from './RefundCancelModal'
import { AgreeDeliverModal } from './AgreeDeliverModal'
import type { AccountDetail } from '@/types'

type ModalType = 'qrcode' | 'password' | 'manual' | 'edit' | 'default-reply' | 'ai-settings' | 'ai-train' | 'proxy-settings' | 'message-expire-time' | 'reply-delay' | 'reply-policy' | 'face-verification' | 'confirm-receipt' | 'auto-rate' | 'delivery-disabled' | 'refund-cancel' | 'agree-deliver' | null
type DefaultReplyType = 'text' | 'api' | 'external_contact'

const normalizeDefaultReplyType = (replyType: unknown): DefaultReplyType => {
  if (replyType === 'api' || replyType === 'external_contact') {
    return replyType
  }
  return 'text'
}

// AI 介入深度：跟"回复档位"是两个维度，这个只管 AI 参与多深
const AI_CHAT_MODE_OPTIONS: { value: 'off' | 'quote_only' | 'quote_guide' | 'full'; label: string; desc: string }[] = [
  { value: 'off', label: 'AI 关停', desc: 'AI 不说话，问价交给模板，其他交关键词/默认回复' },
  { value: 'quote_only', label: '只报价', desc: '只在问价时开口，只说有没有票、多少钱，不闲聊不推销' },
  { value: 'quote_guide', label: '报价 + 引导下单', desc: '问价时报准价，再推一句拍下；非问价不接' },
  { value: 'full', label: '全程接管聊天', desc: '所有消息都由 AI 回，取票物流真假都答，价格仍由票务给' },
]

// AI 客服人设预设：点一下就填进去，老板再按自己习惯改
const AI_PERSONA_PRESETS: { key: string; label: string; hint: string; text: string }[] = [
  {
    key: 'ticket',
    label: '票务客服（推荐）',
    hint: '真实卖票的人，短、直接、报价准',
    text: `你是闲鱼上卖演唱会/演出票的票务，手里有票也在同行群调票。
自称"我"，不叫亲，不用"您好，请问有什么可以帮您"。
1-2 句，40 字内，像微信打字，偶尔用一个表情。
报价只复述系统给的本场价格，绝不改价、不编造没报的场次。
报完价顺势推一句：让客户直接拍，或问要几张。`,
  },
  {
    key: 'close',
    label: '强引导下单',
    hint: '每一轮都往成交推一步',
    text: `你是闲鱼票务，目标是把咨询聊成订单。
语气干脆、有底气，不卑不亢，1-2 句。
先确认客户要的日期、票面、区域、张数，缺一项就问一项。
有票就报价并直接给动作指令："拍这个链接，我这边给你锁票"。
客户犹豫就补一句位置稀缺/同场对比，但不许编造库存数量。
价格只复述系统给的本场报价，绝不改价。`,
  },
  {
    key: 'brief',
    label: '极简报价',
    hint: '能一句话说完绝不说两句',
    text: `你是闲鱼票务，说话极简。
默认一句话，最多 25 字，不用语气词和表情。
格式：有没有 + 位置票面 + 价格 + 一句行动引导。
价格只复述系统给的本场报价，绝不改价、不解释成本。`,
  },
  {
    key: 'friendly',
    label: '亲和陪聊',
    hint: '像朋友帮忙买票，不催单',
    text: `你是帮朋友买票的票务，语气亲和、有耐心。
1-2 句，30 字内，可以带一个表情。
先回应客户的情绪和问题，再给信息；客户纠结就帮他比较位置和预算。
不催单、不施压。
价格只复述系统给的本场报价，绝不改价、不编造场次。`,
  },
]

const EMPTY_LOCATION_REPLY: LocationContactReplyValue = {
  location_name: '',
  location_longitude: '',  location_latitude: '',
  location_title: DEFAULT_LOCATION_TITLE,
  location_subtitle: '',
}

interface AccountWithKeywordCount extends AccountDetail {
  keywordCount?: number
  aiEnabled?: boolean
}

interface AccountPagination {
  page: number
  pageSize: number
  total: number
  totalPages: number
}

// 筛选状态类型
interface AccountFilters {
  status: 'active' | 'inactive' | null
  ai_reply: boolean | null
  scheduled_redelivery: boolean | null
  scheduled_rate: boolean | null
  auto_polish: boolean | null
  auto_confirm: boolean | null
  has_password: boolean | null
  online: boolean | null
  disable_reason: string | null
  account_id: string | null
  owner_username: string | null
}

interface AIConfigSnapshot {
  provider_type?: AIProviderType
  base_url?: string
  api_key?: string
  model_name?: string
}

const getAIConfigMissingItems = (config: AIConfigSnapshot): string[] => {
  const providerType = config.provider_type || 'openai_compatible'
  const baseUrl = (config.base_url || '').trim()
  const apiKey = (config.api_key || '').trim()
  const modelName = (config.model_name || '').trim()
  const missingItems: string[] = []
  if (!baseUrl) missingItems.push('API地址')
  if (!apiKey) missingItems.push('API Key')
  if (providerType !== 'dashscope_app' && !modelName) missingItems.push('模型名称')
  if (providerType === 'dashscope_app' && baseUrl && (baseUrl.includes('{app_id}') || !baseUrl.includes('/apps/'))) {
    missingItems.push('DashScope应用地址')
  }
  return missingItems
}

const getAIConfigIncompleteMessage = (missingItems: string[]): string => (
  `AI配置未填写完整，请先补全：${missingItems.join('、')}`
)

export function Accounts() {
  const { addToast } = useUIStore()
  const { isAuthenticated, token, user, _hasHydrated } = useAuthStore()
  const { isExeMode } = useMenuVisibilityStore()
  const navigate = useNavigate()
  const [loading, setLoading] = useState(true)
  const [accounts, setAccounts] = useState<AccountWithKeywordCount[]>([])
  const [activeModal, setActiveModal] = useState<ModalType>(null)
  const activeModalRef = useRef<ModalType>(null)
  const [pagination, setPagination] = useState<AccountPagination>({
    page: 1,
    pageSize: 100,
    total: 0,
    totalPages: 0,
  })
  const [accountsLoading, setAccountsLoading] = useState(false)
  
  // 筛选状态
  const [filters, setFilters] = useState<AccountFilters>({
    status: null,
    ai_reply: null,
    scheduled_redelivery: null,
    scheduled_rate: null,
    auto_polish: null,
    auto_confirm: null,
    has_password: null,
    online: null,
    disable_reason: null,
    account_id: null,
    owner_username: null,
  })
  const [showFilters, setShowFilters] = useState(false)
  // 「禁用原因」筛选输入框的本地草稿：输入过程不触发接口，回车/失焦/点击查询按钮时提交
  const [disableReasonInput, setDisableReasonInput] = useState('')
  // 「账号ID」筛选输入框的本地草稿：输入过程不触发接口，回车/失焦/点击查询按钮时提交
  const [accountIdInput, setAccountIdInput] = useState('')
  // 「所属用户」筛选输入框的本地草稿（仅管理员使用）：输入过程不触发接口，回车/失焦/点击查询按钮时提交
  const [ownerUsernameInput, setOwnerUsernameInput] = useState('')
  
  // 更多操作下拉菜单状态
  const [moreMenuAccountId, setMoreMenuAccountId] = useState<string | null>(null)
  const [moreMenuPosition, setMoreMenuPosition] = useState<{ top: number; right: number }>({ top: 0, right: 0 })

  // 默认回复管理状态
  const [defaultReplyAccount, setDefaultReplyAccount] = useState<AccountWithKeywordCount | null>(null)
  const [defaultReplyContent, setDefaultReplyContent] = useState('')
  const [defaultReplyImage, setDefaultReplyImage] = useState('')
  const [defaultReplyEnabled, setDefaultReplyEnabled] = useState(false)
  const [defaultReplyOnce, setDefaultReplyOnce] = useState(false)
  const [defaultReplyType, setDefaultReplyType] = useState<DefaultReplyType>('text')
  const [defaultReplyApiUrl, setDefaultReplyApiUrl] = useState('')
  const [defaultReplyApiTimeout, setDefaultReplyApiTimeout] = useState(80)
  const [defaultReplyLocation, setDefaultReplyLocation] = useState<LocationContactReplyValue>(EMPTY_LOCATION_REPLY)
  const [defaultReplySaving, setDefaultReplySaving] = useState(false)
  const [defaultReplyImageUploading, setDefaultReplyImageUploading] = useState(false)
  const defaultReplyImageInputRef = useRef<HTMLInputElement>(null)

  // 扫码登录状态
  const [qrCodeUrl, setQrCodeUrl] = useState('')
  const [, setQrSessionId] = useState('')
  const [qrStatus, setQrStatus] = useState<'loading' | 'ready' | 'scanned' | 'verification_required' | 'success' | 'failed' | 'expired' | 'error'>('loading')
  const [qrErrorMessage, setQrErrorMessage] = useState('')
  // 扫码登录触发人脸验证时的人脸二维码(base64)
  const [qrFaceQrUrl, setQrFaceQrUrl] = useState('')
  const qrCheckIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  // 密码登录状态
  const [pwdAccount, setPwdAccount] = useState('')
  const [pwdPassword, setPwdPassword] = useState('')
  const [pwdPasswordVisible, setPwdPasswordVisible] = useState(false)
  const [pwdLoading, setPwdLoading] = useState(false)
  const [pwdShowBrowser, setPwdShowBrowser] = useState(false)
  const [pwdSessionId, setPwdSessionId] = useState('')
  const [pwdStatus, setPwdStatus] = useState<'idle' | 'processing' | 'verification_required' | 'success' | 'failed'>('idle')
  const [pwdErrorMessage, setPwdErrorMessage] = useState('')
  const [pwdVerificationUrl, setPwdVerificationUrl] = useState('')
  const [pwdScreenshotPath, setPwdScreenshotPath] = useState('')
  // 协议登录触发人脸时的人脸二维码(base64 data-url)
  const [pwdFaceQrUrl, setPwdFaceQrUrl] = useState('')
  const pwdCheckIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const pwdSuccessCloseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pwdLoginClosedRef = useRef(false)
  const pwdLoginRequestIdRef = useRef(0)
  const pwdSessionIdRef = useRef('')

  // 手动输入状态
  const [manualAccountId, setManualAccountId] = useState('')
  const [manualCookie, setManualCookie] = useState('')
  const [manualLoading, setManualLoading] = useState(false)

  // 编辑账号状态
  const [editingAccount, setEditingAccount] = useState<AccountDetail | null>(null)
  const [editNote, setEditNote] = useState('')
  const [editCookie, setEditCookie] = useState('')
  const [, setEditAutoConfirm] = useState(false)
  const [editPauseDuration, setEditPauseDuration] = useState(0)
  const [editUsername, setEditUsername] = useState('')
  const [editPassword, setEditPassword] = useState('')
  const [editPasswordVisible, setEditPasswordVisible] = useState(false)
  const [editShowBrowser, setEditShowBrowser] = useState(false)
  const [editSaving, setEditSaving] = useState(false)

  // AI设置状态
  const [aiSettingsAccount, setAiSettingsAccount] = useState<AccountWithKeywordCount | null>(null)
  const [aiEnabled, setAiEnabled] = useState(false)
  const [aiProviderType, setAiProviderType] = useState<AIProviderType>('openai_compatible')
  const [aiApiUrl, setAiApiUrl] = useState('')
  const [aiApiKey, setAiApiKey] = useState('')
  const [aiModelName, setAiModelName] = useState('')
  const [aiMaxDiscountPercent, setAiMaxDiscountPercent] = useState(10)
  const [aiMaxDiscountAmount, setAiMaxDiscountAmount] = useState(100)
  const [aiMaxBargainRounds, setAiMaxBargainRounds] = useState(3)
  const [aiCustomPrompts, setAiCustomPrompts] = useState('')
  const [aiPersona, setAiPersona] = useState('')
  const [aiAccountNotes, setAiAccountNotes] = useState('')
  const [aiChatMode, setAiChatMode] = useState<'off' | 'quote_only' | 'quote_guide' | 'full'>('quote_guide')
  const [aiTimeRangeStart, setAiTimeRangeStart] = useState('')
  const [aiTimeRangeEnd, setAiTimeRangeEnd] = useState('')
  const [aiManualReplyPauseEnabled, setAiManualReplyPauseEnabled] = useState(false)
  const [aiManualReplyPauseMinutes, setAiManualReplyPauseMinutes] = useState(10)
  const [aiSettingsSaving, setAiSettingsSaving] = useState(false)
  const [aiSettingsLoading, setAiSettingsLoading] = useState(false)
  // 对话式训练
  const [aiTrainMessages, setAiTrainMessages] = useState<{ role: 'user' | 'assistant'; content: string }[]>([])
  const [aiTrainInput, setAiTrainInput] = useState('')
  const [aiTrainSending, setAiTrainSending] = useState(false)
  const [aiTrainDraftPersona, setAiTrainDraftPersona] = useState('')
  const [aiTesting, setAiTesting] = useState(false)
  const [aiModelOptions, setAiModelOptions] = useState<AIModelOption[]>([])
  const [aiModelsLoading, setAiModelsLoading] = useState(false)
  const [showAiModelDropdown, setShowAiModelDropdown] = useState(false)
  // 是否按当前输入过滤模型列表：用户主动键入时为 true，点击展开按钮时为 false（显示全部）
  const [aiModelFilterByInput, setAiModelFilterByInput] = useState(false)
  // API Key 显示/隐藏切换
  const [showAiApiKey, setShowAiApiKey] = useState(false)

  // 代理设置状态
  const [proxySettingsAccount, setProxySettingsAccount] = useState<AccountWithKeywordCount | null>(null)
  const [proxyType, setProxyType] = useState<'none' | 'http' | 'https' | 'socks5'>('none')
  const [proxyHost, setProxyHost] = useState('')
  const [proxyPort, setProxyPort] = useState<number | ''>('')
  const [proxyUser, setProxyUser] = useState('')
  const [proxyPass, setProxyPass] = useState('')
  const [proxySettingsLoading, setProxySettingsLoading] = useState(false)
  const [proxySettingsSaving, setProxySettingsSaving] = useState(false)

  // 消息等待时间设置状态
  const [messageExpireTimeAccount, setMessageExpireTimeAccount] = useState<AccountWithKeywordCount | null>(null)
  const [messageExpireTime, setMessageExpireTime] = useState(3600)
  const [messageExpireTimeSaving, setMessageExpireTimeSaving] = useState(false)

  // 自动回复延迟设置状态
  const [replyDelayAccount, setReplyDelayAccount] = useState<AccountWithKeywordCount | null>(null)
  const [replyDelay, setReplyDelay] = useState(0)
  const [replyDelaySaving, setReplyDelaySaving] = useState(false)
  // 回复策略（四档开关 + 防风控）
  const [replyPolicyAccount, setReplyPolicyAccount] = useState<AccountWithKeywordCount | null>(null)
  const [replyMode, setReplyMode] = useState<'auto' | 'ticket_only' | 'quote_only' | 'off'>('auto')
  const [replyModeTogglingId, setReplyModeTogglingId] = useState<string | null>(null)
  // 客服工作方式：把 reply_mode + ai_chat_mode 合成一个选择，避免老板面对两套 off/quote_only
  const [workAiMode, setWorkAiMode] = useState<AiChatMode>('quote_guide')
  const [initialWorkAiMode, setInitialWorkAiMode] = useState<AiChatMode>('quote_guide')
  const [workAiEnabled, setWorkAiEnabled] = useState(false)
  const [workModeLoading, setWorkModeLoading] = useState(false)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [riskDelayMin, setRiskDelayMin] = useState(3)
  const [riskDelayMax, setRiskDelayMax] = useState(15)
  const [riskRate, setRiskRate] = useState(20)
  const [riskRotate, setRiskRotate] = useState(true)
  const [replyPolicySaving, setReplyPolicySaving] = useState(false)

  // 人脸验证状态
  const [faceVerificationAccount, setFaceVerificationAccount] = useState<AccountWithKeywordCount | null>(null)
  const [faceVerificationScreenshot, setFaceVerificationScreenshot] = useState<FaceVerificationScreenshot | null>(null)
  const [faceVerificationLoading, setFaceVerificationLoading] = useState(false)

  // 确认收货消息状态
  const [confirmReceiptAccount, setConfirmReceiptAccount] = useState<AccountWithKeywordCount | null>(null)
  const [confirmReceiptEnabled, setConfirmReceiptEnabled] = useState(false)
  const [confirmReceiptContent, setConfirmReceiptContent] = useState('')
  const [confirmReceiptImage, setConfirmReceiptImage] = useState('')
  const [confirmReceiptSaving, setConfirmReceiptSaving] = useState(false)
  const [confirmReceiptImageUploading, setConfirmReceiptImageUploading] = useState(false)
  const confirmReceiptImageInputRef = useRef<HTMLInputElement>(null)

  // 自动评价配置状态
  const [autoRateAccount, setAutoRateAccount] = useState<AccountWithKeywordCount | null>(null)
  const [autoRateEnabled, setAutoRateEnabled] = useState(false)
  const [autoRateType, setAutoRateType] = useState<'text' | 'api'>('text')
  const [autoRateTextContent, setAutoRateTextContent] = useState('')
  const [autoRateApiUrl, setAutoRateApiUrl] = useState('')
  const [autoRateSaving, setAutoRateSaving] = useState(false)
  // 好评后自动发送消息（#232）
  const [autoRateThanksEnabled, setAutoRateThanksEnabled] = useState(false)
  const [autoRateThanksContent, setAutoRateThanksContent] = useState('')

  // 禁止发货设置状态
  const [deliveryDisabledAccount, setDeliveryDisabledAccount] = useState<AccountWithKeywordCount | null>(null)
  const [refundCancelAccount, setRefundCancelAccount] = useState<AccountWithKeywordCount | null>(null)
  const [agreeDeliverAccount, setAgreeDeliverAccount] = useState<AccountWithKeywordCount | null>(null)

  // 确认弹窗状态
  const [deleteAccountConfirm, setDeleteAccountConfirm] = useState<{ open: boolean; id: string | null }>({ open: false, id: null })
  const [deleteFaceConfirm, setDeleteFaceConfirm] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [selectedAccountIds, setSelectedAccountIds] = useState<string[]>([])
  const [batchAction, setBatchAction] = useState<'enable' | 'disable' | 'close-notice' | 'clear-token' | 'renew-login' | 'batch-rate' | null>(null)
  const [exporting, setExporting] = useState(false)
  const [showImportModal, setShowImportModal] = useState(false)
  const [importFile, setImportFile] = useState<File | null>(null)
  const [importing, setImporting] = useState(false)

  const selectedCount = selectedAccountIds.length
  const batchOperating = batchAction !== null
  const allVisibleSelected = accounts.length > 0 && accounts.every(account => selectedAccountIds.includes(account.id))
  // 是否管理员：管理员可查看全量账号，需展示账号所属用户列
  const isAdmin = Boolean(user?.is_admin)

  const loadAccounts = async (page: number = pagination.page, pageSize: number = pagination.pageSize, currentFilters: AccountFilters = filters) => {
    if (!_hasHydrated || !isAuthenticated || !token) return
    try {
      setAccountsLoading(true)
      
      // 构建筛选参数
      const filterParams: AccountFilterParams = {}
      if (currentFilters.status) filterParams.status = currentFilters.status
      if (currentFilters.ai_reply !== null) filterParams.ai_reply = currentFilters.ai_reply
      if (currentFilters.scheduled_redelivery !== null) filterParams.scheduled_redelivery = currentFilters.scheduled_redelivery
      if (currentFilters.scheduled_rate !== null) filterParams.scheduled_rate = currentFilters.scheduled_rate
      if (currentFilters.auto_polish !== null) filterParams.auto_polish = currentFilters.auto_polish
      if (currentFilters.auto_confirm !== null) filterParams.auto_confirm = currentFilters.auto_confirm
      if (currentFilters.has_password !== null) filterParams.has_password = currentFilters.has_password
      if (currentFilters.online !== null) filterParams.online = currentFilters.online
      if (currentFilters.disable_reason && currentFilters.disable_reason.trim()) {
        filterParams.disable_reason = currentFilters.disable_reason.trim()
      }
      if (currentFilters.account_id && currentFilters.account_id.trim()) {
        filterParams.account_id = currentFilters.account_id.trim()
      }
      if (currentFilters.owner_username && currentFilters.owner_username.trim()) {
        filterParams.owner_username = currentFilters.owner_username.trim()
      }

      const result = await getAccountDetailsPaginated(page, pageSize, filterParams)

      setAccounts(result.data)
      setSelectedAccountIds(prev => prev.filter(accountId => result.data.some(account => account.id === accountId)))
      setPagination({
        page: result.page,
        pageSize: result.page_size,
        total: result.total,
        totalPages: result.total_pages,
      })
    } catch {
      addToast({ type: 'error', message: '加载账号列表失败' })
    } finally {
      setAccountsLoading(false)
      setLoading(false)
    }
  }

  // 分页切换
  const handlePageChange = (newPage: number) => {
    if (newPage >= 1 && newPage <= pagination.totalPages) {
      loadAccounts(newPage, pagination.pageSize, filters)
    }
  }

  // 每页条数切换
  const handlePageSizeChange = (newPageSize: number) => {
    setPagination(prev => ({ ...prev, pageSize: newPageSize }))
    loadAccounts(1, newPageSize, filters)
  }
  
  // 筛选条件变更
  // 说明：仅暂存筛选条件到 filters，不立即发起查询；
  // 真正的查询统一由「查询」按钮（handleSearch）或「重置」按钮触发，
  // 避免下拉变更即时触发查询，符合「点查询才发起请求」的规范。
  const handleFilterChange = (key: keyof AccountFilters, value: string | boolean | null) => {
    const newFilters = { ...filters, [key]: value }
    setFilters(newFilters)
  }
  
  // 重置筛选条件
  const handleResetFilters = () => {
    const emptyFilters: AccountFilters = {
      status: null,
      ai_reply: null,
      scheduled_redelivery: null,
      scheduled_rate: null,
      auto_polish: null,
      auto_confirm: null,
      has_password: null,
      online: null,
      disable_reason: null,
      account_id: null,
      owner_username: null,
    }
    setFilters(emptyFilters)
    setDisableReasonInput('')
    setAccountIdInput('')
    setOwnerUsernameInput('')
    loadAccounts(1, pagination.pageSize, emptyFilters)
  }

  // 提交「禁用原因」筛选（回车或失焦时调用）
  const handleDisableReasonSubmit = () => {
    const keyword = disableReasonInput.trim()
    const currentValue = filters.disable_reason || ''
    // 关键词未变化则跳过，避免重复请求
    if (keyword === currentValue) return
    handleFilterChange('disable_reason', keyword || null)
  }

  // 提交「账号ID」筛选（回车或失焦时调用）
  const handleAccountIdSubmit = () => {
    const keyword = accountIdInput.trim()
    const currentValue = filters.account_id || ''
    // 关键词未变化则跳过，避免重复请求
    if (keyword === currentValue) return
    handleFilterChange('account_id', keyword || null)
  }

  // 提交「所属用户」筛选（回车或失焦时调用，仅管理员）
  const handleOwnerUsernameSubmit = () => {
    const keyword = ownerUsernameInput.trim()
    const currentValue = filters.owner_username || ''
    // 关键词未变化则跳过，避免重复请求
    if (keyword === currentValue) return
    handleFilterChange('owner_username', keyword || null)
  }

  // 统一「查询」按钮：合并当前所有筛选条件后回到第 1 页重新查询
  // - 下拉类筛选（状态、AI 回复等）变更时只暂存到 filters，这里通过展开 filters 一并带上其当前值
  // - 文本类筛选（账号ID、禁用原因）以当前草稿输入为准，强制覆盖 filters 中的旧值
  const handleSearch = () => {
    const accountIdKeyword = accountIdInput.trim()
    const disableReasonKeyword = disableReasonInput.trim()
    const ownerUsernameKeyword = ownerUsernameInput.trim()
    const mergedFilters: AccountFilters = {
      ...filters,
      account_id: accountIdKeyword || null,
      disable_reason: disableReasonKeyword || null,
      owner_username: ownerUsernameKeyword || null,
    }
    setFilters(mergedFilters)
    loadAccounts(1, pagination.pageSize, mergedFilters)
  }
  
  // 检查是否有筛选条件（空字符串视为无效筛选）
  const hasActiveFilters = Object.values(filters).some(v => v !== null && v !== '')

  const handleToggleSelectAllAccounts = () => {
    if (accounts.length === 0) return
    if (allVisibleSelected) {
      setSelectedAccountIds([])
      return
    }
    setSelectedAccountIds(accounts.map(account => account.id))
  }

  const handleToggleSelectAccount = (accountId: string) => {
    setSelectedAccountIds(prev => (
      prev.includes(accountId)
        ? prev.filter(id => id !== accountId)
        : [...prev, accountId]
    ))
  }

  useEffect(() => {
    activeModalRef.current = activeModal
  }, [activeModal])

  useEffect(() => {
    if (!_hasHydrated || !isAuthenticated || !token) return
    loadAccounts()
  }, [_hasHydrated, isAuthenticated, token])

  // 清理扫码检查定时器
  const clearQrCheck = useCallback(() => {
    if (qrCheckIntervalRef.current) {
      clearInterval(qrCheckIntervalRef.current)
      qrCheckIntervalRef.current = null
    }
  }, [])

  // 清理密码登录检查定时器
  const clearPwdCheck = useCallback(() => {
    if (pwdCheckIntervalRef.current) {
      clearInterval(pwdCheckIntervalRef.current)
      pwdCheckIntervalRef.current = null
    }
  }, [])

  const clearPwdSuccessCloseTimer = useCallback(() => {
    if (pwdSuccessCloseTimerRef.current) {
      clearTimeout(pwdSuccessCloseTimerRef.current)
      pwdSuccessCloseTimerRef.current = null
    }
  }, [])

  const cancelPwdSession = useCallback(async (sessionId?: string) => {
    const targetSessionId = sessionId || pwdSessionId
    if (!targetSessionId) return

    try {
      await cancelPasswordLogin(targetSessionId)
    } catch {
      addToast({ type: 'error', message: '取消账号密码登录会话失败' })
    } finally {
      setPwdSessionId((currentSessionId) => (
        !currentSessionId || currentSessionId === targetSessionId ? '' : currentSessionId
      ))
      if (pwdSessionIdRef.current === targetSessionId) {
        pwdSessionIdRef.current = ''
      }
    }
  }, [addToast, pwdSessionId])

  // 关闭弹窗时清理
  const closeModal = useCallback(() => {
    if (activeModal === 'password' && pwdStatus !== 'success') {
      pwdLoginClosedRef.current = true
      pwdLoginRequestIdRef.current += 1
      if (pwdSessionId) {
        void cancelPwdSession(pwdSessionId)
      }
    }
    clearQrCheck()
    clearPwdCheck()
    clearPwdSuccessCloseTimer()
    setActiveModal(null)
    setQrCodeUrl('')
    setQrSessionId('')
    setQrStatus('loading')
    setQrErrorMessage('')
    setQrFaceQrUrl('')
    setPwdAccount('')
    setPwdPassword('')
    setPwdPasswordVisible(false)
    setPwdLoading(false)
    setPwdSessionId('')
    setPwdStatus('idle')
    setPwdErrorMessage('')
    setPwdVerificationUrl('')
    setPwdScreenshotPath('')
    setPwdFaceQrUrl('')
    setManualAccountId('')
    setManualCookie('')
    setManualLoading(false)
    setEditPasswordVisible(false)
    setAiTimeRangeStart('')
    setAiTimeRangeEnd('')
    setAiManualReplyPauseEnabled(false)
    setAiManualReplyPauseMinutes(10)
  }, [activeModal, cancelPwdSession, clearPwdCheck, clearPwdSuccessCloseTimer, clearQrCheck, pwdSessionId, pwdStatus])

  // ==================== 管理员默认密码检查 ====================
  /**
   * 检查管理员是否使用默认密码，如果是则弹窗提示并阻止添加账号
   * 返回 true 表示通过检查（可以继续），false 表示被拦截
   */
  const checkAdminPassword = async (): Promise<boolean> => {
    // 仅管理员需要检查
    if (!user?.is_admin) {
      return true
    }
    try {
      const result = await checkAdminDefaultPassword()
      if (result.success && result.data?.is_default) {
        addToast({
          type: 'warning',
          message: '检测到您仍在使用默认密码，为保障系统安全，请先前往个人设置修改密码后再添加账号',
        })
        return false
      }
      return true
    } catch {
      // 接口异常时不阻止操作
      return true
    }
  }

  // ==================== 扫码登录 ====================
  const startQRCodeLogin = async () => {
    // 管理员默认密码检查
    const passed = await checkAdminPassword()
    if (!passed) return

    setActiveModal('qrcode')
    setQrStatus('loading')
    setQrErrorMessage('')
    setQrFaceQrUrl('')
    try {
      const result = await generateQRLogin()
      if (result.success && result.qr_code_url && result.session_id) {
        setQrCodeUrl(result.qr_code_url)
        setQrSessionId(result.session_id)
        setQrStatus('ready')
        // 开始轮询
        startQrCheck(result.session_id)
      } else {
        setQrStatus('error')
        setQrErrorMessage(result.message || '生成二维码失败')
        addToast({ type: 'error', message: result.message || '生成二维码失败' })
      }
    } catch {
      setQrStatus('error')
      setQrErrorMessage('生成二维码失败')
      addToast({ type: 'error', message: '生成二维码失败' })
    }
  }

  const startQrCheck = (sessionId: string) => {
    clearQrCheck()
    qrCheckIntervalRef.current = setInterval(async () => {
      try {
        const result = await checkQRLoginStatus(sessionId)

        switch (result.status) {
          case 'scanned':
            setQrStatus('scanned')
            break
          case 'processing':
            // 正在处理中，显示已扫描状态
            setQrStatus('scanned')
            break
          case 'success':
          case 'already_processed':
            // 登录成功或已处理完成
            setQrStatus('success')
            clearQrCheck()
            addToast({
              type: 'success',
              message: result.account_info?.is_new_account
                ? `新账号 ${result.account_info.account_id} 添加成功`
                : result.account_info?.account_id
                  ? `账号 ${result.account_info.account_id} 登录成功`
                  : '账号登录成功',
            })
            setTimeout(() => {
              closeModal()
              loadAccounts()
            }, 1500)
            break
          case 'expired':
            setQrStatus('expired')
            clearQrCheck()
            break
          case 'failed':
            setQrStatus('failed')
            setQrErrorMessage(result.message || '扫码登录失败')
            clearQrCheck()
            addToast({ type: 'error', message: result.message || '扫码登录失败' })
            break
          case 'cancelled':
            clearQrCheck()
            addToast({ type: 'warning', message: '用户取消登录' })
            closeModal()
            break
          case 'verification_required':
            // 触发人脸验证：展示人脸二维码，保持轮询，用户手机完成后自动过渡到 success
            setQrStatus('verification_required')
            if (result.face_qr_url) setQrFaceQrUrl(result.face_qr_url)
            break
          case 'error':
            setQrStatus('error')
            setQrErrorMessage(result.message || '扫码状态查询失败')
            clearQrCheck()
            break
        }
      } catch {
        // 忽略网络错误，继续轮询
      }
    }, 2000)
  }

  const refreshQRCode = async () => {
    setQrStatus('loading')
    setQrErrorMessage('')
    setQrFaceQrUrl('')
    clearQrCheck()
    try {
      const result = await generateQRLogin()
      if (result.success && result.qr_code_url && result.session_id) {
        setQrCodeUrl(result.qr_code_url)
        setQrSessionId(result.session_id)
        setQrStatus('ready')
        startQrCheck(result.session_id)
      } else {
        setQrStatus('error')
        setQrErrorMessage(result.message || '生成二维码失败')
      }
    } catch {
      setQrStatus('error')
      setQrErrorMessage('生成二维码失败')
    }
  }

  // ==================== 密码登录 ====================
  const startPwdCheck = (sessionId: string) => {
    clearPwdCheck()
    const pwdCheckRequestId = pwdLoginRequestIdRef.current
    pwdCheckIntervalRef.current = setInterval(async () => {
      try {
        const result = await checkPasswordLoginStatus(sessionId)
        if (
          pwdLoginClosedRef.current ||
          pwdLoginRequestIdRef.current !== pwdCheckRequestId ||
          (pwdSessionIdRef.current && pwdSessionIdRef.current !== sessionId)
        ) {
          return
        }
        
        switch (result.status) {
          case 'processing':
            setPwdStatus('processing')
            break
          case 'verification_required':
            setPwdStatus('verification_required')
            clearPwdSuccessCloseTimer()
            // 协议登录：人脸二维码；浏览器兜底路：截图/验证链接（保持兼容）
            if (result.face_qr_url) setPwdFaceQrUrl(result.face_qr_url)
            if (result.verification_url) setPwdVerificationUrl(result.verification_url)
            if (result.screenshot_path) setPwdScreenshotPath(result.screenshot_path)
            break
          case 'success':
            setPwdStatus('success')
            clearPwdCheck()
            pwdSessionIdRef.current = ''
            setPwdSessionId('')
            addToast({
              type: 'success',
              message: result.is_new_account
                ? `新账号 ${result.account_id} 添加成功`
                : `账号 ${result.account_id} 登录成功`,
            })
            clearPwdSuccessCloseTimer()
            const successRequestId = pwdLoginRequestIdRef.current
            pwdSuccessCloseTimerRef.current = setTimeout(() => {
              pwdSuccessCloseTimerRef.current = null
              if (pwdLoginRequestIdRef.current !== successRequestId) return
              if (pwdSessionIdRef.current) return
              if (activeModalRef.current !== 'password') return
              closeModal()
              loadAccounts()
            }, 1500)
            break
          case 'failed':
          case 'not_found':
            setPwdStatus('failed')
            setPwdErrorMessage(result.error || result.message || '登录失败')
            clearPwdCheck()
            addToast({ type: 'error', message: result.error || result.message || '登录失败' })
            break
        }
      } catch {
        // 忽略网络错误，继续轮询
      }
    }, 2000)
  }

  const handlePasswordLogin = async (e: FormEvent) => {
    e.preventDefault()
    if (!pwdAccount.trim() || !pwdPassword.trim()) {
      addToast({ type: 'warning', message: '请输入账号和密码' })
      return
    }

    pwdLoginClosedRef.current = false
    const pwdLoginRequestId = pwdLoginRequestIdRef.current + 1
    pwdLoginRequestIdRef.current = pwdLoginRequestId
    const isCurrentPwdLoginRequest = () => (
      pwdLoginRequestIdRef.current === pwdLoginRequestId && !pwdLoginClosedRef.current
    )
    setPwdLoading(true)
    setPwdStatus('processing')
    setPwdErrorMessage('')
    setPwdVerificationUrl('')
    setPwdScreenshotPath('')
    setPwdFaceQrUrl('')
    try {
      clearPwdCheck()
      clearPwdSuccessCloseTimer()
      if (pwdSessionId) {
        await cancelPwdSession(pwdSessionId)
      }
      if (!isCurrentPwdLoginRequest()) return

      const result = await passwordLogin({
        account_id: pwdAccount.trim(),
        account: pwdAccount.trim(),
        password: pwdPassword,
        show_browser: pwdShowBrowser,
      })
      if (!isCurrentPwdLoginRequest()) {
        if (result.session_id) {
          await cancelPwdSession(result.session_id)
        }
        return
      }
      if (result.success && result.session_id) {
        pwdSessionIdRef.current = result.session_id
        setPwdSessionId(result.session_id)
        addToast({ type: 'info', message: '登录任务已启动，请等待...' })
        // 开始轮询状态
        startPwdCheck(result.session_id)
      } else {
        setPwdStatus('failed')
        setPwdErrorMessage(result.message || '登录失败')
        addToast({ type: 'error', message: result.message || '登录失败' })
      }
    } catch {
      if (!isCurrentPwdLoginRequest()) return
      setPwdStatus('failed')
      setPwdErrorMessage('登录请求失败')
      addToast({ type: 'error', message: '登录请求失败' })
    } finally {
      if (isCurrentPwdLoginRequest()) {
        setPwdLoading(false)
      }
    }
  }

  // ==================== 手动输入 ====================
  const handleManualAdd = async (e: FormEvent) => {
    e.preventDefault()
    if (!manualAccountId.trim()) {
      addToast({ type: 'warning', message: '请输入账号ID' })
      return
    }
    if (!manualCookie.trim()) {
      addToast({ type: 'warning', message: '请输入Cookie' })
      return
    }

    setManualLoading(true)
    try {
      const result = await addAccount({
        id: manualAccountId.trim(),
        cookie: manualCookie.trim(),
      })
      // 后端返回 {msg: 'success'} 或 {success: true}
      if (result.success || result.msg === 'success') {
        addToast({ type: 'success', message: '账号添加成功' })
        closeModal()
        loadAccounts()
      } else {
        addToast({ type: 'error', message: result.message || result.detail || '添加失败' })
      }
    } catch (error: unknown) {
      // 获取后端返回的错误信息
      const axiosError = error as { response?: { data?: { detail?: string; message?: string } } }
      const errorMessage = axiosError.response?.data?.detail || axiosError.response?.data?.message || '添加账号失败'
      addToast({ type: 'error', message: errorMessage })
    } finally {
      setManualLoading(false)
    }
  }

  const handleToggleEnabled = async (account: AccountDetail) => {
    try {
      const result = await updateAccountStatus(account.id, !account.enabled)
      if (!result.success) {
        addToast({ type: 'error', message: result.message || '操作失败' })
        return
      }
      addToast({ type: 'success', message: account.enabled ? '账号已禁用' : '账号已启用' })
      await loadAccounts()
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '操作失败') })
    }
  }

  const getBatchFailedMessage = (
    message: string | undefined,
    failedItems: Array<{ account_id: string; message: string }> | undefined,
    fallback: string,
  ) => {
    const failedMessage = failedItems
      ?.slice(0, 3)
      .map(item => `${item.account_id}：${item.message}`)
      .join('；')
    return failedMessage ? `${message || fallback}；${failedMessage}` : message || fallback
  }

  const handleBatchToggleEnabled = async (enabled: boolean) => {
    if (selectedCount === 0) {
      addToast({ type: 'warning', message: '请先选择账号' })
      return
    }

    const targetAccountIds = accounts
      .filter(account => selectedAccountIds.includes(account.id) && account.enabled !== enabled)
      .map(account => account.id)

    if (targetAccountIds.length === 0) {
      addToast({ type: 'warning', message: enabled ? '所选账号已全部启用' : '所选账号已全部禁用' })
      return
    }

    setBatchAction(enabled ? 'enable' : 'disable')
    try {
      const result = await updateAccountsStatusBatch(targetAccountIds, enabled)
      if (result.success) {
        addToast({ type: 'success', message: result.message || (enabled ? '批量启动成功' : '批量禁用成功') })
      } else {
        addToast({
          type: 'error',
          message: getBatchFailedMessage(result.message, result.data?.failed_items, enabled ? '批量启动失败' : '批量禁用失败'),
        })
      }
      setSelectedAccountIds([])
      await loadAccounts()
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, enabled ? '批量启动失败' : '批量禁用失败') })
    } finally {
      setBatchAction(null)
    }
  }

  const handleBatchCloseNotice = async () => {
    if (selectedCount === 0) {
      addToast({ type: 'warning', message: '请先选择账号' })
      return
    }

    setBatchAction('close-notice')
    try {
      const result = await closeAccountsNoticeBatch(selectedAccountIds)
      if (result.success) {
        addToast({ type: 'success', message: result.message || '批量关闭通知成功' })
      } else {
        addToast({
          type: 'error',
          message: getBatchFailedMessage(result.message, result.data?.failed_items, '批量关闭通知失败'),
        })
      }
      setSelectedAccountIds([])
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '批量关闭通知失败') })
    } finally {
      setBatchAction(null)
    }
  }

  const handleBatchClearTokenCache = async () => {
    if (selectedCount === 0) {
      addToast({ type: 'warning', message: '请先选择账号' })
      return
    }

    setBatchAction('clear-token')
    try {
      const result = await clearTokenCacheBatch(selectedAccountIds)
      if (result.success) {
        addToast({ type: 'success', message: result.message || '批量清除Token缓存并重启成功' })
      } else {
        addToast({
          type: 'error',
          message: getBatchFailedMessage(result.message, result.data?.failed_items, '批量清除Token缓存失败'),
        })
      }
      setSelectedAccountIds([])
      await loadAccounts()
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '批量清除Token缓存失败') })
    } finally {
      setBatchAction(null)
    }
  }

  const handleBatchRenewLogin = async () => {
    if (selectedCount === 0) {
      addToast({ type: 'warning', message: '请先选择账号' })
      return
    }

    setBatchAction('renew-login')
    try {
      const { renewAccountLoginBatch } = await import('@/api/accounts')
      const result = await renewAccountLoginBatch(selectedAccountIds)
      if (result.success) {
        const data = result.data as { success_count?: number; failed_count?: number; results?: Array<{ account_name?: string; success: boolean; message: string }> } | undefined
        const failedCount = data?.failed_count || 0
        if (failedCount > 0) {
          const failedMessages = (data?.results || []).filter(r => !r.success).map(r => `${r.account_name || '未知'}: ${r.message}`).join('；')
          addToast({ type: 'warning', message: `${result.message}${failedMessages ? '。' + failedMessages : ''}` })
        } else {
          addToast({ type: 'success', message: result.message || '批量账号续期成功' })
        }
      } else {
        addToast({ type: 'error', message: result.message || '批量账号续期失败' })
      }
      setSelectedAccountIds([])
      await loadAccounts()
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '批量账号续期失败') })
    } finally {
      setBatchAction(null)
    }
  }

  const handleBatchRate = async () => {
    if (selectedCount === 0) {
      addToast({ type: 'warning', message: '请先选择账号' })
      return
    }

    setBatchAction('batch-rate')
    try {
      const { batchRateOrders } = await import('@/api/autoRate')
      const result = await batchRateOrders(selectedAccountIds)
      if (result.success) {
        const data = result.data
        if (data) {
          const details = data.details || []
          const failedAccounts = details.filter(d => !d.success)
          if (failedAccounts.length > 0) {
            const failedMsg = failedAccounts.slice(0, 3).map(d => `${d.account_id}：${d.message}`).join('；')
            addToast({ type: 'warning', message: `${result.message}。${failedMsg}` })
          } else {
            addToast({ type: 'success', message: result.message || '批量补评价完成' })
          }
        } else {
          addToast({ type: 'success', message: result.message || '批量补评价完成' })
        }
      } else {
        addToast({ type: 'error', message: result.message || '批量补评价失败' })
      }
      setSelectedAccountIds([])
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '批量补评价失败') })
    } finally {
      setBatchAction(null)
    }
  }

  const handleExport = async () => {
    setExporting(true)
    try {
      const blob = await exportAccountsExcel({
        account_ids: selectedCount > 0 ? selectedAccountIds : undefined,
        status: selectedCount > 0 ? null : filters.status,
        account_id: selectedCount > 0 ? null : filters.account_id,
        has_password: selectedCount > 0 ? null : filters.has_password,
      })
      // 触发下载
      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `账号导出_${new Date().toISOString().slice(0, 10)}.xlsx`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      window.URL.revokeObjectURL(url)
      addToast({ type: 'success', message: selectedCount > 0 ? `已导出 ${selectedCount} 个账号` : '已导出全部账号' })
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '导出失败') })
    } finally {
      setExporting(false)
    }
  }

  const handleImport = async (enableAll: boolean) => {
    if (!importFile) {
      addToast({ type: 'warning', message: '请先选择文件' })
      return
    }
    setImporting(true)
    try {
      const result = await importAccountsExcel(importFile, enableAll)
      if (result.success) {
        addToast({ type: 'success', message: result.message })
        if (result.data?.errors && result.data.errors.length > 0) {
          addToast({ type: 'warning', message: `部分数据导入异常：${result.data.errors.slice(0, 3).join('；')}` })
        }
        setShowImportModal(false)
        setImportFile(null)
        await loadAccounts()
      } else {
        addToast({ type: 'error', message: result.message || '导入失败' })
      }
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '导入失败') })
    } finally {
      setImporting(false)
    }
  }

  const handleDelete = async (id: string) => {
    setDeleting(true)
    try {
      await deleteAccount(id)
      addToast({ type: 'success', message: '删除成功' })
      setDeleteAccountConfirm({ open: false, id: null })
      loadAccounts()
    } catch {
      addToast({ type: 'error', message: '删除失败' })
    } finally {
      setDeleting(false)
    }
  }

  // ==================== 编辑账号 ====================
  const openEditModal = (account: AccountDetail) => {
    setEditingAccount(account)
    setEditNote(account.note || '')
    setEditCookie(account.cookie || '')
    setEditAutoConfirm(account.auto_confirm || false)
    setEditPauseDuration(account.pause_duration || 0)
    setEditUsername(account.username || '')
    setEditPassword(account.login_password || '')
    setEditShowBrowser(account.show_browser || false)
    setActiveModal('edit')
  }

  const handleEditSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!editingAccount) return

    setEditSaving(true)
    try {
      // 分别调用不同的 API 更新不同字段
      const promises: Promise<unknown>[] = []

      // 更新备注
      if (editNote.trim() !== (editingAccount.note || '')) {
        promises.push(updateAccountRemark(editingAccount.id, editNote.trim()))
      }

      // 更新 Cookie 值
      if (editCookie.trim() && editCookie.trim() !== editingAccount.cookie) {
        promises.push(updateAccountCookie(editingAccount.id, editCookie.trim()))
      }

      // 更新暂停时间
      if (editPauseDuration !== (editingAccount.pause_duration || 0)) {
        promises.push(updateAccountPauseDuration(editingAccount.id, editPauseDuration))
      }

      // 更新登录信息（用户名、密码、显示浏览器）
      const loginInfoChanged = 
        editUsername !== (editingAccount.username || '') ||
        editPassword !== (editingAccount.login_password || '') ||
        editShowBrowser !== (editingAccount.show_browser || false)
      
      if (loginInfoChanged) {
        promises.push(updateAccountLoginInfo(editingAccount.id, {
          username: editUsername,
          login_password: editPassword,
          show_browser: editShowBrowser,
        }))
      }

      await Promise.all(promises)
      addToast({ type: 'success', message: '账号信息已更新' })
      closeModal()
      loadAccounts()
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setEditSaving(false)
    }
  }

  // ==================== 默认回复管理 ====================
  const openDefaultReplyModal = async (account: AccountWithKeywordCount) => {
    setDefaultReplyAccount(account)
    setDefaultReplyContent('')
    setDefaultReplyImage('')
    setDefaultReplyEnabled(false)
    setDefaultReplyOnce(false)
    setDefaultReplyType('text')
    setDefaultReplyApiUrl('')
    setDefaultReplyApiTimeout(80)
    setDefaultReplyLocation(EMPTY_LOCATION_REPLY)
    setActiveModal('default-reply')
    
    // 加载当前默认回复
    try {
      const result = await getDefaultReply(account.id)
      setDefaultReplyContent(result.default_reply || '')
      setDefaultReplyImage(result.reply_image || '')
      setDefaultReplyEnabled(result.enabled || false)
      setDefaultReplyOnce(result.reply_once || false)
      setDefaultReplyType(normalizeDefaultReplyType(result.reply_type))
      setDefaultReplyApiUrl(result.api_url || '')
      setDefaultReplyApiTimeout(result.api_timeout || 80)
      setDefaultReplyLocation({
        location_name: result.location_name || '',
        location_longitude: result.location_longitude || '',
        location_latitude: result.location_latitude || '',
        location_title: result.location_title || DEFAULT_LOCATION_TITLE,
        location_subtitle: result.location_subtitle || '',
      })
    } catch {
      // ignore
    }
  }

  const handleSaveDefaultReply = async () => {
    if (!defaultReplyAccount) return
    if (defaultReplyType === 'api' && !defaultReplyApiUrl.trim()) {
      addToast({ type: 'warning', message: '请输入 API 地址' })
      return
    }
    if (defaultReplyType === 'external_contact') {
      const [remoteUrl, remoteSecret] = await Promise.all([
        getUserSetting('location_chat.remote_url'),
        getUserSetting('location_chat.remote_secret_key'),
      ])
      if (!remoteUrl.success || !remoteUrl.value?.trim() || !remoteSecret.success || !remoteSecret.value?.trim()) {
        addToast({ type: 'warning', message: '请先到个人设置的远程URL配置中填写位置聊天远程URL和秘钥' })
        return
      }
      if (!defaultReplyLocation.location_name || !defaultReplyLocation.location_longitude || !defaultReplyLocation.location_latitude) {
        addToast({ type: 'warning', message: '请选择带经纬度的定位信息' })
        return
      }
      if (!defaultReplyLocation.location_title.trim()) {
        setDefaultReplyLocation((current) => ({ ...current, location_title: DEFAULT_LOCATION_TITLE }))
      }
    }
    
    try {
      setDefaultReplySaving(true)
      const result = await updateDefaultReply(
        defaultReplyAccount.id,
        defaultReplyContent,
        defaultReplyEnabled,
        defaultReplyOnce,
        defaultReplyImage,
        defaultReplyType,
        defaultReplyApiUrl,
        defaultReplyApiTimeout,
        { ...defaultReplyLocation, location_title: defaultReplyLocation.location_title.trim() || DEFAULT_LOCATION_TITLE }
      )
      if (result.success) {
        addToast({ type: 'success', message: '默认回复已保存' })
        closeModal()
        loadAccounts() // 刷新账号列表
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch (error) {
      console.error('保存默认回复失败:', error)
      addToast({ type: 'error', message: '保存失败，请检查网络连接' })
    } finally {
      setDefaultReplySaving(false)
    }
  }

  // 上传默认回复图片
  const handleDefaultReplyImageUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !defaultReplyAccount) return
    
    // 验证文件类型
    if (!file.type.startsWith('image/')) {
      addToast({ type: 'error', message: '只支持上传图片文件' })
      return
    }
    
    // 验证文件大小（最大5MB）
    if (file.size > 5 * 1024 * 1024) {
      addToast({ type: 'error', message: '图片大小不能超过5MB' })
      return
    }
    
    try {
      setDefaultReplyImageUploading(true)
      const result = await uploadDefaultReplyImage(defaultReplyAccount.id, file)
      if (result.success && result.image_url) {
        setDefaultReplyImage(result.image_url)
        addToast({ type: 'success', message: '图片上传成功' })
      } else {
        addToast({ type: 'error', message: result.message || '图片上传失败' })
      }
    } catch {
      addToast({ type: 'error', message: '图片上传失败' })
    } finally {
      setDefaultReplyImageUploading(false)
      // 清空input，允许重复上传同一文件
      if (defaultReplyImageInputRef.current) {
        defaultReplyImageInputRef.current.value = ''
      }
    }
  }

  // ==================== AI回复开关 ====================
  const handleToggleAI = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.aiEnabled
    try {
      if (newEnabled) {
        const settings = await getAIReplySettings(account.id)
        const missingItems = getAIConfigMissingItems({
          provider_type: settings.provider_type,
          base_url: settings.base_url,
          api_key: settings.api_key,
          model_name: settings.model_name,
        })
        if (missingItems.length > 0) {
          addToast({ type: 'warning', message: getAIConfigIncompleteMessage(missingItems) })
          return
        }
      }
      const result = await updateAIReplySettings(account.id, { ai_enabled: newEnabled })
      if (!result.success) {
        addToast({ type: 'warning', message: result.message || 'AI配置未填写完整，无法开启AI回复' })
        return
      }
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, aiEnabled: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `AI回复已${newEnabled ? '开启' : '关闭'}` })
      await loadAccounts()
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '操作失败') })
    }
  }

  // ==================== 定时补发货开关 ====================
  const handleToggleScheduledRedelivery = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.scheduled_redelivery
    try {
      await updateAccountScheduledRedelivery(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, scheduled_redelivery: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `定时补发货已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '操作失败' })
    }
  }

  // ==================== 定时补评价开关 ====================
  const handleToggleScheduledRate = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.scheduled_rate
    try {
      await updateAccountScheduledRate(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, scheduled_rate: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `定时补评价已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '操作失败' })
    }
  }

  // ==================== 商品自动擦亮开关 ====================
  const handleToggleAutoPolish = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.auto_polish
    try {
      await updateAccountAutoPolish(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, auto_polish: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `商品自动擦亮已${newEnabled ? '开启' : '关闭'}` })
    } catch (error) {
      console.error('更新商品自动擦亮开关失败:', error)
      addToast({ type: 'error', message: '更新商品自动擦亮开关失败' })
    }
  }

  // ==================== 发货成功再发卡券开关 ====================
  const handleToggleConfirmBeforeSend = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.confirm_before_send
    try {
      await updateAccountConfirmBeforeSend(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, confirm_before_send: newEnabled, ...(newEnabled ? { send_before_confirm: false, only_send_card: false } : {}) } : a,
      ))
      addToast({ type: 'success', message: `发货成功再发卡券已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '更新发货成功再发卡券开关失败' })
    }
  }

  // ==================== 卡券发送成功再确认发货开关 ====================
  const handleToggleSendBeforeConfirm = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.send_before_confirm
    try {
      await updateAccountSendBeforeConfirm(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, send_before_confirm: newEnabled, ...(newEnabled ? { confirm_before_send: false, only_send_card: false } : {}) } : a,
      ))
      addToast({ type: 'success', message: `卡券发送成功再确认发货已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '更新卡券发送成功再确认发货开关失败' })
    }
  }

  // ==================== 只发卡券不确认发货开关 ====================
  const handleToggleOnlySendCard = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.only_send_card
    try {
      await updateAccountOnlySendCard(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id
          ? { ...a, only_send_card: newEnabled, ...(newEnabled ? { auto_confirm: false, confirm_before_send: false, send_before_confirm: false } : {}) }
          : a,
      ))
      addToast({ type: 'success', message: `只发卡券不确认发货已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '更新只发卡券不确认发货开关失败' })
    }
  }

  // ==================== 自动求小红花开关 ====================
  const handleToggleAutoRedFlower = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.auto_red_flower
    try {
      const result = await updateAccountAutoRedFlower(account.id, newEnabled)
      if (!result.success) {
        addToast({ type: 'error', message: result.message || '更新自动求小红花开关失败' })
        return
      }
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, auto_red_flower: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `自动求小红花已${newEnabled ? '开启' : '关闭'}` })
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '更新自动求小红花开关失败') })
    }
  }

  // ==================== 已下单用户禁止AI回复开关 ====================
  const handleToggleAiReplyBlockOrderedUsers = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.ai_reply_block_ordered_users
    try {
      const result = await updateAccountAiReplyBlockOrderedUsers(account.id, newEnabled)
      if (!result.success) {
        addToast({ type: 'error', message: result.message || '更新已下单用户禁止AI回复开关失败' })
        return
      }
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, ai_reply_block_ordered_users: newEnabled } : a,
      ))
      addToast({ type: 'success', message: `已下单用户禁止AI回复已${newEnabled ? '开启' : '关闭'}` })
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '更新已下单用户禁止AI回复开关失败') })
    }
  }

  // ==================== 自动确认发货开关 ====================
  const handleToggleAutoConfirm = async (account: AccountWithKeywordCount) => {
    const newEnabled = !account.auto_confirm
    try {
      await updateAccountAutoConfirm(account.id, newEnabled)
      setAccounts(prev => prev.map(a =>
        a.id === account.id ? { ...a, auto_confirm: newEnabled, ...(newEnabled ? { only_send_card: false } : {}) } : a,
      ))
      addToast({ type: 'success', message: `自动确认发货已${newEnabled ? '开启' : '关闭'}` })
    } catch {
      addToast({ type: 'error', message: '操作失败' })
    }
  }

  // ==================== AI设置管理 ====================
  const openAISettings = async (account: AccountWithKeywordCount) => {
    setAiSettingsAccount(account)
    setActiveModal('ai-settings')
    setAiSettingsLoading(true)
    setAiModelOptions([])
    try {
      const settings = await getAIReplySettings(account.id)
      const providerType = (settings.provider_type as AIProviderType) || 'openai_compatible'
      setAiProviderType(providerType)
      setAiEnabled(settings.ai_enabled ?? settings.enabled ?? false)
      setAiApiUrl(settings.base_url ?? AI_PROVIDER_DEFAULT_BASE_URLS[providerType])
      setAiApiKey(settings.api_key ?? '')
      setAiModelName(settings.model_name ?? 'qwen-plus')
      setAiMaxDiscountPercent(settings.max_discount_percent ?? 10)
      setAiMaxDiscountAmount(settings.max_discount_amount ?? 100)
      setAiMaxBargainRounds(settings.max_bargain_rounds ?? 3)
      setAiCustomPrompts(settings.custom_prompts ?? '')
      setAiPersona(settings.ai_persona ?? '')
      setAiAccountNotes((settings as any).ai_account_notes ?? '')
      setAiChatMode(((settings.ai_chat_mode as 'off' | 'quote_only' | 'quote_guide' | 'full') || 'quote_guide'))
      setAiTrainMessages([])
      setAiTrainInput('')
      setAiTrainDraftPersona(settings.ai_persona ?? '')
      const formatTime = (t: string | undefined | null) => {
        if (!t) return ''
        const parts = t.split(':')
        return parts.length >= 2 ? `${parts[0].padStart(2, '0')}:${parts[1].padStart(2, '0')}` : t
      }
      setAiTimeRangeStart(formatTime(settings.ai_time_range_start))
      setAiTimeRangeEnd(formatTime(settings.ai_time_range_end))
      setAiManualReplyPauseEnabled(settings.manual_reply_ai_pause_enabled ?? false)
      setAiManualReplyPauseMinutes(settings.manual_reply_ai_pause_minutes ?? 10)
    } catch (error) {
      const detail = getApiErrorMessage(error, '加载AI设置失败')
      addToast({ type: 'error', message: detail })
    } finally {
      setAiSettingsLoading(false)
    }
  }

  // 切换AI服务商预设：自动填好 API 地址和常用模型
  const handleAIProviderPresetChange = (presetKey: string) => {
    const preset = AI_PROVIDER_PRESETS.find(p => p.key === presetKey)
    if (!preset) return
    setAiProviderType(preset.provider_type)
    if (preset.base_url) setAiApiUrl(preset.base_url)
    if (preset.models.length > 0) {
      const options = preset.models.map(id => ({ id, name: '' }))
      setAiModelOptions(options)
      if (!preset.models.includes(aiModelName)) setAiModelName(preset.models[0])
    } else {
      setAiModelOptions([])
    }
    setShowAiModelDropdown(false)
  }

  // 当前选中的预设（按 API 地址反查，未命中则视为自定义）
  const currentAIProviderPreset: AIProviderPreset | undefined =
    findAIProviderPreset(aiProviderType, aiApiUrl) || AI_PROVIDER_PRESETS.find(p => p.key === 'custom')

  // 切换AI服务商类型时，自动联动默认API地址（如果当前地址为空或仍是其他服务商默认地址）
  // Key/地址/模型统一由「AI 总控」提供；账号这里不再强制填 Key
  const getCurrentAIConfigMissingItems = () => []

  const handleToggleAIEnabledInModal = () => {
    if (aiEnabled) {
      setAiEnabled(false)
      return
    }
    const missingItems = getCurrentAIConfigMissingItems()
    if (missingItems.length > 0) {
      addToast({ type: 'warning', message: getAIConfigIncompleteMessage(missingItems) })
      return
    }
    setAiEnabled(true)
  }

  // 手动获取模型列表
  const handleFetchAIModels = async () => {
    if (!aiApiKey) {
      addToast({ type: 'warning', message: '请先填写API Key' })
      return
    }
    if (aiProviderType === 'dashscope_app') {
      addToast({ type: 'warning', message: 'DashScope应用API不支持自动获取模型列表，请手动填写模型名称' })
      return
    }
    try {
      setAiModelsLoading(true)
      const result = await fetchAIModels({
        provider_type: aiProviderType,
        base_url: aiApiUrl || AI_PROVIDER_DEFAULT_BASE_URLS[aiProviderType],
        api_key: aiApiKey,
      })
      const models = result.data?.models ?? []
      // 不论成功失败，都按返回结果设置（失败时为空数组，前端自动回退为普通文本框输入）
      setAiModelOptions(models)
      setShowAiModelDropdown(false)
      if (result.success && models.length > 0) {
        addToast({ type: 'success', message: result.message || `获取到 ${models.length} 个模型` })
        if (!models.some(m => m.id === aiModelName)) {
          setAiModelName(models[0].id)
        }
      } else {
        // 失败或空列表：提示用户改用手动输入
        addToast({
          type: 'warning',
          message: result.message || '未获取到模型列表，请直接在文本框输入模型名称',
        })
      }
    } catch (error) {
      // 异常时同样清空选项，让 UI 回到文本框输入模式
      setAiModelOptions([])
      setShowAiModelDropdown(false)
      const detail = getApiErrorMessage(error, '获取模型列表失败，请直接在文本框输入模型名称')
      addToast({ type: 'error', message: detail })
    } finally {
      setAiModelsLoading(false)
    }
  }

  const handleSaveAISettings = async () => {
    if (!aiSettingsAccount) return
    if (aiEnabled) {
      const missingItems = getCurrentAIConfigMissingItems()
      if (missingItems.length > 0) {
        addToast({ type: 'warning', message: getAIConfigIncompleteMessage(missingItems) })
        return
      }
    }
    try {
      setAiSettingsSaving(true)
      const result = await updateAIReplySettings(aiSettingsAccount.id, {
        ai_enabled: aiEnabled,
        provider_type: aiProviderType,
        base_url: aiApiUrl,
        api_key: aiApiKey,
        model_name: aiModelName,
        max_discount_percent: aiMaxDiscountPercent,
        max_discount_amount: aiMaxDiscountAmount,
        max_bargain_rounds: aiMaxBargainRounds,
        custom_prompts: aiCustomPrompts,
        ai_persona: aiPersona,
        ai_account_notes: aiAccountNotes,
        ai_chat_mode: aiChatMode,
        ai_time_range_start: aiTimeRangeStart,
        ai_time_range_end: aiTimeRangeEnd,
        manual_reply_ai_pause_enabled: aiManualReplyPauseEnabled,
        manual_reply_ai_pause_minutes: aiManualReplyPauseMinutes,
      })
      if (!result.success) {
        addToast({ type: 'warning', message: result.message || 'AI配置未填写完整，无法开启AI回复' })
        return
      }
      // 更新本地状态
      setAccounts(prev => prev.map(a =>
        a.id === aiSettingsAccount.id ? { ...a, aiEnabled } : a,
      ))
      addToast({ type: 'success', message: 'AI设置已保存' })
      closeModal()
      await loadAccounts()
    } catch (error) {
      const detail = getApiErrorMessage(error, '保存失败')
      addToast({ type: 'error', message: detail })
    } finally {
      setAiSettingsSaving(false)
    }
  }

  // 测试AI连接
  const handleTestAI = async () => {
    if (!aiSettingsAccount) return
    const missingItems = getCurrentAIConfigMissingItems()
    if (missingItems.length > 0) {
      addToast({ type: 'warning', message: getAIConfigIncompleteMessage(missingItems) })
      return
    }
    // 先保存设置再测试
    try {
      setAiTesting(true)
      const saveResult = await updateAIReplySettings(aiSettingsAccount.id, {
        ai_enabled: aiEnabled,
        provider_type: aiProviderType,
        base_url: aiApiUrl,
        api_key: aiApiKey,
        model_name: aiModelName,
        max_discount_percent: aiMaxDiscountPercent,
        max_discount_amount: aiMaxDiscountAmount,
        max_bargain_rounds: aiMaxBargainRounds,
        custom_prompts: aiCustomPrompts,
        ai_persona: aiPersona,
        ai_account_notes: aiAccountNotes,
        ai_chat_mode: aiChatMode,
        ai_time_range_start: aiTimeRangeStart,
        ai_time_range_end: aiTimeRangeEnd,
        manual_reply_ai_pause_enabled: aiManualReplyPauseEnabled,
        manual_reply_ai_pause_minutes: aiManualReplyPauseMinutes,
      })
      if (!saveResult.success) {
        addToast({ type: 'warning', message: saveResult.message || 'AI配置未填写完整，无法测试AI连接' })
        return
      }
      const result = await testAIConnection(aiSettingsAccount.id)
      if (result.success) {
        addToast({ type: 'success', message: result.message || 'AI连接测试成功' })
      } else {
        addToast({ type: 'error', message: result.message || 'AI连接测试失败' })
      }
    } catch (error) {
      const detail = getApiErrorMessage(error, 'AI连接测试失败')
      addToast({ type: 'error', message: detail })
    } finally {
      setAiTesting(false)
    }
  }

  // ==================== AI 对话式训练 ====================
  const openAITrain = () => {
    if (!aiSettingsAccount) return
    const missingItems = getCurrentAIConfigMissingItems()
    if (missingItems.length > 0) {
      addToast({ type: 'warning', message: `${getAIConfigIncompleteMessage(missingItems)}（训练要用到模型）` })
      return
    }
    if (aiTrainMessages.length === 0) {
      setAiTrainMessages([{
        role: 'assistant',
        content: '我是你的客服 AI。你直接告诉我：该怎么称呼你、对客户用什么语气、报完价要不要催下单。我按你说的来。',
      }])
    }
    setAiTrainDraftPersona(aiPersona)
    setActiveModal('ai-train')
  }

  const handleSendAITrain = async () => {
    const text = aiTrainInput.trim()
    if (!text || !aiSettingsAccount || aiTrainSending) return
    const nextMessages = [...aiTrainMessages, { role: 'user' as const, content: text }]
    setAiTrainMessages(nextMessages)
    setAiTrainInput('')
    try {
      setAiTrainSending(true)
      // 第一句是 AI 的自我介绍，不参与训练上下文
      const history = nextMessages.filter((m, i) => !(i === 0 && m.role === 'assistant'))
      const result = await trainAIPersona(aiSettingsAccount.id, history, aiPersona)
      if (!result.success || !result.data) {
        addToast({ type: 'error', message: result.message || '训练失败了，检查下 Key 或模型' })
        return
      }
      setAiTrainMessages(prev => [...prev, { role: 'assistant', content: result.data!.reply }])
      if (result.data.persona) setAiTrainDraftPersona(result.data.persona)
    } catch (error) {
      addToast({ type: 'error', message: getApiErrorMessage(error, '训练请求失败') })
    } finally {
      setAiTrainSending(false)
    }
  }

  const handleAdoptPersona = () => {
    if (!aiTrainDraftPersona.trim()) {
      addToast({ type: 'warning', message: '还没有生成人设，先聊两句' })
      return
    }
    setAiPersona(aiTrainDraftPersona)
    setActiveModal('ai-settings')
    addToast({ type: 'success', message: '已填入人设，记得点保存' })
  }

  // ==================== 代理设置管理 ====================
  const openProxySettings = async (account: AccountWithKeywordCount) => {
    setProxySettingsAccount(account)
    setActiveModal('proxy-settings')
    setProxySettingsLoading(true)
    // 重置状态
    setProxyType('none')
    setProxyHost('')
    setProxyPort('')
    setProxyUser('')
    setProxyPass('')
    
    try {
      const result = await getProxyConfig(account.id)
      if (result.success && result.data) {
        setProxyType(result.data.proxy_type || 'none')
        setProxyHost(result.data.proxy_host || '')
        setProxyPort(result.data.proxy_port || '')
        setProxyUser(result.data.proxy_user || '')
        setProxyPass(result.data.proxy_pass || '')
      }
    } catch {
      addToast({ type: 'error', message: '加载代理配置失败' })
    } finally {
      setProxySettingsLoading(false)
    }
  }

  const handleSaveProxySettings = async () => {
    if (!proxySettingsAccount) return
    
    // 验证
    if (proxyType !== 'none') {
      if (!proxyHost.trim()) {
        addToast({ type: 'warning', message: '请输入代理地址' })
        return
      }
      if (!proxyPort || proxyPort <= 0) {
        addToast({ type: 'warning', message: '请输入有效的代理端口' })
        return
      }
    }
    
    try {
      setProxySettingsSaving(true)
      const config: ProxyConfig = {
        proxy_type: proxyType,
        proxy_host: proxyType !== 'none' ? proxyHost.trim() : undefined,
        proxy_port: proxyType !== 'none' ? Number(proxyPort) : undefined,
        proxy_user: proxyType !== 'none' && proxyUser.trim() ? proxyUser.trim() : undefined,
        proxy_pass: proxyType !== 'none' && proxyPass ? proxyPass : undefined,
      }
      const result = await updateProxyConfig(proxySettingsAccount.id, config)
      if (result.success) {
        addToast({ type: 'success', message: '代理配置已保存' })
        closeModal()
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch {
      addToast({ type: 'error', message: '保存代理配置失败' })
    } finally {
      setProxySettingsSaving(false)
    }
  }

  // ==================== 消息等待时间设置 ====================
  const openMessageExpireTimeModal = (account: AccountWithKeywordCount) => {
    // 从最新的 accounts 列表中获取账号数据，确保使用最新值
    const latestAccount = accounts.find(a => a.id === account.id) || account
    setMessageExpireTimeAccount(latestAccount)
    setMessageExpireTime(latestAccount.message_expire_time ?? 3600)
    setActiveModal('message-expire-time')
  }

  // ==================== 禁止发货设置 ====================
  const openDeliveryDisabledModal = (account: AccountWithKeywordCount) => {
    setDeliveryDisabledAccount(account)
    setActiveModal('delivery-disabled')
  }

  // ==================== 退款订单注销设置 ====================
  const openRefundCancelModal = (account: AccountWithKeywordCount) => {
    setRefundCancelAccount(account)
    setActiveModal('refund-cancel')
  }

  // ==================== 同意后发货设置 ====================
  const openAgreeDeliverModal = (account: AccountWithKeywordCount) => {
    setAgreeDeliverAccount(account)
    setActiveModal('agree-deliver')
  }

  const handleSaveMessageExpireTime = async () => {
    if (!messageExpireTimeAccount) return

    try {
      setMessageExpireTimeSaving(true)
      const result = await updateAccountMessageExpireTime(messageExpireTimeAccount.id, messageExpireTime)
      if (result.success) {
        // 更新本地账号列表中的 message_expire_time
        setAccounts(prev => prev.map(a =>
          a.id === messageExpireTimeAccount.id ? { ...a, message_expire_time: messageExpireTime } : a
        ))
        addToast({ type: 'success', message: '相同消息等待时间已保存' })
        closeModal()
        await loadAccounts()
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setMessageExpireTimeSaving(false)
    }
  }

  // ==================== 自动回复延迟设置 ====================
  const openReplyDelayModal = (account: AccountWithKeywordCount) => {
    setReplyDelayAccount(account)
    setReplyDelay(account.reply_delay_seconds || 0)
    setActiveModal('reply-delay')
  }

  // ==================== 回复策略（四档开关 + 防风控） ====================
  // 列表上的一键开关：忙的时候点成「托管中」，闲的时候点成「人工」自己聊。
  const handleQuickToggleReplyMode = async (account: AccountWithKeywordCount) => {
    const cur = String((account as any).reply_mode || 'auto')
    const next = cur === 'off' ? 'auto' : 'off'
    setReplyModeTogglingId(account.id)
    try {
      await updateAccountReplyPolicy(account.id, { reply_mode: next as 'auto' | 'off' })
      setAccounts((prev) =>
        prev.map((a) => (a.id === account.id ? ({ ...a, reply_mode: next } as any) : a))
      )
      addToast({
        type: next === 'off' ? 'warning' : 'success',
        message:
          next === 'off'
            ? '已切到人工接管：该账号的自动回复（含票务报价）立即停止'
            : '已开启自动托管：客户问价会由票务报价自动回复',
      })
    } catch (e) {
      addToast({ type: 'error', message: getApiErrorMessage(e, '切换失败') })
    } finally {
      setReplyModeTogglingId(null)
    }
  }

  const openReplyPolicyModal = async (account: AccountWithKeywordCount) => {
    setReplyPolicyAccount(account)
    const rc = (account as any).risk_control || {}
    setReplyMode(((account as any).reply_mode as 'auto' | 'ticket_only' | 'quote_only' | 'off') || 'auto')
    setRiskDelayMin(rc.delay_min ?? 3)
    setRiskDelayMax(rc.delay_max ?? 15)
    setRiskRate(rc.rate_per_min ?? 20)
    setRiskRotate(rc.rotate_enabled !== false)
    setAdvancedOpen(false)
    setActiveModal('reply-policy')
    // AI 档位存在另一张表，这里补查一次，才能把"客服工作方式"合成一档
    setWorkModeLoading(true)
    try {
      const s = await getAIReplySettings(account.id)
      const ai = ((s.ai_chat_mode as AiChatMode) || 'quote_guide')
      setWorkAiMode(ai)
      setInitialWorkAiMode(ai)
      setWorkAiEnabled(!!(s.ai_enabled ?? s.enabled))
    } catch {
      setWorkAiMode('quote_guide')
      setInitialWorkAiMode('quote_guide')
      setWorkAiEnabled(false)
    } finally {
      setWorkModeLoading(false)
    }
  }

  const handleSaveReplyPolicy = async () => {
    if (!replyPolicyAccount) return
    if (riskDelayMin > riskDelayMax) {
      addToast({ type: 'error', message: '延迟下限不能大于上限' })
      return
    }
    // 选了要 AI 的档位但 AI 没开：别静默失败，直接告诉他去哪开
    const picked = WORK_MODES.find(
      m => m.reply_mode === replyMode && m.ai_chat_mode === workAiMode,
    )
    if (picked?.needs_ai && !workAiEnabled) {
      addToast({
        type: 'warning',
        message: '这档要 AI 参与，但这个账号的 AI 还没开。已保存档位，请到「AI 设置」里打开 AI 开关',
      })
    }
    try {
      setReplyPolicySaving(true)
      const result = await updateAccountReplyPolicy(replyPolicyAccount.id, {
        reply_mode: replyMode,
        risk_control: {
          delay_min: riskDelayMin,
          delay_max: riskDelayMax,
          rate_per_min: riskRate,
          rotate_enabled: riskRotate,
        },
      })
      if (!result.success) {
        addToast({ type: 'error', message: result.message || '保存失败' })
        return
      }
      // AI 档位只在真的变了才写，避免动到 Key/模型等其它配置
      if (workAiMode !== initialWorkAiMode) {
        await updateAIReplySettings(replyPolicyAccount.id, { ai_chat_mode: workAiMode })
      }
      addToast({ type: 'success', message: '客服工作方式已保存' })
      closeModal()
      loadAccounts()
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setReplyPolicySaving(false)
    }
  }

  const handleSaveReplyDelay = async () => {
    if (!replyDelayAccount) return

    try {
      setReplyDelaySaving(true)
      const result = await updateAccountReplyDelay(replyDelayAccount.id, replyDelay)
      if (result.success) {
        addToast({ type: 'success', message: '自动回复延迟时间已保存' })
        closeModal()
        loadAccounts()
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setReplyDelaySaving(false)
    }
  }

  // ==================== 人脸验证 ====================
  const openFaceVerificationModal = async (account: AccountWithKeywordCount) => {
    setFaceVerificationAccount(account)
    setFaceVerificationScreenshot(null)
    setActiveModal('face-verification')
    setFaceVerificationLoading(true)
    
    try {
      const result = await getFaceVerificationScreenshot(account.id)
      if (result.success && result.screenshot) {
        setFaceVerificationScreenshot(result.screenshot)
      } else {
        addToast({ type: 'warning', message: result.message || '未找到验证截图' })
      }
    } catch {
      addToast({ type: 'error', message: '获取验证截图失败' })
    } finally {
      setFaceVerificationLoading(false)
    }
  }

  const handleDeleteFaceVerification = async () => {
    if (!faceVerificationAccount) return
    
    setDeleting(true)
    try {
      const result = await deleteFaceVerificationScreenshot(faceVerificationAccount.id)
      if (result.success) {
        addToast({ type: 'success', message: '验证截图已删除' })
        setDeleteFaceConfirm(false)
        setFaceVerificationScreenshot(null)
      } else {
        addToast({ type: 'error', message: result.message || '删除失败' })
      }
    } catch {
      addToast({ type: 'error', message: '删除失败' })
    } finally {
      setDeleting(false)
    }
  }

  // ==================== 确认收货消息 ====================
  const openConfirmReceiptModal = async (account: AccountWithKeywordCount) => {
    setConfirmReceiptAccount(account)
    setConfirmReceiptEnabled(false)
    setConfirmReceiptContent('')
    setConfirmReceiptImage('')
    setActiveModal('confirm-receipt')
    
    try {
      const result = await getConfirmReceiptMessage(account.id)
      setConfirmReceiptEnabled(result.enabled || false)
      setConfirmReceiptContent(result.message_content || '')
      setConfirmReceiptImage(result.message_image || '')
    } catch {
      // 忽略错误，使用默认值
    }
  }

  const handleSaveConfirmReceipt = async () => {
    if (!confirmReceiptAccount) return
    
    try {
      setConfirmReceiptSaving(true)
      const result = await updateConfirmReceiptMessage(confirmReceiptAccount.id, {
        enabled: confirmReceiptEnabled,
        message_content: confirmReceiptContent,
        message_image: confirmReceiptImage,
      })
      if (result.success) {
        addToast({ type: 'success', message: '确认收货消息已保存' })
        closeModal()
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setConfirmReceiptSaving(false)
    }
  }

  const handleConfirmReceiptImageUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !confirmReceiptAccount) return
    
    if (!file.type.startsWith('image/')) {
      addToast({ type: 'error', message: '只支持上传图片文件' })
      return
    }
    
    if (file.size > 5 * 1024 * 1024) {
      addToast({ type: 'error', message: '图片大小不能超过5MB' })
      return
    }
    
    try {
      setConfirmReceiptImageUploading(true)
      const result = await uploadConfirmReceiptImage(confirmReceiptAccount.id, file)
      if (result.success && result.image_url) {
        setConfirmReceiptImage(result.image_url)
        addToast({ type: 'success', message: '图片上传成功' })
      } else {
        addToast({ type: 'error', message: result.message || '图片上传失败' })
      }
    } catch {
      addToast({ type: 'error', message: '图片上传失败' })
    } finally {
      setConfirmReceiptImageUploading(false)
      if (confirmReceiptImageInputRef.current) {
        confirmReceiptImageInputRef.current.value = ''
      }
    }
  }

  // ==================== 自动评价配置 ====================
  const openAutoRateModal = async (account: AccountWithKeywordCount) => {
    setAutoRateAccount(account)
    setAutoRateEnabled(false)
    setAutoRateType('text')
    setAutoRateTextContent('不错的买家')
    setAutoRateApiUrl('')
    setAutoRateThanksEnabled(false)
    setAutoRateThanksContent('')
    setActiveModal('auto-rate')
    
    try {
      const result = await getAutoRateConfig(account.id)
      if (result.success && result.data) {
        setAutoRateEnabled(result.data.enabled || false)
        setAutoRateType(result.data.rate_type || 'text')
        setAutoRateTextContent(result.data.text_content || '不错的买家')
        setAutoRateApiUrl(result.data.api_url || '')
        setAutoRateThanksEnabled(result.data.thanks_enabled || false)
        setAutoRateThanksContent(result.data.thanks_content || '')
      }
    } catch {
      // 忽略错误，使用默认值
    }
  }

  const handleSaveAutoRate = async () => {
    if (!autoRateAccount) return
    
    // 验证
    if (autoRateEnabled) {
      if (autoRateType === 'text' && !autoRateTextContent.trim()) {
        addToast({ type: 'warning', message: '请填写评价内容' })
        return
      }
      if (autoRateType === 'api' && !autoRateApiUrl.trim()) {
        addToast({ type: 'warning', message: '请填写API地址' })
        return
      }
    }
    if (autoRateThanksEnabled && !autoRateThanksContent.trim()) {
      addToast({ type: 'warning', message: '请填写好评后发送的消息内容' })
      return
    }
    
    try {
      setAutoRateSaving(true)
      const result = await updateAutoRateConfig(autoRateAccount.id, {
        enabled: autoRateEnabled,
        rate_type: autoRateType,
        text_content: autoRateTextContent,
        api_url: autoRateApiUrl,
        thanks_enabled: autoRateThanksEnabled,
        thanks_content: autoRateThanksContent,
      })
      if (result.success) {
        addToast({ type: 'success', message: '自动评价配置已保存' })
        closeModal()
      } else {
        addToast({ type: 'error', message: result.message || '保存失败' })
      }
    } catch {
      addToast({ type: 'error', message: '保存失败' })
    } finally {
      setAutoRateSaving(false)
    }
  }

  // 组件卸载时清理
  useEffect(() => {
    return () => {
      const activePwdSessionId = pwdSessionIdRef.current
      if (activePwdSessionId) {
        pwdLoginClosedRef.current = true
        pwdLoginRequestIdRef.current += 1
        void cancelPasswordLogin(activePwdSessionId).finally(() => {
          if (pwdSessionIdRef.current === activePwdSessionId) {
            pwdSessionIdRef.current = ''
          }
        })
      }
      clearQrCheck()
      clearPwdCheck()
      clearPwdSuccessCloseTimer()
    }
  }, [clearPwdCheck, clearPwdSuccessCloseTimer, clearQrCheck])

  if (loading) {
    return <PageLoading />
  }

  return (
    <div className="space-y-4">
      {/* 顶部红字提示：滑块验证无法通过或账号持续离线时，引导用户改用远程接口取 Token */}
      <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 dark:border-red-500/30 dark:bg-red-500/10">
        <p className="text-sm font-medium text-red-600 dark:text-red-400">
          如遇滑块验证无法通过或者账号管理在线状态一直离线的场景，可到「系统设置 - 基础设置 - Token获取方式」，调整为远程接口。
        </p>
      </div>

      {/* Header */}
      <div className="page-header flex-between">
        <div>
          <h1 className="page-title">账号管理</h1>
          <p className="page-description">管理闲鱼账号Cookie信息</p>
        </div>
        <button onClick={() => loadAccounts()} className="btn-ios-secondary">
          <RefreshCw className="w-4 h-4" />
          刷新
        </button>
      </div>

      {/* Add Account Card */}
      <div className="vben-card">
        <div className="vben-card-header">
          <h2 className="vben-card-title ">
            <Plus className="w-4 h-4" />
            添加新账号
            <span className="ml-2 text-xs font-normal text-slate-500 dark:text-slate-400">
              获取Cookie工具地址：
              <a
                href="https://github.com/xiejinhe/packet-capture-tool"
                target="_blank"
                rel="noopener noreferrer"
                className="text-blue-600 dark:text-blue-400 hover:underline break-all"
              >
                https://github.com/xiejinhe/packet-capture-tool
              </a>
            </span>
          </h2>
        </div>
        <div className="vben-card-body">
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            {/* 扫码登录 */}
            <button
              onClick={startQRCodeLogin}
              className="flex items-center gap-3 p-4 rounded-md border border-blue-200 dark:border-blue-800 
                         bg-blue-50 dark:bg-blue-900/30 hover:bg-blue-100 dark:hover:bg-blue-900/50 transition-colors text-left"
            >
              <div className="w-10 h-10 rounded-lg bg-blue-600 flex items-center justify-center flex-shrink-0">
                <QrCode className="w-4 h-4 text-white" />
              </div>
              <div>
                <p className="font-medium text-slate-900 dark:text-slate-100 text-sm">扫码登录</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">新账号或老账号掉线，都扫这里恢复</p>
              </div>
            </button>

            {!isExeMode && (
              <button
                onClick={async () => {
                  const passed = await checkAdminPassword()
                  if (!passed) return
                  navigate('/accounts/shared-scan')
                }}
                className="flex items-center gap-3 p-4 rounded-md border border-emerald-200 dark:border-emerald-800 
                           bg-emerald-50 dark:bg-emerald-900/30 hover:bg-emerald-100 dark:hover:bg-emerald-900/50 transition-colors text-left"
              >
                <div className="w-10 h-10 rounded-lg bg-emerald-600 flex items-center justify-center flex-shrink-0">
                  <Globe className="w-4 h-4 text-white" />
                </div>
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100 text-sm">兼职登录</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">在当前界面打开兼职登录页面</p>
                </div>
              </button>
            )}

            {/* 账号密码登录 */}
            <button
              onClick={async () => {
                const passed = await checkAdminPassword()
                if (!passed) return
                setActiveModal('password')
              }}
              className="flex items-center gap-3 p-4 rounded-md border border-slate-200 dark:border-slate-700 
                         hover:border-blue-300 dark:hover:border-blue-700 hover:bg-blue-50 dark:hover:bg-blue-900/30 transition-colors text-left"
            >
              <div className="w-10 h-10 rounded-lg bg-slate-100 dark:bg-slate-700 flex items-center justify-center flex-shrink-0">
                <Key className="w-4 h-4 text-slate-600 dark:text-slate-300" />
              </div>
              <div>
                <p className="font-medium text-slate-900 dark:text-slate-100 text-sm">账号密码</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">使用账号和密码</p>
              </div>
            </button>

            {/* 手动输入 */}
            <button
              onClick={async () => {
                const passed = await checkAdminPassword()
                if (!passed) return
                setActiveModal('manual')
              }}
              className="flex items-center gap-3 p-4 rounded-md border border-slate-200 dark:border-slate-700 
                         hover:border-blue-300 dark:hover:border-blue-700 hover:bg-blue-50 dark:hover:bg-blue-900/30 transition-colors text-left"
            >
              <div className="w-10 h-10 rounded-lg bg-slate-100 dark:bg-slate-700 flex items-center justify-center flex-shrink-0">
                <Edit2 className="w-4 h-4 text-slate-600 dark:text-slate-300" />
              </div>
              <div>
                <p className="font-medium text-slate-900 dark:text-slate-100 text-sm">手动输入</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">手动输入Cookie</p>
              </div>
            </button>
          </div>
        </div>
      </div>

      {/* Accounts List */}
      <div className="vben-card flex flex-col" style={{ height: 'calc(100vh - 280px)', minHeight: '400px' }}>
        <div className="vben-card-header flex-shrink-0">
          <div className="flex items-center gap-2">
            <h2 className="vben-card-title">账号列表</h2>
            <span className="badge-primary">{pagination.total} 个账号</span>
          </div>
          <div className="flex items-center gap-2 flex-wrap justify-end">
            {selectedCount > 0 && (
              <span className="text-sm text-slate-500 dark:text-slate-400">已选择 {selectedCount} 个账号</span>
            )}
            <button
              onClick={() => handleBatchToggleEnabled(true)}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'enable' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Power className="w-4 h-4" />}
              批量启动
            </button>
            <button
              onClick={() => handleBatchToggleEnabled(false)}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm text-amber-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'disable' ? <Loader2 className="w-4 h-4 animate-spin" /> : <PowerOff className="w-4 h-4" />}
              批量禁用
            </button>
            <button
              onClick={handleBatchCloseNotice}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm text-sky-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'close-notice' ? <Loader2 className="w-4 h-4 animate-spin" /> : <MessageSquare className="w-4 h-4" />}
              关闭通知
            </button>
            <button
              onClick={handleBatchClearTokenCache}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm text-orange-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'clear-token' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Key className="w-4 h-4" />}
              清除Token缓存
            </button>
            <button
              onClick={handleBatchRenewLogin}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm text-green-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'renew-login' ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
              账号续期
            </button>
            <button
              onClick={handleBatchRate}
              disabled={selectedCount === 0 || batchOperating}
              className="btn-ios-secondary btn-sm text-rose-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {batchAction === 'batch-rate' ? <Loader2 className="w-4 h-4 animate-spin" /> : <Star className="w-4 h-4" />}
              订单补评价
            </button>
            <button
              onClick={handleExport}
              disabled={exporting}
              className="btn-ios-secondary btn-sm text-purple-600 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {exporting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
              导出
            </button>
            <button
              onClick={() => setShowImportModal(true)}
              className="btn-ios-secondary btn-sm text-teal-600"
            >
              <Upload className="w-4 h-4" />
              导入
            </button>
            <button
              onClick={() => setShowFilters(!showFilters)}
              className={`btn-ios-secondary btn-sm flex items-center gap-1 ${hasActiveFilters ? 'text-blue-600 border-blue-300' : ''}`}
            >
              <Filter className="w-4 h-4" />
              筛选
              {hasActiveFilters && <span className="ml-1 px-1.5 py-0.5 text-xs bg-blue-100 text-blue-600 rounded-full">已启用</span>}
            </button>
            {hasActiveFilters && (
              <button onClick={handleResetFilters} className="btn-ios-secondary btn-sm text-red-500">
                重置
              </button>
            )}
          </div>
        </div>
        
        {/* 筛选区域 */}
        {showFilters && (
          <div className="px-4 py-3 border-b border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/50">
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3">
              {/* 状态筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">状态</label>
                <select
                  value={filters.status || ''}
                  onChange={(e) => handleFilterChange('status', e.target.value || null)}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="active">启用</option>
                  <option value="inactive">禁用</option>
                </select>
              </div>
              
              {/* AI回复筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">AI回复</label>
                <select
                  value={filters.ai_reply === null ? '' : String(filters.ai_reply)}
                  onChange={(e) => handleFilterChange('ai_reply', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">开启</option>
                  <option value="false">关闭</option>
                </select>
              </div>
              
              {/* 定时补发货筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">定时补发货</label>
                <select
                  value={filters.scheduled_redelivery === null ? '' : String(filters.scheduled_redelivery)}
                  onChange={(e) => handleFilterChange('scheduled_redelivery', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">开启</option>
                  <option value="false">关闭</option>
                </select>
              </div>
              
              {/* 定时补评价筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">定时补评价</label>
                <select
                  value={filters.scheduled_rate === null ? '' : String(filters.scheduled_rate)}
                  onChange={(e) => handleFilterChange('scheduled_rate', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">开启</option>
                  <option value="false">关闭</option>
                </select>
              </div>
              
              {/* 商品擦亮筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">商品擦亮</label>
                <select
                  value={filters.auto_polish === null ? '' : String(filters.auto_polish)}
                  onChange={(e) => handleFilterChange('auto_polish', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">开启</option>
                  <option value="false">关闭</option>
                </select>
              </div>
              
              {/* 自动确认收货筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">自动确认收货</label>
                <select
                  value={filters.auto_confirm === null ? '' : String(filters.auto_confirm)}
                  onChange={(e) => handleFilterChange('auto_confirm', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">开启</option>
                  <option value="false">关闭</option>
                </select>
              </div>
              
              {/* 配置密码筛选 */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">配置密码</label>
                <select
                  value={filters.has_password === null ? '' : String(filters.has_password)}
                  onChange={(e) => handleFilterChange('has_password', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">已配置</option>
                  <option value="false">未配置</option>
                </select>
              </div>

              {/* 在线状态筛选（口径同仪表盘“在线账号”） */}
              <div className="flex flex-col gap-1">
                <label className="text-xs text-gray-500 dark:text-gray-400">在线状态</label>
                <select
                  value={filters.online === null ? '' : String(filters.online)}
                  onChange={(e) => handleFilterChange('online', e.target.value === '' ? null : e.target.value === 'true')}
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="">全部</option>
                  <option value="true">在线</option>
                  <option value="false">离线</option>
                </select>
              </div>

              {/* 账号ID筛选（模糊搜索，回车/失焦/查询按钮均会提交） */}
              <div className="flex flex-col gap-1 col-span-2">
                <label className="text-xs text-gray-500 dark:text-gray-400">账号ID</label>
                <input
                  type="text"
                  value={accountIdInput}
                  maxLength={255}
                  onChange={(e) => setAccountIdInput(e.target.value)}
                  onBlur={handleAccountIdSubmit}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleAccountIdSubmit()
                    }
                  }}
                  placeholder="输入账号ID关键字模糊搜索"
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              {/* 所属用户筛选（模糊搜索，仅管理员可见；回车/失焦/查询按钮均会提交） */}
              {isAdmin && (
              <div className="flex flex-col gap-1 col-span-2">
                <label className="text-xs text-gray-500 dark:text-gray-400">所属用户</label>
                <input
                  type="text"
                  value={ownerUsernameInput}
                  maxLength={255}
                  onChange={(e) => setOwnerUsernameInput(e.target.value)}
                  onBlur={handleOwnerUsernameSubmit}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleOwnerUsernameSubmit()
                    }
                  }}
                  placeholder="输入用户名关键字模糊搜索"
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
              )}

              {/* 禁用原因筛选（模糊搜索，回车/失焦/查询按钮均会提交） */}
              <div className="flex flex-col gap-1 col-span-2">
                <label className="text-xs text-gray-500 dark:text-gray-400">禁用原因</label>
                <input
                  type="text"
                  value={disableReasonInput}
                  maxLength={255}
                  onChange={(e) => setDisableReasonInput(e.target.value)}
                  onBlur={handleDisableReasonSubmit}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleDisableReasonSubmit()
                    }
                  }}
                  placeholder="输入关键字模糊搜索"
                  className="px-2 py-1.5 text-sm border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
            </div>

            {/* 筛选操作按钮：统一查询 / 重置 */}
            <div className="mt-3 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={handleResetFilters}
                disabled={!hasActiveFilters && !accountIdInput && !disableReasonInput && !ownerUsernameInput}
                className="btn-ios-secondary btn-sm disabled:opacity-50 disabled:cursor-not-allowed"
              >
                重置
              </button>
              <button
                type="button"
                onClick={handleSearch}
                className="btn-ios-primary btn-sm flex items-center gap-1"
              >
                <Filter className="w-4 h-4" />
                查询
              </button>
            </div>
          </div>
        )}
        <div className="flex-1 overflow-x-auto overflow-y-auto scrollbar-visible">
          {accountsLoading ? (
            <div className="flex justify-center py-8">
              <RefreshCw className="w-6 h-6 animate-spin text-blue-500" />
            </div>
          ) : (
            <table className="table-ios" style={{ minWidth: 'max-content' }}>
              <thead className="sticky top-0 bg-white dark:bg-slate-800 z-10">
                <tr>
                  <th className="w-10">
                    <input
                      type="checkbox"
                      checked={allVisibleSelected}
                      onChange={handleToggleSelectAllAccounts}
                      disabled={accounts.length === 0}
                      className="h-4 w-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500 disabled:cursor-not-allowed"
                    />
                  </th>
                  <th className="whitespace-nowrap min-w-[180px]">账号ID</th>
                  {isAdmin && <th className="whitespace-nowrap min-w-[120px]">所属用户</th>}
                  <th className="whitespace-nowrap min-w-[80px]">关键词</th>
                  <th className="whitespace-nowrap min-w-[80px]">过滤词</th>
                  <th className="whitespace-nowrap min-w-[80px]">今日回复</th>
                  <th className="whitespace-nowrap min-w-[96px]">托管</th>
                  <th className="whitespace-nowrap min-w-[120px]">状态</th>
                  <th className="whitespace-nowrap min-w-[140px]">Cookie状态</th>
                  <th className="whitespace-nowrap min-w-[90px]">在线状态</th>
                  <th className="whitespace-nowrap min-w-[90px]">配置密码</th>
                  <th className="whitespace-nowrap min-w-[620px]">功能开关</th>
                  <th className="whitespace-nowrap min-w-[90px]">暂停时间</th>
                  <th className="whitespace-nowrap min-w-[160px] sticky right-0 bg-slate-50 dark:bg-slate-800 z-20">操作</th>
                </tr>
              </thead>
              <tbody>
                {accounts.length === 0 ? (
                  <tr>
                    <td colSpan={isAdmin ? 13 : 12}>
                      <div className="empty-state py-8">
                        <p className="text-slate-500 dark:text-slate-400">暂无账号，请添加新账号</p>
                      </div>
                    </td>
                  </tr>
                ) : (
                  accounts.map((account) => (
                  <tr key={account.id}>
                    <td className="w-12">
                      <input
                        type="checkbox"
                        checked={selectedAccountIds.includes(account.id)}
                        onChange={() => handleToggleSelectAccount(account.id)}
                        className="h-4 w-4 rounded border-gray-300 text-blue-600 focus:ring-blue-500"
                      />
                    </td>
                    <td className="font-medium text-blue-600 dark:text-blue-400">
                      {account.note ? `${account.id} (${account.note})` : account.id}
                    </td>
                    {isAdmin && (
                      <td className="text-sm text-slate-600 dark:text-slate-400 whitespace-nowrap">
                        {account.owner_username || '-'}
                      </td>
                    )}
                    <td>
                      <span className="inline-flex items-center gap-1.5 text-sm">
                        <MessageSquare className="w-3.5 h-3.5 text-blue-500" />
                        <span className="font-medium">{account.keywordCount || 0}</span>
                        <span className="text-slate-400">个</span>
                      </span>
                    </td>
                    <td>
                      <span className="inline-flex items-center gap-1.5 text-sm">
                        <Filter className="w-3.5 h-3.5 text-orange-500" />
                        <span className="font-medium">{account.filter_count || 0}</span>
                        <span className="text-slate-400">个</span>
                      </span>
                    </td>
                    <td>
                      <span className="inline-flex items-center gap-1.5 text-sm">
                        <MessageSquare className="w-3.5 h-3.5 text-emerald-500" />
                        <span className="font-medium">{account.today_reply_count || 0}</span>
                        <span className="text-slate-400">条</span>
                      </span>
                    </td>
                    <td>
                      {(() => {
                        const m = String((account as any).reply_mode || 'auto')
                        const isOff = m === 'off'
                        const label = isOff
                          ? '人工'
                          : m === 'ticket_only'
                            ? '只报价'
                            : m === 'quote_only'
                              ? '只查价'
                              : '托管中'
                        const cls = isOff
                          ? 'bg-slate-100 text-slate-500 dark:bg-slate-700 dark:text-slate-300'
                          : m === 'quote_only'
                            ? 'bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300'
                            : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300'
                        return (
                          <button
                            type="button"
                            onClick={() => handleQuickToggleReplyMode(account)}
                            disabled={replyModeTogglingId === account.id}
                            className={`inline-flex items-center gap-1.5 text-xs font-medium px-2 py-1 rounded transition-opacity hover:opacity-80 disabled:opacity-50 ${cls}`}
                            title={
                              isOff
                                ? '点击开启自动托管：客户问价由票务报价自动回复'
                                : '点击切到人工接管：停止一切自动回复，自己聊'
                            }
                          >
                            <span className={`status-dot ${isOff ? 'status-dot-danger' : 'status-dot-success'}`} />
                            {replyModeTogglingId === account.id ? '切换中…' : label}
                          </button>
                        )
                      })()}
                    </td>
                    <td>
                      <div className="flex flex-col gap-0.5">
                        <span className={`inline-flex items-center gap-1.5 ${account.enabled !== false ? 'text-green-600' : 'text-gray-400'}`}>
                          <span className={`status-dot ${account.enabled !== false ? 'status-dot-success' : 'status-dot-danger'}`} />
                          {account.enabled !== false ? '启用' : '禁用'}
                        </span>
                        {account.disable_reason && (
                          <span
                            className="text-[11px] text-red-500 dark:text-red-400 max-w-[140px] truncate"
                            title={account.disable_reason}
                          >
                            {account.disable_reason}
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      <div className="flex flex-col gap-0.5">
                        {(() => {
                          const meta = getCookieStatusMeta(account.cookie_status)
                          return (
                            <span
                              className={`inline-flex items-center gap-1.5 text-xs font-medium px-2 py-1 rounded ${meta.badgeClass}`}
                              title={`${meta.desc}（最后登录：${formatRelativeTime(account.last_login_at)}，最后刷新：${formatRelativeTime(account.last_refresh_at)}）`}
                            >
                              <span className={`status-dot ${account.cookie_status === 'normal' ? 'status-dot-success' : account.cookie_status === 'disabled' ? 'status-dot-danger' : 'status-dot-warning'}`} />
                              {meta.label}
                            </span>
                          )
                        })()}
                        {(account.cookie_status === 'risk_control' || account.cookie_status === 'expired') && (
                          <span className="text-[11px] text-slate-400 dark:text-slate-500 whitespace-nowrap">
                            刷新于 {formatRelativeTime(account.last_refresh_at)}
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      <span className={`inline-flex items-center gap-1.5 text-xs font-medium px-2 py-1 rounded ${
                        account.online
                          ? 'bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-300'
                          : 'bg-slate-100 text-slate-500 dark:bg-slate-700 dark:text-slate-400'
                      }`}>
                        <span className={`status-dot ${account.online ? 'status-dot-success' : 'status-dot-danger'}`} />
                        {account.online ? '在线' : '离线'}
                      </span>
                    </td>
                    <td>
                      <span className={`inline-flex items-center gap-1.5 text-xs font-medium px-2 py-1 rounded ${
                        (account.username && account.login_password)
                          ? 'bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-300' 
                          : 'bg-slate-100 text-slate-500 dark:bg-slate-700 dark:text-slate-400'
                      }`}>
                        <Key className="w-3.5 h-3.5" />
                        {(account.username && account.login_password) ? '已配置' : '未配置'}
                      </span>
                    </td>
                    {/* 功能开关组：图标按钮点击切换，hover 查看说明 */}
                    <td>
                      <div className="flex items-center gap-1 [&>button]:shrink-0">
                        {/* AI回复 */}
                        <button
                          onClick={() => handleToggleAI(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.aiEnabled
                              ? 'bg-purple-100 text-purple-700 hover:bg-purple-200 dark:bg-purple-900/30 dark:text-purple-300 dark:hover:bg-purple-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`AI回复：${account.aiEnabled ? '已开启（点击关闭）' : '已关闭（点击开启）'}`}
                        >
                          <Bot className="w-3.5 h-3.5" />
                          <span>AI回复</span>
                        </button>
                        {/* 定时补发货 */}
                        <button
                          onClick={() => handleToggleScheduledRedelivery(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.scheduled_redelivery
                              ? 'bg-teal-100 text-teal-700 hover:bg-teal-200 dark:bg-teal-900/30 dark:text-teal-300 dark:hover:bg-teal-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`定时补发货：${account.scheduled_redelivery ? '已开启（点击关闭）' : '已关闭（点击开启）'}`}
                        >
                          <Repeat className="w-3.5 h-3.5" />
                          <span>补发货</span>
                        </button>
                        {/* 定时补评价 */}
                        <button
                          onClick={() => handleToggleScheduledRate(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.scheduled_rate
                              ? 'bg-amber-100 text-amber-700 hover:bg-amber-200 dark:bg-amber-900/30 dark:text-amber-300 dark:hover:bg-amber-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`定时补评价：${account.scheduled_rate ? '已开启（点击关闭）' : '已关闭（点击开启）'}`}
                        >
                          <Star className="w-3.5 h-3.5" />
                          <span>补评价</span>
                        </button>
                        {/* 商品擦亮 */}
                        <button
                          onClick={() => handleToggleAutoPolish(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.auto_polish
                              ? 'bg-fuchsia-100 text-fuchsia-700 hover:bg-fuchsia-200 dark:bg-fuchsia-900/30 dark:text-fuchsia-300 dark:hover:bg-fuchsia-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`商品自动擦亮：${account.auto_polish ? '已开启（点击关闭）' : '已关闭（点击开启）'}`}
                        >
                          <RefreshCw className="w-3.5 h-3.5" />
                          <span>擦亮</span>
                        </button>
                        {/* 自动确认发货 */}
                        <button
                          onClick={() => handleToggleAutoConfirm(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.auto_confirm
                              ? 'bg-green-100 text-green-700 hover:bg-green-200 dark:bg-green-900/30 dark:text-green-300 dark:hover:bg-green-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`自动确认发货：${account.auto_confirm ? '已开启（点击关闭）' : '已关闭（点击开启，开启后会关闭“只发卡券不确认发货”）'}`}
                        >
                          <PackageCheck className="w-3.5 h-3.5" />
                          <span>确认发货</span>
                        </button>
                        {/* 发货成功再发卡券 */}
                        <button
                          onClick={() => handleToggleConfirmBeforeSend(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.confirm_before_send
                              ? 'bg-cyan-100 text-cyan-700 hover:bg-cyan-200 dark:bg-cyan-900/30 dark:text-cyan-300 dark:hover:bg-cyan-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`发货成功再发卡券：${account.confirm_before_send ? '已开启（点击关闭）' : '已关闭（点击开启，开启后确认发货失败将不发送卡券）'}`}
                        >
                          <ShieldCheck className="w-3.5 h-3.5" />
                          <span>先发货后发卡</span>
                        </button>
                        {/* 卡券发送成功再确认发货 */}
                        <button
                          onClick={() => handleToggleSendBeforeConfirm(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.send_before_confirm
                              ? 'bg-amber-100 text-amber-700 hover:bg-amber-200 dark:bg-amber-900/30 dark:text-amber-300 dark:hover:bg-amber-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`卡券发送成功再确认发货：${account.send_before_confirm ? '已开启（点击关闭）' : '已关闭（点击开启，开启后先发卡券，发送成功后再确认发货）'}`}
                        >
                          <Send className="w-3.5 h-3.5" />
                          <span>先发卡后发货</span>
                        </button>
                        {/* 只发卡券不确认发货 */}
                        <button
                          onClick={() => handleToggleOnlySendCard(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.only_send_card
                              ? 'bg-orange-100 text-orange-700 hover:bg-orange-200 dark:bg-orange-900/30 dark:text-orange-300 dark:hover:bg-orange-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`只发卡券不确认发货：${account.only_send_card ? '已开启（点击关闭，当前所有发货仅发送卡券）' : '已关闭（点击开启，开启后会关闭自动确认发货，并跳过确认发货和免拼接口）'}`}
                        >
                          <Ticket className="w-3.5 h-3.5" />
                          <span>只发卡券</span>
                        </button>
                        {/* 自动求小红花 */}
                        <button
                          onClick={() => handleToggleAutoRedFlower(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.auto_red_flower
                              ? 'bg-pink-100 text-pink-700 hover:bg-pink-200 dark:bg-pink-900/30 dark:text-pink-300 dark:hover:bg-pink-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`自动求小红花：${account.auto_red_flower ? '已开启（点击关闭）' : '已关闭（点击开启）'}`}
                        >
                          <Flower2 className="w-3.5 h-3.5" />
                          <span>求小红花</span>
                        </button>
                        {/* 已下单用户禁止AI回复 */}
                        <button
                          onClick={() => handleToggleAiReplyBlockOrderedUsers(account)}
                          className={`inline-flex items-center gap-1 px-2 h-7 rounded text-xs whitespace-nowrap transition-colors ${
                            account.ai_reply_block_ordered_users
                              ? 'bg-red-100 text-red-700 hover:bg-red-200 dark:bg-red-900/30 dark:text-red-300 dark:hover:bg-red-900/50'
                              : 'bg-slate-100 text-slate-400 hover:bg-slate-200 dark:bg-slate-700 dark:text-slate-500 dark:hover:bg-slate-600'
                          }`}
                          title={`已下单用户禁止AI回复：${account.ai_reply_block_ordered_users ? '已开启（点击关闭）对已下单用户不使用AI回复' : '已关闭（点击开启）'}`}
                        >
                          <Ban className="w-3.5 h-3.5" />
                          <span>已购禁AI</span>
                        </button>
                      </div>
                    </td>
                    <td>
                      <span className="text-slate-600 dark:text-slate-300 text-sm">
                        <Clock className="w-3.5 h-3.5 inline mr-1" />
                        {account.pause_duration || 0} 分钟
                      </span>
                    </td>
                    <td className="sticky right-0 bg-white dark:bg-slate-800 z-[5] shadow-[-4px_0_8px_-4px_rgba(0,0,0,0.1)]">
                      <div className="flex items-center gap-1">
                        {/* 常用操作按钮 */}
                        <button
                          onClick={() => handleToggleEnabled(account)}
                          className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-slate-100 dark:hover:bg-slate-700 transition-colors"
                          title={account.enabled !== false ? '禁用' : '启用'}
                        >
                          {account.enabled !== false ? (
                            <><PowerOff className="w-3.5 h-3.5 text-amber-500" /><span className="text-amber-600 dark:text-amber-400">禁用</span></>
                          ) : (
                            <><Power className="w-3.5 h-3.5 text-green-500" /><span className="text-green-600 dark:text-green-400">启用</span></>
                          )}
                        </button>
                        <button
                          onClick={() => openEditModal(account)}
                          className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-slate-100 dark:hover:bg-slate-700 transition-colors"
                          title="编辑"
                        >
                          <Edit2 className="w-3.5 h-3.5 text-blue-500" />
                          <span className="text-blue-600 dark:text-blue-400">编辑</span>
                        </button>
                        <button
                          onClick={() => setDeleteAccountConfirm({ open: true, id: account.id })}
                          className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
                          title="删除"
                        >
                          <Trash2 className="w-3.5 h-3.5 text-red-500" />
                          <span className="text-red-600 dark:text-red-400">删除</span>
                        </button>
                        {/* 更多操作下拉菜单 */}
                        <div className="relative group">
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              if (moreMenuAccountId === account.id) {
                                setMoreMenuAccountId(null)
                              } else {
                                const rect = e.currentTarget.getBoundingClientRect()
                                setMoreMenuPosition({ top: rect.bottom + 4, right: window.innerWidth - rect.right })
                                setMoreMenuAccountId(account.id)
                              }
                            }}
                            className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-slate-100 dark:hover:bg-slate-700 transition-colors"
                            title="更多操作"
                          >
                            <MoreHorizontal className="w-4 h-4 text-slate-500" />
                            <span className="text-slate-600 dark:text-slate-400">更多</span>
                          </button>
                        </div>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
          )}

        {/* 更多操作下拉菜单 - 移到表格外部避免overflow裁剪 */}
        {moreMenuAccountId && (
          <>
            <div 
              className="fixed inset-0 z-40" 
              onClick={() => setMoreMenuAccountId(null)}
            />
            <div 
              className="fixed z-50 w-40 bg-white dark:bg-slate-800 rounded-lg shadow-lg ring-1 ring-black/5 dark:ring-white/10 py-1"
              style={{ top: moreMenuPosition.top, right: moreMenuPosition.right }}
            >
              {(() => {
                const account = accounts.find(a => a.id === moreMenuAccountId)
                if (!account) return null
                return (
                  <>
                    <button
                      onClick={() => { openAISettings(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Bot className="w-3.5 h-3.5 text-purple-500" />
                      <span className="text-slate-700 dark:text-slate-300">AI设置</span>
                    </button>
                    <button
                      onClick={() => { openDefaultReplyModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <MessageSquare className="w-3.5 h-3.5 text-green-500" />
                      <span className="text-slate-700 dark:text-slate-300">默认回复</span>
                    </button>
                    <button
                      onClick={() => { openProxySettings(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Globe className="w-3.5 h-3.5 text-cyan-500" />
                      <span className="text-slate-700 dark:text-slate-300">代理设置</span>
                    </button>
                    <button
                      onClick={() => { openMessageExpireTimeModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Timer className="w-3.5 h-3.5 text-orange-500" />
                      <span className="text-slate-700 dark:text-slate-300">消息等待</span>
                    </button>
                    <button
                      onClick={() => { openReplyPolicyModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <ShieldCheck className="w-3.5 h-3.5 text-emerald-500" />
                      <span className="text-slate-700 dark:text-slate-300">客服工作方式·防风控</span>
                    </button>
                    <button
                      onClick={() => { openReplyDelayModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Clock className="w-3.5 h-3.5 text-amber-500" />
                      <span className="text-slate-700 dark:text-slate-300">延迟回复</span>
                    </button>
                    <button
                      onClick={() => { openFaceVerificationModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <ScanFace className="w-3.5 h-3.5 text-pink-500" />
                      <span className="text-slate-700 dark:text-slate-300">人脸验证</span>
                    </button>
                    <button
                      onClick={() => { openConfirmReceiptModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <PackageCheck className="w-3.5 h-3.5 text-emerald-500" />
                      <span className="text-slate-700 dark:text-slate-300">确认收货消息</span>
                    </button>
                    <button
                      onClick={() => { openAutoRateModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Star className="w-3.5 h-3.5 text-yellow-500" />
                      <span className="text-slate-700 dark:text-slate-300">自动评价</span>
                    </button>
                    <button
                      onClick={() => { openDeliveryDisabledModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Ban className={`w-3.5 h-3.5 ${account.delivery_disabled ? 'text-red-500' : 'text-slate-400'}`} />
                      <span className="text-slate-700 dark:text-slate-300">禁止发货设置</span>
                    </button>
                    <button
                      onClick={() => { openRefundCancelModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Repeat className="w-3.5 h-3.5 text-orange-500" />
                      <span className="text-slate-700 dark:text-slate-300">退款订单注销</span>
                    </button>
                    <button
                      onClick={() => { openAgreeDeliverModal(account); setMoreMenuAccountId(null) }}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors"
                    >
                      <Truck className={`w-3.5 h-3.5 ${account.agree_deliver_enabled ? 'text-blue-500' : 'text-slate-400'}`} />
                      <span className="text-slate-700 dark:text-slate-300">同意后发货</span>
                    </button>
                  </>
                )
              })()}
            </div>
          </>
        )}
        </div>
        
        {/* 分页控件 */}
        {pagination.total > 0 && (
          <div className="flex-shrink-0 flex flex-col sm:flex-row items-center justify-between px-4 py-3 border-t border-gray-200 dark:border-gray-700 gap-3">
            <div className="flex items-center gap-2 text-sm text-gray-500">
              <span>每页</span>
              <select
                value={pagination.pageSize}
                onChange={(e) => handlePageSizeChange(Number(e.target.value))}
                disabled={accountsLoading}
                className="px-2 py-1 border border-gray-300 dark:border-gray-600 rounded-md bg-white dark:bg-gray-800 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <option value={10}>10</option>
                <option value={20}>20</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
              </select>
              <span>条，共 {pagination.total} 条</span>
            </div>
            <div className="flex items-center gap-2">
              <span className="text-sm text-gray-500">
                第 {pagination.page} / {pagination.totalPages} 页
              </span>
              <button
                onClick={() => handlePageChange(pagination.page - 1)}
                disabled={pagination.page <= 1 || accountsLoading}
                className="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <ChevronLeft className="w-5 h-5" />
              </button>
              <button
                onClick={() => handlePageChange(pagination.page + 1)}
                disabled={pagination.page >= pagination.totalPages || accountsLoading}
                className="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <ChevronRight className="w-5 h-5" />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* 扫码登录弹窗 */}
      {activeModal === 'qrcode' && (
        <div className="modal-overlay">
          <div className="modal-content max-w-sm">
            <div className="modal-header">
              <h2 className="modal-title">扫码登录</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body flex flex-col items-center py-6">
              {qrStatus === 'loading' && (
                <div className="flex flex-col items-center gap-3">
                  <Loader2 className="w-10 h-10 text-blue-600 dark:text-blue-400 animate-spin" />
                  <p className="text-sm text-slate-500 dark:text-slate-400">正在生成二维码...</p>
                </div>
              )}
              {qrStatus === 'ready' && (
                <div className="flex flex-col items-center gap-3">
                  <img src={qrCodeUrl} alt="登录二维码" className="w-44 h-44 rounded-lg border" />
                  <p className="text-sm text-slate-600 dark:text-slate-300">请使用闲鱼APP扫描二维码</p>
                  <p className="text-xs text-slate-400 dark:text-slate-500">二维码有效期约5分钟</p>
                </div>
              )}
              {qrStatus === 'scanned' && (
                <div className="flex flex-col items-center gap-3">
                  <img src={qrCodeUrl} alt="登录二维码" className="w-44 h-44 rounded-lg border opacity-50" />
                  <div className=" text-blue-600 dark:text-blue-400 text-sm">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>已扫描，等待确认...</span>
                  </div>
                </div>
              )}
              {qrStatus === 'verification_required' && (
                <div className="flex flex-col items-center gap-3">
                  <p className="text-sm font-medium text-amber-600 dark:text-amber-400">需要人脸验证</p>
                  {qrFaceQrUrl ? (
                    <img src={qrFaceQrUrl} alt="人脸验证二维码" className="w-44 h-44 rounded-lg border" />
                  ) : (
                    <div className="flex flex-col items-center gap-2 py-6">
                      <Loader2 className="w-8 h-8 text-amber-500 animate-spin" />
                      <p className="text-xs text-slate-400 dark:text-slate-500">正在获取人脸验证二维码…</p>
                    </div>
                  )}
                  <p className="text-sm text-slate-600 dark:text-slate-300 text-center">请使用手机闲鱼APP扫描二维码完成人脸验证</p>
                  <div className="flex items-center gap-1.5 text-blue-600 dark:text-blue-400 text-xs">
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>验证完成后将自动登录，请勿关闭窗口</span>
                  </div>
                </div>
              )}
              {qrStatus === 'success' && (
                <div className="flex flex-col items-center gap-3 text-green-600">
                  <div className="w-14 h-14 rounded-full bg-green-100 flex items-center justify-center">
                    <Power className="w-7 h-7" />
                  </div>
                  <p className="font-medium">登录成功！</p>
                </div>
              )}
              {qrStatus === 'expired' && (
                <div className="flex flex-col items-center gap-3">
                  <p className="text-sm text-slate-500 dark:text-slate-400">二维码已过期</p>
                  <button onClick={refreshQRCode} className="btn-ios-primary btn-sm">
                    刷新二维码
                  </button>
                </div>
              )}
              {qrStatus === 'error' && (
                <div className="flex flex-col items-center gap-3">
                  <p className="text-sm text-red-500">{qrErrorMessage || '生成二维码失败'}</p>
                  <button onClick={refreshQRCode} className="btn-ios-primary btn-sm">
                    重新生成
                  </button>
                </div>
              )}
              {qrStatus === 'failed' && (
                <div className="flex flex-col items-center gap-3">
                  <p className="text-sm text-red-500">{qrErrorMessage || '登录失败'}</p>
                  <button onClick={refreshQRCode} className="btn-ios-primary btn-sm">
                    重新登录
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 密码登录弹窗 */}
      {activeModal === 'password' && (
        <div className="modal-overlay">
          <div className="modal-content max-w-sm">
            <div className="modal-header">
              <h2 className="modal-title">账号密码登录</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            {/* 登录状态显示 */}
            {pwdStatus === 'processing' && (
              <div className="modal-body flex flex-col items-center py-6">
                <Loader2 className="w-10 h-10 text-blue-600 dark:text-blue-400 animate-spin" />
                <p className="mt-3 text-sm text-slate-600 dark:text-slate-300">正在登录，请稍候...</p>
                <p className="mt-1 text-xs text-slate-400">可能需要进行滑块验证</p>
              </div>
            )}
            {pwdStatus === 'verification_required' && (
              <div className="modal-body flex flex-col items-center py-6">
                <div className="w-14 h-14 rounded-full bg-amber-100 dark:bg-amber-900/30 flex items-center justify-center mb-3">
                  <Key className="w-7 h-7 text-amber-600 dark:text-amber-400" />
                </div>
                <p className="text-sm font-medium text-slate-700 dark:text-slate-200">需要人脸验证</p>
                {/* 协议登录：展示人脸二维码，扫码认证后自动登录 */}
                {pwdFaceQrUrl ? (
                  <>
                    <img src={pwdFaceQrUrl} alt="人脸验证二维码" className="mt-3 w-44 h-44 rounded-lg border" />
                    <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">请使用闲鱼App扫一扫完成人脸认证，认证后将自动登录</p>
                  </>
                ) : (
                  <>
                    {pwdScreenshotPath && (
                      <img src={pwdScreenshotPath} alt="验证截图" className="mt-3 max-w-full rounded-lg border" />
                    )}
                    {pwdVerificationUrl && (
                      <a href={pwdVerificationUrl} target="_blank" rel="noopener noreferrer" className="mt-3 text-blue-600 hover:underline text-sm">
                        点击打开验证链接
                      </a>
                    )}
                    <p className="mt-2 text-xs text-slate-400">请在手机上完成验证后等待</p>
                  </>
                )}
              </div>
            )}
            {pwdStatus === 'success' && (
              <div className="modal-body flex flex-col items-center py-6">
                <div className="w-14 h-14 rounded-full bg-green-100 dark:bg-green-900/30 flex items-center justify-center">
                  <CheckCircle className="w-7 h-7 text-green-600 dark:text-green-400" />
                </div>
                <p className="mt-3 font-medium text-green-600 dark:text-green-400">登录成功！</p>
              </div>
            )}
            {pwdStatus === 'failed' && (
              <div className="modal-body flex flex-col items-center py-6">
                <div className="w-14 h-14 rounded-full bg-red-100 dark:bg-red-900/30 flex items-center justify-center">
                  <X className="w-7 h-7 text-red-600 dark:text-red-400" />
                </div>
                <p className="mt-3 font-medium text-red-600 dark:text-red-400">登录失败</p>
                <div className="mt-4 w-full rounded-lg border border-red-200 bg-red-50 px-3 py-3 text-left dark:border-red-800/70 dark:bg-red-900/20">
                  <div className="flex items-start gap-2">
                    <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0 text-red-600 dark:text-red-400" />
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-red-700 dark:text-red-300">失败原因</p>
                      <p className="mt-1 break-words text-sm leading-5 text-red-700 dark:text-red-200">
                        {pwdErrorMessage || '登录失败，请稍后重试'}
                      </p>
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    clearPwdCheck()
                    clearPwdSuccessCloseTimer()
                    if (pwdSessionId) {
                      void cancelPwdSession(pwdSessionId)
                    }
                    setPwdErrorMessage('')
                    setPwdVerificationUrl('')
                    setPwdScreenshotPath('')
                    setPwdFaceQrUrl('')
                    setPwdStatus('idle')
                  }}
                  className="mt-4 btn-ios-secondary btn-sm"
                >
                  重试
                </button>
              </div>
            )}
            {/* 登录表单 */}
            {pwdStatus === 'idle' && (
              <form onSubmit={handlePasswordLogin}>
                <div className="modal-body space-y-4">
                  <div className="input-group">
                    <label className="input-label">账号(一般是手机号)</label>
                    <input
                      type="text"
                      value={pwdAccount}
                      onChange={(e) => setPwdAccount(e.target.value)}
                      className="input-ios"
                      placeholder="请输入闲鱼账号/手机号"
                      autoFocus
                    />
                  </div>
                  <div className="input-group">
                    <label className="input-label">密码</label>
                    <div className="relative">
                      <input
                        type={pwdPasswordVisible ? 'text' : 'password'}
                        value={pwdPassword}
                        onChange={(e) => setPwdPassword(e.target.value)}
                        className="input-ios pr-10"
                        placeholder="请输入密码"
                      />
                      <button
                        type="button"
                        onClick={() => setPwdPasswordVisible((current) => !current)}
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300 transition-colors"
                        title={pwdPasswordVisible ? '隐藏密码' : '查看密码'}
                      >
                        {pwdPasswordVisible ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                      </button>
                    </div>
                  </div>
                  <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                    <input
                      type="checkbox"
                      checked={pwdShowBrowser}
                      onChange={(e) => setPwdShowBrowser(e.target.checked)}
                      className="h-4 w-4 rounded border-slate-300 dark:border-slate-600 text-blue-600"
                    />
                    显示浏览器(只有Windows源码部署用)
                  </label>
                  <p className="input-hint">
                    登录过程可能需要进行人脸验证，请确保手机畅通
                  </p>
                </div>
                <div className="modal-footer">
                  <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={pwdLoading}>
                    取消
                  </button>
                  <button type="submit" className="btn-ios-primary" disabled={pwdLoading}>
                    {pwdLoading ? (
                      <span className="">
                        <Loader2 className="w-4 h-4 animate-spin" />
                        登录中...
                      </span>
                    ) : (
                      '登录'
                    )}
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}

      {/* 手动输入弹窗 */}
      {activeModal === 'manual' && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">手动输入Cookie</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleManualAdd}>
              <div className="modal-body space-y-4">
                <div className="input-group">
                  <label className="input-label">账号ID(随便输入)</label>
                  <input
                    type="text"
                    value={manualAccountId}
                    onChange={(e) => setManualAccountId(e.target.value)}
                    className="input-ios"
                    placeholder="请输入账号ID（如手机号或用户名）"
                    autoFocus
                  />
                </div>
                <div className="input-group">
                  <label className="input-label">Cookie</label>
                  <textarea
                    value={manualCookie}
                    onChange={(e) => setManualCookie(e.target.value)}
                    className="input-ios h-28 resize-none font-mono text-xs"
                    placeholder="请粘贴完整的Cookie值"
                  />
                  <p className="input-hint">
                    可从浏览器开发者工具中获取Cookie
                  </p>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={manualLoading}>
                  取消
                </button>
                <button type="submit" className="btn-ios-primary" disabled={manualLoading}>
                  {manualLoading ? (
                    <span className="">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      添加中...
                    </span>
                  ) : (
                    '添加账号'
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 编辑账号弹窗 */}
      {activeModal === 'edit' && editingAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">编辑账号</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleEditSubmit}>
              <div className="modal-body space-y-4">
                <div className="input-group">
                  <label className="input-label">账号ID</label>
                  <input
                    type="text"
                    value={editingAccount.id}
                    disabled
                    className="input-ios bg-slate-100 dark:bg-slate-700"
                  />
                </div>
                <div className="input-group">
                  <label className="input-label">备注</label>
                  <input
                    type="text"
                    value={editNote}
                    onChange={(e) => setEditNote(e.target.value)}
                    className="input-ios"
                    placeholder="添加备注信息"
                  />
                </div>
                <div className="input-group">
                  <label className="input-label">Cookie</label>
                  <textarea
                    value={editCookie}
                    onChange={(e) => setEditCookie(e.target.value)}
                    className="input-ios h-20 resize-none font-mono text-xs"
                    placeholder="更新Cookie值"
                  />
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    当前Cookie长度: {editCookie.length} 字符
                  </p>
                </div>

                {/* 暂停时间 */}
                <div className="input-group">
                  <label className="input-label flex items-center gap-2">
                    <Clock className="w-4 h-4 text-amber-500" />
                    暂停时间（分钟）
                  </label>
                  <input
                    type="number"
                    min="0"
                    max="1440"
                    value={editPauseDuration}
                    onChange={(e) => setEditPauseDuration(parseInt(e.target.value) || 0)}
                    className="input-ios"
                    placeholder="0"
                  />
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                    检测到手动发出消息后，自动回复暂停的时间。设置为0表示不暂停。
                  </p>
                </div>

                {/* 登录信息设置 */}
                <div className="border-t border-slate-100 dark:border-slate-700 pt-4 mt-2">
                  <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300 mb-3 flex items-center gap-2">
                    <Key className="w-4 h-4 text-blue-500" />
                    自动登录设置
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
                    配置后，当Cookie失效时系统会自动尝试使用账号密码重新登录
                  </p>
                  
                  <div className="space-y-3">
                    <div className="input-group">
                      <label className="input-label">登录用户名(手机号)</label>
                      <input
                        type="text"
                        value={editUsername}
                        onChange={(e) => setEditUsername(e.target.value)}
                        className="input-ios"
                        placeholder="闲鱼账号/手机号"
                      />
                    </div>
                    <div className="input-group">
                      <label className="input-label">登录密码</label>
                      <div className="relative">
                        <input
                          type={editPasswordVisible ? 'text' : 'password'}
                          value={editPassword}
                          onChange={(e) => setEditPassword(e.target.value)}
                          className="input-ios pr-10"
                          placeholder="登录密码"
                        />
                        <button
                          type="button"
                          onClick={() => setEditPasswordVisible((current) => !current)}
                          className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-300 transition-colors"
                          title={editPasswordVisible ? '隐藏密码' : '查看密码'}
                        >
                          {editPasswordVisible ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                        </button>
                      </div>
                    </div>
                    <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                      <input
                        type="checkbox"
                        checked={editShowBrowser}
                        onChange={(e) => setEditShowBrowser(e.target.checked)}
                        className="h-4 w-4 rounded border-slate-300 dark:border-slate-600 text-blue-600"
                      />
                      显示浏览器(只有Windows源码部署用)
                    </label>
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={editSaving}>
                  取消
                </button>
                <button type="submit" className="btn-ios-primary" disabled={editSaving}>
                  {editSaving ? (
                    <span className="">
                      <Loader2 className="w-4 h-4 animate-spin" />
                      保存中...
                    </span>
                  ) : (
                    '保存'
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* 默认回复管理弹窗 */}
      {activeModal === 'default-reply' && defaultReplyAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg">
            <div className="modal-header">
              <h2 className="modal-title">默认回复管理</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="input-group">
                <label className="input-label">账号</label>
                <input
                  type="text"
                  value={defaultReplyAccount.id}
                  disabled
                  className="input-ios bg-slate-100 dark:bg-slate-700"
                />
              </div>

              {/* 启用开关 */}
              <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">启用默认回复</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">开启后，未匹配关键词时使用默认回复</p>
                </div>
                <button
                  type="button"
                  onClick={() => setDefaultReplyEnabled(!defaultReplyEnabled)}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                    defaultReplyEnabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                      defaultReplyEnabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>

              {/* 只回复一次 */}
              <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">只回复一次</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">开启后，每个用户只会收到一次默认回复</p>
                </div>
                <button
                  type="button"
                  onClick={() => setDefaultReplyOnce(!defaultReplyOnce)}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                    defaultReplyOnce ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                      defaultReplyOnce ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>

              {/* 回复类型选择 */}
              <div className="input-group">
                <label className="input-label">回复类型</label>
                <div className="flex gap-2">
                  {([
                    { value: 'text', label: '默认回复' },
                    { value: 'api', label: 'API接口' },
                    { value: 'external_contact', label: '站外联系方式' },
                  ] as const).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setDefaultReplyType(opt.value)}
                      className={`flex-1 px-3 py-2 rounded-lg text-sm font-medium transition-colors border ${
                        defaultReplyType === opt.value
                          ? 'bg-blue-600 text-white border-blue-600'
                          : 'bg-white dark:bg-slate-700 text-slate-600 dark:text-slate-300 border-slate-300 dark:border-slate-600 hover:border-blue-400'
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* API 接口配置（仅 API 类型显示） */}
              {defaultReplyType === 'api' && (
                <>
                  <div className="input-group">
                    <label className="input-label">API 地址</label>
                    <input
                      type="text"
                      value={defaultReplyApiUrl}
                      onChange={(e) => setDefaultReplyApiUrl(e.target.value)}
                      className="input-ios"
                      placeholder="https://example.com/api/reply"
                    />
                  </div>
                  <div className="input-group">
                    <label className="input-label">超时时间（秒）</label>
                    <input
                      type="number"
                      min={1}
                      max={120}
                      value={defaultReplyApiTimeout}
                      onChange={(e) => setDefaultReplyApiTimeout(Number(e.target.value) || 80)}
                      className="input-ios"
                      placeholder="80"
                    />
                  </div>
                  <div className="p-3 bg-blue-50 dark:bg-blue-900/20 rounded-lg space-y-2">
                    <p className="text-xs text-blue-600 dark:text-blue-400">
                      <strong>调用说明：</strong>触发默认回复时，系统会向上述地址发起 <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">POST</code> 请求，
                      请求体为 JSON：
                    </p>
                    <pre className="text-xs bg-blue-100 dark:bg-blue-800 p-2 rounded overflow-x-auto whitespace-pre-wrap break-all">{`{
  "account_id": "闲鱼账号标识",
  "message": "买家发来的消息内容"
}`}</pre>
                    <p className="text-xs text-blue-600 dark:text-blue-400">
                      <strong>返回格式：</strong>兼容以下两种，任选其一：
                    </p>
                    <pre className="text-xs bg-blue-100 dark:bg-blue-800 p-2 rounded overflow-x-auto whitespace-pre-wrap break-all">{`// 方式一：JSON
{ "success": true, "reply": "要发送给买家的内容" }

// 方式二：纯文本
要发送给买家的内容`}</pre>
                    <p className="text-xs text-amber-600 dark:text-amber-400">
                      返回内容支持用 <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">######</code> 分隔为多条消息依次发送。
                      接口调用失败、超时或返回空内容时，将不发送任何回复。
                    </p>
                  </div>
                </>
              )}

              {defaultReplyType === 'external_contact' && (
                <LocationContactReplyFields
                  value={defaultReplyLocation}
                  onChange={setDefaultReplyLocation}
                />
              )}

              {/* 文本回复内容（API 类型时隐藏） */}
              {defaultReplyType === 'text' && (
              <div className="input-group">
                <label className="input-label">默认回复内容</label>
                <textarea
                  value={defaultReplyContent}
                  onChange={(e) => setDefaultReplyContent(e.target.value)}
                  className="input-ios h-32 resize-none"
                  placeholder="输入默认回复内容"
                />
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  当没有匹配到任何关键词且AI回复未启用时，将使用此默认回复。
                </p>
              </div>
              )}

              {/* 图片上传（默认回复类型显示，与文本一起） */}
              {defaultReplyType === 'text' && (
              <div className="input-group">
                <label className="input-label">回复图片（可选）</label>
                <input
                  ref={defaultReplyImageInputRef}
                  type="file"
                  accept="image/*"
                  onChange={handleDefaultReplyImageUpload}
                  className="hidden"
                />
                {defaultReplyImage ? (
                  <div className="relative inline-block">
                    <img
                      src={defaultReplyImage}
                      alt="回复图片"
                      className="max-w-[200px] max-h-[150px] rounded-lg border border-slate-200 dark:border-slate-700"
                    />
                    <button
                      type="button"
                      onClick={() => setDefaultReplyImage('')}
                      className="absolute -top-2 -right-2 w-6 h-6 bg-red-500 text-white rounded-full flex items-center justify-center hover:bg-red-600"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => defaultReplyImageInputRef.current?.click()}
                    disabled={defaultReplyImageUploading}
                    className="flex items-center gap-2 px-4 py-2 border-2 border-dashed border-slate-300 dark:border-slate-600 rounded-lg hover:border-blue-500 dark:hover:border-blue-400 transition-colors"
                  >
                    {defaultReplyImageUploading ? (
                      <>
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span className="text-sm text-slate-500">上传中...</span>
                      </>
                    ) : (
                      <>
                        <ImagePlus className="w-4 h-4 text-slate-400" />
                        <span className="text-sm text-slate-500">点击上传图片</span>
                      </>
                    )}
                  </button>
                )}
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  支持 JPG、PNG、GIF 格式，最大 5MB
                </p>
                <p className="text-xs text-amber-600 dark:text-amber-400 mt-1">
                  发送顺序：如果同时配置了图片和文字，将先发送图片，再发送文字内容
                </p>
              </div>
              )}

              {/* 变量说明（API 类型时隐藏） */}
              {defaultReplyType === 'text' && (
              <div className="p-3 bg-blue-50 dark:bg-blue-900/20 rounded-lg">
                <p className="text-xs text-blue-600 dark:text-blue-400">
                  <strong>支持变量：</strong><br />
                  <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">{'{send_user_name}'}</code> - 用户昵称<br />
                  <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">{'{send_user_id}'}</code> - 用户ID<br />
                  <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">{'{send_message}'}</code> - 用户消息内容
                </p>
                <p className="text-xs text-blue-600 dark:text-blue-400 mt-2">
                  <strong>多条消息：</strong>使用 <code className="bg-blue-100 dark:bg-blue-800 px-1 rounded">######</code> 分隔，将拆分为多条消息依次发送<br />
                  例如：第一条消息######第二条消息
                </p>
              </div>
              )}
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={defaultReplySaving}>
                取消
              </button>
              <button onClick={handleSaveDefaultReply} className="btn-ios-primary" disabled={defaultReplySaving}>
                {defaultReplySaving ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    保存中...
                  </span>
                ) : (
                  '保存'
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* AI设置弹窗 */}
      {activeModal === 'ai-settings' && aiSettingsAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg">
            <div className="modal-header">
              <h2 className="modal-title">AI回复设置</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              {aiSettingsLoading ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="w-6 h-6 animate-spin text-blue-500" />
                </div>
              ) : (
                <>
                  <div className="input-group">
                    <label className="input-label">账号</label>
                    <input
                      type="text"
                      value={aiSettingsAccount.note
                        ? `${aiSettingsAccount.note}（${aiSettingsAccount.id}）`
                        : aiSettingsAccount.id}
                      disabled
                      className="input-ios bg-slate-100 dark:bg-slate-700"
                    />
                  </div>

                  <div className="rounded-lg border border-blue-200 dark:border-blue-900/50 bg-blue-50/70 dark:bg-blue-950/20 px-3 py-2.5">
                    <p className="text-xs text-blue-900 dark:text-blue-200 font-medium">Key、模型和总规则已统一到「AI 总控」</p>
                    <p className="text-[11px] text-blue-800/75 dark:text-blue-300/75 mt-1 leading-relaxed">
                      这里只需要管这个账号自己：开不开 AI、介入多深、什么时候开、有没有特殊交代。下面原来的 API 配置只有全局还没配时才用得上。
                    </p>
                  </div>

                  {/* AI开关 */}
                  <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                    <div>
                      <p className="font-medium text-slate-900 dark:text-slate-100">启用AI回复</p>
                      <p className="text-xs text-slate-500 dark:text-slate-400">开启后将使用AI自动回复消息</p>
                    </div>
                    <button
                      type="button"
                      onClick={handleToggleAIEnabledInModal}
                      className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                        aiEnabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                          aiEnabled ? 'translate-x-6' : 'translate-x-1'
                        }`}
                      />
                    </button>
                  </div>

                  {/* 启用时间段选择 */}
                  {aiEnabled && (
                    <div className="bg-slate-50 dark:bg-slate-800/40 rounded-xl p-3.5 border border-slate-100 dark:border-slate-800 space-y-3 transition-all duration-300">
                      <div className="flex items-center justify-between">
                        <label className="text-xs font-semibold text-slate-500 dark:text-slate-400 uppercase tracking-wider">启用时间范围</label>
                        {(aiTimeRangeStart || aiTimeRangeEnd) && (
                          <button
                            type="button"
                            onClick={() => {
                              setAiTimeRangeStart('')
                              setAiTimeRangeEnd('')
                            }}
                            className="text-xs text-rose-500 hover:text-rose-600 dark:text-rose-400 dark:hover:text-rose-300 font-medium transition-colors"
                          >
                            重置为全天
                          </button>
                        )}
                      </div>
                      <div className="flex items-center gap-3">
                        <div className="flex-1 relative">
                          <input
                            type="time"
                            value={aiTimeRangeStart}
                            onChange={(e) => setAiTimeRangeStart(e.target.value)}
                            className="input-ios w-full pl-3 pr-10 text-sm font-medium"
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[10px] font-bold text-slate-400 dark:text-slate-500 pointer-events-none uppercase">
                            开始
                          </span>
                        </div>
                        <span className="text-slate-400 dark:text-slate-600 text-xs font-medium">至</span>
                        <div className="flex-1 relative">
                          <input
                            type="time"
                            value={aiTimeRangeEnd}
                            onChange={(e) => setAiTimeRangeEnd(e.target.value)}
                            className="input-ios w-full pl-3 pr-10 text-sm font-medium"
                          />
                          <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[10px] font-bold text-slate-400 dark:text-slate-500 pointer-events-none uppercase">
                            结束
                          </span>
                        </div>
                      </div>
                      <p className="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
                        {aiTimeRangeStart && aiTimeRangeEnd ? (
                          <span>
                            当前配置：每天 <strong className="text-blue-600 dark:text-blue-400">{aiTimeRangeStart}</strong> 到 <strong className="text-blue-600 dark:text-blue-400">{aiTimeRangeEnd}</strong>
                            {aiTimeRangeStart > aiTimeRangeEnd ? <span className="text-amber-500 dark:text-amber-400 font-medium">（跨天至次日）</span> : ''} 启用AI自动回复。其余时间将使用普通规则回复。
                          </span>
                        ) : (
                          <span className="text-slate-400 dark:text-slate-500">
                            未设置时间范围，默认全天 24 小时启用AI自动回复。
                          </span>
                        )}
                      </p>
                    </div>
                  )}

                  {aiEnabled && (
                    <div className="bg-slate-50 dark:bg-slate-800/40 rounded-xl p-3.5 border border-slate-100 dark:border-slate-800 space-y-3">
                      <div className="flex items-center justify-between gap-4">
                        <div>
                          <p className="text-sm font-medium text-slate-900 dark:text-slate-100">人工回复后暂停 AI</p>
                          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">仅暂停相同商品 ID 和买家 ID 的 AI 回复，关键词和默认回复仍正常执行。</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => setAiManualReplyPauseEnabled(value => !value)}
                          className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                            aiManualReplyPauseEnabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                          }`}
                          aria-label="切换人工回复后暂停 AI"
                        >
                          <span
                            className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                              aiManualReplyPauseEnabled ? 'translate-x-6' : 'translate-x-1'
                            }`}
                          />
                        </button>
                      </div>
                      {aiManualReplyPauseEnabled && (
                        <div className="flex items-center gap-3">
                          <label className="input-label mb-0 shrink-0">暂停时长</label>
                          <input
                            type="number"
                            value={aiManualReplyPauseMinutes}
                            onChange={(e) => setAiManualReplyPauseMinutes(Number(e.target.value))}
                            className="input-ios w-28"
                            min="1"
                            max="1440"
                          />
                          <span className="text-sm text-slate-500 dark:text-slate-400">分钟（1–1440）</span>
                        </div>
                      )}
                    </div>
                  )}

                  {/* 单独指定 Key 属于高级选项，默认收起：一般只用 AI 总控那一份 */}
                  <details className="border-t border-slate-200 dark:border-slate-700 pt-4">
                    <summary className="cursor-pointer text-xs text-slate-500 dark:text-slate-400 hover:text-slate-700 dark:hover:text-slate-200">
                      高级：这个账号单独指定 Key / 模型（一般不填，自动用 AI 总控的）
                    </summary>
                    <p className="text-xs text-slate-400 mt-2 mb-3">
                      只有这个账号想用别的 Key 或别的模型时才展开填；留空就跟着总控走。
                    </p>
                    <div className="space-y-3">
                      <div className="input-group">
                        <label className="input-label">服务商</label>
                        <select
                          value={currentAIProviderPreset?.key || 'custom'}
                          onChange={(e) => handleAIProviderPresetChange(e.target.value)}
                          className="input-ios"
                        >
                          {AI_PROVIDER_PRESETS.map(p => (
                            <option key={p.key} value={p.key}>{p.label}</option>
                          ))}
                        </select>
                        <p className="text-xs text-slate-400 mt-1">
                          {currentAIProviderPreset?.description}
                        </p>
                      </div>
                      <div className="input-group">
                        <label className="input-label">API地址</label>
                        <input
                          type="text"
                          value={aiApiUrl}
                          onChange={(e) => setAiApiUrl(e.target.value)}
                          className="input-ios"
                          placeholder={currentAIProviderPreset?.base_url || AI_PROVIDER_DEFAULT_BASE_URLS[aiProviderType]}
                        />
                        <p className="text-xs text-slate-400 mt-1">
                          {aiProviderType === 'openai_compatible' && '填接口地址（到 /v1 为止），不是控制台网页地址；无需补全 /chat/completions'}
                          {aiProviderType === 'anthropic' && '无需补全 /v1/messages'}
                          {aiProviderType === 'gemini' && '无需补全 /v1beta/models'}
                          {aiProviderType === 'dashscope_app' && '请填入完整的 .../apps/{app_id}/completion 地址'}
                        </p>
                      </div>
                      <div className="input-group">
                        <label className="input-label">API Key</label>
                        <div className="relative">
                          <input
                            type={showAiApiKey ? 'text' : 'password'}
                            value={aiApiKey}
                            onChange={(e) => setAiApiKey(e.target.value)}
                            className="input-ios pr-9"
                            placeholder="sk-..."
                          />
                          <button
                            type="button"
                            onClick={() => setShowAiApiKey(v => !v)}
                            className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                            aria-label={showAiApiKey ? '隐藏API Key' : '显示API Key'}
                          >
                            {showAiApiKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                          </button>
                        </div>
                      </div>
                      <div className="input-group">
                        {/* 注意：label 不能包裹 button，否则点击 label 任意位置都会触发内部 button 的 click 事件。改用 div 容器隔离 */}
                        <div className="input-label flex items-center justify-between">
                          <span>模型名称</span>
                          <button
                            type="button"
                            onClick={handleFetchAIModels}
                            disabled={aiModelsLoading || aiProviderType === 'dashscope_app'}
                            className="text-xs text-blue-500 hover:text-blue-600 disabled:text-slate-400 disabled:cursor-not-allowed flex items-center gap-1"
                          >
                            {aiModelsLoading ? (
                              <>
                                <Loader2 className="w-3 h-3 animate-spin" />
                                获取中...
                              </>
                            ) : (
                              <>
                                <RefreshCw className="w-3 h-3" />
                                获取模型列表
                              </>
                            )}
                          </button>
                        </div>
                        <div className="relative">
                          <input
                            type="text"
                            value={aiModelName}
                            onChange={(e) => {
                              setAiModelName(e.target.value)
                              setAiModelFilterByInput(true)
                              if (aiModelOptions.length > 0) setShowAiModelDropdown(true)
                            }}
                            onFocus={() => {
                              if (aiModelOptions.length > 0) setShowAiModelDropdown(true)
                            }}
                            onBlur={() => { window.setTimeout(() => setShowAiModelDropdown(false), 150) }}
                            className="input-ios pr-9"
                            placeholder={currentAIProviderPreset?.models?.[0] || '手动输入模型名'}
                          />
                          {aiModelOptions.length > 0 && (
                            <button
                              type="button"
                              onMouseDown={(e) => {
                                e.preventDefault()
                                setAiModelFilterByInput(false)
                                setShowAiModelDropdown(v => !v)
                              }}
                              className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                              aria-label="展开模型列表"
                            >
                              <ChevronDown className={`w-4 h-4 transition-transform ${showAiModelDropdown ? 'rotate-180' : ''}`} />
                            </button>
                          )}
                          {showAiModelDropdown && aiModelOptions.length > 0 && (() => {
                            const q = aiModelName.trim().toLowerCase()
                            const filtered = aiModelFilterByInput && q
                              ? aiModelOptions.filter(m =>
                                  m.id.toLowerCase().includes(q) ||
                                  (m.name || '').toLowerCase().includes(q)
                                )
                              : aiModelOptions
                            return (
                              <div className="absolute z-20 mt-1 w-full bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg shadow-lg max-h-60 overflow-auto">
                                {filtered.length === 0 ? (
                                  <div className="px-3 py-2 text-xs text-slate-400">无匹配模型，将按当前输入保存</div>
                                ) : (
                                  filtered.map(model => (
                                    <div
                                      key={model.id}
                                      onMouseDown={(e) => {
                                        e.preventDefault()
                                        setAiModelName(model.id)
                                        setAiModelFilterByInput(false)
                                        setShowAiModelDropdown(false)
                                      }}
                                      className={`px-3 py-2 cursor-pointer text-sm hover:bg-slate-100 dark:hover:bg-slate-700 ${aiModelName === model.id ? 'bg-blue-50 dark:bg-blue-900/30' : ''}`}
                                    >
                                      <div className="font-mono text-slate-700 dark:text-slate-200">{model.id}</div>
                                      {model.name && model.name !== model.id && (
                                        <div className="text-xs text-slate-400 mt-0.5">{model.name}</div>
                                      )}
                                    </div>
                                  ))
                                )}
                              </div>
                            )
                          })()}
                        </div>
                        <p className="text-xs text-slate-400 mt-1">
                          {aiProviderType === 'dashscope_app'
                            ? '阿里云百炼应用编排无需填写模型名'
                            : aiModelOptions.length > 0
                              ? `已加载 ${aiModelOptions.length} 个模型，可直接选择或继续手动输入`
                              : '可手动输入或点击右侧按钮获取该服务商支持的模型列表'}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={handleTestAI}
                        disabled={aiTesting}
                        className="btn-ios-primary w-full"
                      >
                        {aiTesting ? (
                          <span className="flex items-center justify-center gap-2">
                            <Loader2 className="w-4 h-4 animate-spin" />
                            测试中...
                          </span>
                        ) : (
                          '测试AI连接'
                        )}
                      </button>
                    </div>
                  </details>

                  {/* 议价设置 */}
                  <div className="border-t border-slate-200 dark:border-slate-700 pt-4">
                    <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300 mb-3">议价设置</h3>
                    <div className="grid grid-cols-3 gap-3">
                      <div className="input-group">
                        <label className="input-label text-xs">最大折扣(%)</label>
                        <input
                          type="number"
                          value={aiMaxDiscountPercent}
                          onChange={(e) => setAiMaxDiscountPercent(Number(e.target.value))}
                          className="input-ios"
                          min="0"
                          max="100"
                        />
                      </div>
                      <div className="input-group">
                        <label className="input-label text-xs">最大减价(元)</label>
                        <input
                          type="number"
                          value={aiMaxDiscountAmount}
                          onChange={(e) => setAiMaxDiscountAmount(Number(e.target.value))}
                          className="input-ios"
                          min="0"
                        />
                      </div>
                      <div className="input-group">
                        <label className="input-label text-xs">最大议价轮数</label>
                        <input
                          type="number"
                          value={aiMaxBargainRounds}
                          onChange={(e) => setAiMaxBargainRounds(Number(e.target.value))}
                          className="input-ios"
                          min="1"
                          max="10"
                        />
                      </div>
                    </div>
                  </div>

                  {/* AI 介入深度 */}
                  <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3 space-y-2.5">
                    <div>
                      <p className="text-sm font-medium text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
                        <Sparkles className="w-4 h-4 text-violet-500" />
                        AI 介入深度
                      </p>
                      <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                        决定 AI 管多少：只报价 / 报价+引导 / 全程接管 / 直接关停
                      </p>
                      <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">
                        这一项和「回复档位」是同一个东西的两半。建议改用账号菜单里的
                        「客服工作方式」一次选完，不用两边对。
                      </p>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {AI_CHAT_MODE_OPTIONS.map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setAiChatMode(opt.value)}
                          className={`text-left rounded-lg border p-2.5 transition-colors ${
                            aiChatMode === opt.value
                              ? 'border-violet-500 bg-violet-50 dark:bg-violet-900/30'
                              : 'border-slate-200 dark:border-slate-600 hover:border-violet-300 dark:hover:border-violet-600'
                          }`}
                        >
                          <span className={`block text-xs font-medium ${
                            aiChatMode === opt.value
                              ? 'text-violet-700 dark:text-violet-300'
                              : 'text-slate-700 dark:text-slate-200'
                          }`}>{opt.label}</span>
                          <span className="block text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 leading-snug">
                            {opt.desc}
                          </span>
                        </button>
                      ))}
                    </div>
                    <p className="text-[11px] text-slate-400 dark:text-slate-500">
                      想完全不接 AI、只发模板：这里选「AI 关停」，账号档位选「只自动报价」。
                    </p>
                  </div>

                  {/* 本账号补充规则 */}
                  <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3 space-y-2">
                    <div>
                      <p className="text-sm font-medium text-slate-800 dark:text-slate-200">本账号补充规则</p>
                      <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                        只对这个账号生效，用来写跟别的账号不一样的地方；没有就留空
                      </p>
                    </div>
                    <textarea
                      value={aiAccountNotes}
                      onChange={(e) => setAiAccountNotes(e.target.value)}
                      rows={3}
                      maxLength={2000}
                      className="input-ios w-full resize-y text-xs leading-relaxed"
                      placeholder="例如：这个账号只卖内场，客户问看台就如实说没有"
                    />
                  </div>

                  {/* 客服人设 + 对话式训练 */}
                  <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3 space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-medium text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
                          <Bot className="w-4 h-4 text-blue-500" />
                          客服人设
                        </p>
                        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                          告诉 AI 你是谁、怎么说话；价格仍由票务算，AI 只能复述
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={openAITrain}
                        className="shrink-0 text-xs px-2.5 py-1.5 rounded-lg bg-blue-50 text-blue-600 hover:bg-blue-100 dark:bg-blue-900/30 dark:text-blue-300 dark:hover:bg-blue-900/50 font-medium"
                      >
                        对话式训练
                      </button>
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {AI_PERSONA_PRESETS.map((preset) => (
                        <button
                          key={preset.key}
                          type="button"
                          title={preset.hint}
                          onClick={() => setAiPersona(preset.text)}
                          className="text-xs px-2 py-1 rounded-full border border-slate-200 dark:border-slate-600 text-slate-600 dark:text-slate-300 hover:border-blue-400 hover:text-blue-600 dark:hover:border-blue-500 dark:hover:text-blue-300 transition-colors"
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>

                    <textarea
                      value={aiPersona}
                      onChange={(e) => setAiPersona(e.target.value)}
                      className="input-ios h-28 resize-none text-xs leading-relaxed"
                      placeholder="例：你是卖演唱会票的票务，自称我，语气干脆；报价后问客户要几张、让他直接拍下。"
                    />
                    <p className="text-[11px] text-slate-400 dark:text-slate-500">
                      留空 = 用系统默认票务人设。人设只影响说话方式，改不了价格。
                    </p>
                  </div>

                  {/* 自定义提示词 */}
                  <div className="input-group">
                    <label className="input-label">自定义提示词 (JSON格式)</label>
                    <textarea
                      value={aiCustomPrompts}
                      onChange={(e) => setAiCustomPrompts(e.target.value)}
                      className="input-ios h-24 resize-none font-mono text-xs"
                      placeholder='{"classify": "分类提示词", "price": "议价提示词", "tech": "技术提示词", "default": "默认提示词"}'
                    />
                    <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                      留空使用系统默认提示词
                    </p>
                  </div>

                  {/* 配置提示 */}
                  <div className="bg-slate-50 dark:bg-slate-800/50 rounded-lg p-3 text-xs text-slate-500 dark:text-slate-400">
                    {aiProviderType === 'openai_compatible' && (
                      <>
                        <p className="font-medium mb-1">OpenAI兼容服务示例:</p>
                        <ul className="space-y-0.5 list-disc list-inside">
                          <li><span className="text-blue-500">阿里云百炼(推荐)</span>: https://dashscope.aliyuncs.com/compatible-mode/v1</li>
                          <li>阿里云模型: qwen-plus、qwen-turbo、qwen-max、qwen-long</li>
                          <li>OpenAI: https://api.openai.com/v1</li>
                          <li>DeepSeek: https://api.deepseek.com / Moonshot: https://api.moonshot.cn/v1</li>
                          <li>国内中转: 使用服务商提供的API地址</li>
                        </ul>
                        <p className="mt-2 text-slate-400">
                          阿里云百炼平台: <a href="https://bailian.console.aliyun.com/" target="_blank" rel="noopener noreferrer" className="text-blue-500 hover:underline">https://bailian.console.aliyun.com/</a>
                        </p>
                      </>
                    )}
                    {aiProviderType === 'anthropic' && (
                      <>
                        <p className="font-medium mb-1">Anthropic Claude 配置:</p>
                        <ul className="space-y-0.5 list-disc list-inside">
                          <li>API地址: https://api.anthropic.com</li>
                          <li>常用模型: claude-3-5-sonnet-latest、claude-3-5-haiku-latest、claude-3-opus-latest</li>
                          <li>API Key 从 console.anthropic.com 获取</li>
                        </ul>
                      </>
                    )}
                    {aiProviderType === 'gemini' && (
                      <>
                        <p className="font-medium mb-1">Google Gemini 配置:</p>
                        <ul className="space-y-0.5 list-disc list-inside">
                          <li>API地址: https://generativelanguage.googleapis.com</li>
                          <li>常用模型: gemini-1.5-pro、gemini-1.5-flash、gemini-2.0-flash</li>
                          <li>API Key 从 Google AI Studio 获取</li>
                        </ul>
                      </>
                    )}
                    {aiProviderType === 'dashscope_app' && (
                      <>
                        <p className="font-medium mb-1">阿里云百炼应用编排:</p>
                        <ul className="space-y-0.5 list-disc list-inside">
                          <li>API地址需包含 app_id，例如 https://dashscope.aliyuncs.com/api/v1/apps/&lt;app_id&gt;/completion</li>
                          <li>无需填写模型名，由应用编排内部决定</li>
                          <li>API Key 在 bailian.console.aliyun.com 中创建</li>
                        </ul>
                      </>
                    )}
                  </div>
                </>
              )}
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={aiSettingsSaving}>
                取消
              </button>
              <button
                onClick={handleSaveAISettings}
                className="btn-ios-primary"
                disabled={aiSettingsSaving || aiSettingsLoading}
              >
                {aiSettingsSaving ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    保存中...
                  </span>
                ) : (
                  '保存'
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* AI 对话式训练弹窗 */}
      {activeModal === 'ai-train' && aiSettingsAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg" style={{ maxHeight: '86vh', display: 'flex', flexDirection: 'column' }}>
            <div className="modal-header">
              <div>
                <h2 className="modal-title">训练你的客服 AI</h2>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  像带新人一样跟它说话，聊完点「采用」写入人设
                </p>
              </div>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="modal-body space-y-3" style={{ flex: 1, overflowY: 'auto' }}>
              <div className="space-y-2">
                {aiTrainMessages.map((msg, idx) => (
                  <div
                    key={idx}
                    className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
                  >
                    <div
                      className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm whitespace-pre-wrap break-words ${
                        msg.role === 'user'
                          ? 'bg-blue-600 text-white rounded-br-md'
                          : 'bg-slate-100 dark:bg-slate-700 text-slate-800 dark:text-slate-100 rounded-bl-md'
                      }`}
                    >
                      {msg.content}
                    </div>
                  </div>
                ))}
                {aiTrainSending && (
                  <div className="flex justify-start">
                    <div className="bg-slate-100 dark:bg-slate-700 rounded-2xl px-3 py-2">
                      <Loader2 className="w-4 h-4 animate-spin text-slate-400" />
                    </div>
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 dark:border-slate-700 p-3 bg-slate-50/60 dark:bg-slate-800/40">
                <div className="flex items-center justify-between mb-1.5">
                  <p className="text-xs font-medium text-slate-600 dark:text-slate-300">当前人设草稿</p>
                  <span className="text-[11px] text-slate-400">{aiTrainDraftPersona.length} 字</span>
                </div>
                <pre className="text-[11px] leading-relaxed text-slate-600 dark:text-slate-400 whitespace-pre-wrap max-h-32 overflow-y-auto font-sans">
                  {aiTrainDraftPersona || '（还没生成，先聊两句）'}
                </pre>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {['你叫小票，说话活泼点', '客户砍价就说这是最低价了', '报完价问他要几张'].map((hint) => (
                  <button
                    key={hint}
                    type="button"
                    onClick={() => setAiTrainInput(hint)}
                    className="text-[11px] px-2 py-1 rounded-full border border-slate-200 dark:border-slate-600 text-slate-500 dark:text-slate-400 hover:border-blue-400 hover:text-blue-600"
                  >
                    {hint}
                  </button>
                ))}
              </div>
            </div>

            <div className="px-4 py-3 border-t border-slate-200 dark:border-slate-700">
              <div className="flex items-end gap-2">
                <textarea
                  value={aiTrainInput}
                  onChange={(e) => setAiTrainInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault()
                      void handleSendAITrain()
                    }
                  }}
                  rows={2}
                  className="input-ios flex-1 resize-none text-sm"
                  placeholder="例：你要有自己的名字，别叫亲；客户问价直接给价，然后催他拍"
                />
                <button
                  type="button"
                  onClick={() => void handleSendAITrain()}
                  disabled={aiTrainSending || !aiTrainInput.trim()}
                  className="btn-ios-primary h-10 px-3 flex items-center justify-center disabled:opacity-50"
                >
                  {aiTrainSending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <div className="modal-footer">
              <button type="button" onClick={() => setActiveModal('ai-settings')} className="btn-ios-secondary">
                返回设置
              </button>
              <button
                type="button"
                onClick={handleAdoptPersona}
                className="btn-ios-primary"
                disabled={!aiTrainDraftPersona.trim()}
              >
                采用这份人设
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 代理设置弹窗 */}
      {activeModal === 'proxy-settings' && proxySettingsAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">代理设置</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              {proxySettingsLoading ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="w-6 h-6 animate-spin text-blue-500" />
                </div>
              ) : (
                <>
                  <div className="input-group">
                    <label className="input-label">账号</label>
                    <input
                      type="text"
                      value={proxySettingsAccount.id}
                      disabled
                      className="input-ios bg-slate-100 dark:bg-slate-700"
                    />
                  </div>

                  <div className="input-group">
                    <label className="input-label">代理类型</label>
                    <select
                      value={proxyType}
                      onChange={(e) => setProxyType(e.target.value as 'none' | 'http' | 'https' | 'socks5')}
                      className="input-ios"
                    >
                      <option value="none">不使用代理</option>
                      <option value="http">HTTP</option>
                      <option value="https">HTTPS</option>
                      <option value="socks5">SOCKS5</option>
                    </select>
                  </div>

                  {proxyType !== 'none' && (
                    <>
                      <div className="grid grid-cols-3 gap-3">
                        <div className="input-group col-span-2">
                          <label className="input-label">代理地址</label>
                          <input
                            type="text"
                            value={proxyHost}
                            onChange={(e) => setProxyHost(e.target.value)}
                            className="input-ios"
                            placeholder="127.0.0.1"
                          />
                        </div>
                        <div className="input-group">
                          <label className="input-label">端口</label>
                          <input
                            type="number"
                            value={proxyPort}
                            onChange={(e) => setProxyPort(e.target.value ? Number(e.target.value) : '')}
                            className="input-ios"
                            placeholder="7890"
                            min="1"
                            max="65535"
                          />
                        </div>
                      </div>

                      <div className="border-t border-slate-100 dark:border-slate-700 pt-4">
                        <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">
                          代理认证（可选）
                        </p>
                        <div className="grid grid-cols-2 gap-3">
                          <div className="input-group">
                            <label className="input-label">用户名</label>
                            <input
                              type="text"
                              value={proxyUser}
                              onChange={(e) => setProxyUser(e.target.value)}
                              className="input-ios"
                              placeholder="可选"
                            />
                          </div>
                          <div className="input-group">
                            <label className="input-label">密码</label>
                            <input
                              type="password"
                              value={proxyPass}
                              onChange={(e) => setProxyPass(e.target.value)}
                              className="input-ios"
                              placeholder="可选"
                            />
                          </div>
                        </div>
                      </div>
                    </>
                  )}

                  <div className="bg-slate-50 dark:bg-slate-800/50 rounded-lg p-3 text-xs text-slate-500 dark:text-slate-400">
                    <p className="font-medium mb-1">说明：</p>
                    <ul className="space-y-0.5 list-disc list-inside">
                      <li>代理用于WebSocket连接和API请求</li>
                      <li>SOCKS5代理支持更好，推荐使用</li>
                      <li>修改代理后需要重启账号监听才能生效</li>
                    </ul>
                  </div>
                </>
              )}
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={proxySettingsSaving}>
                取消
              </button>
              <button
                onClick={handleSaveProxySettings}
                className="btn-ios-primary"
                disabled={proxySettingsSaving || proxySettingsLoading}
              >
                {proxySettingsSaving ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    保存中...
                  </span>
                ) : (
                  '保存'
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 消息等待时间设置弹窗 */}
      {activeModal === 'message-expire-time' && messageExpireTimeAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">相同消息等待时间</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="bg-blue-50 dark:bg-blue-900/20 rounded-lg p-3 text-sm text-blue-700 dark:text-blue-300">
                <p>账号: <span className="font-medium">{messageExpireTimeAccount.id}</span></p>
              </div>
              
              <div className="input-group">
                <label className="input-label">等待时间（秒）</label>
                <input
                  type="number"
                  value={messageExpireTime}
                  onChange={(e) => setMessageExpireTime(Math.max(0, Math.min(86400, parseInt(e.target.value) || 0)))}
                  className="input-ios"
                  min={0}
                  max={86400}
                  step={60}
                />
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  {messageExpireTime === 0 
                    ? '当前设置: 不限制（每条消息都会回复）' 
                    : `当前设置: ${Math.floor(messageExpireTime / 60)} 分钟 ${messageExpireTime % 60} 秒`}
                </p>
              </div>

              <div className="grid grid-cols-5 gap-2">
                <button
                  type="button"
                  onClick={() => setMessageExpireTime(0)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${messageExpireTime === 0 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  不限制
                </button>
                <button
                  type="button"
                  onClick={() => setMessageExpireTime(300)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${messageExpireTime === 300 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  5分钟
                </button>
                <button
                  type="button"
                  onClick={() => setMessageExpireTime(600)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${messageExpireTime === 600 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  10分钟
                </button>
                <button
                  type="button"
                  onClick={() => setMessageExpireTime(1800)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${messageExpireTime === 1800 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  30分钟
                </button>
                <button
                  type="button"
                  onClick={() => setMessageExpireTime(3600)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${messageExpireTime === 3600 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  1小时
                </button>
              </div>

              <div className="bg-slate-50 dark:bg-slate-800/50 rounded-lg p-3 text-xs text-slate-500 dark:text-slate-400">
                <p className="font-medium mb-1">说明：</p>
                <ul className="space-y-0.5 list-disc list-inside">
                  <li>防止用户一直重复发同样的消息内容</li>
                  <li>设为0表示不限制，每条消息都会触发回复</li>
                  <li>相同消息在等待时间内不会重复回复</li>
                  <li>超过等待时间后，相同消息可以再次触发回复</li>
                </ul>
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={messageExpireTimeSaving}>
                取消
              </button>
              <button
                onClick={handleSaveMessageExpireTime}
                className="btn-ios-primary"
                disabled={messageExpireTimeSaving}
              >
                {messageExpireTimeSaving ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    保存中...
                  </span>
                ) : (
                  '保存'
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 自动回复延迟设置弹窗 */}
      {activeModal === 'reply-policy' && replyPolicyAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg">
            <div className="modal-header">
              <h2 className="modal-title">客服工作方式</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="bg-emerald-50 dark:bg-emerald-900/20 rounded-lg p-3 text-sm text-emerald-700 dark:text-emerald-300">
                账号: <span className="font-medium">{replyPolicyAccount.id}</span>
              </div>

              {/* 一句话说清"现在到底哪套生效"——老板最容易被这个坑到 */}
              <div className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 px-3 py-2 text-xs text-slate-600 dark:text-slate-300">
                {workModeLoading ? '正在读取 AI 档位…' : describeActiveScript(replyMode, workAiMode)}
                {!workModeLoading && !detectWorkMode(replyMode, workAiMode) && (
                  <span className="ml-2 px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
                    自定义组合
                  </span>
                )}
              </div>

              {/* 一个选择管到底：写 reply_mode + ai_chat_mode 两个字段 */}
              <div>
                <div className="text-sm font-medium mb-1">客户来了怎么办</div>
                <div className="text-xs text-slate-500 mb-2">
                  选一档就行，不用管背后是两个开关。
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {WORK_MODES.map((m) => {
                    const active = replyMode === m.reply_mode && workAiMode === m.ai_chat_mode
                    const toneCls = active
                      ? (m.tone === 'emerald'
                        ? 'border-emerald-500 bg-emerald-50 dark:bg-emerald-900/30'
                        : m.tone === 'blue'
                          ? 'border-blue-500 bg-blue-50 dark:bg-blue-900/30'
                          : m.tone === 'violet'
                            ? 'border-violet-500 bg-violet-50 dark:bg-violet-900/30'
                            : 'border-slate-500 bg-slate-100 dark:bg-slate-800')
                      : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'
                    return (
                      <button
                        key={m.key}
                        type="button"
                        onClick={() => { setReplyMode(m.reply_mode); setWorkAiMode(m.ai_chat_mode) }}
                        className={`text-left p-3 rounded-lg border transition-colors ${toneCls}`}
                      >
                        <div className="text-sm font-medium flex items-center gap-1.5">
                          {m.label}
                          {m.needs_ai && !workAiEnabled && (
                            <span className="text-[10px] px-1 py-0.5 rounded bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
                              AI 未开
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-slate-500 mt-1">{m.desc}</div>
                        <div className="text-[11px] text-slate-400 mt-1">报价话术：{m.script}</div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* 高级：老的两套开关，需要精细控制的人再用 */}
              <div className="border-t border-slate-200 dark:border-slate-700 pt-3">
                <button
                  type="button"
                  onClick={() => setAdvancedOpen(v => !v)}
                  className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
                >
                  <ChevronDown className={`w-3.5 h-3.5 transition-transform ${advancedOpen ? 'rotate-180' : ''}`} />
                  高级：手动指定档位（一般不用动）
                </button>
                {advancedOpen && (
                  <div className="mt-3 space-y-3">
                    <div>
                      <div className="text-xs font-medium mb-1.5 text-slate-600 dark:text-slate-300">自动回复档位</div>
                      <div className="grid grid-cols-2 gap-2">
                        {([
                          { v: 'auto', t: '全自动', d: '问价先走票务报价，其他问题交给 AI / 关键词' },
                          { v: 'ticket_only', t: '只自动报价', d: '不接 AI 也能用：只回问价，多套模板轮换，其他消息不回' },
                          { v: 'quote_only', t: '只查价', d: '只算价记日志，不回复（自己盯盘用）' },
                          { v: 'off', t: '全关', d: '人工接管：连查价都不做' },
                        ] as const).map((o) => (
                          <button
                            key={o.v}
                            type="button"
                            onClick={() => setReplyMode(o.v)}
                            className={`text-left p-2 rounded-lg border transition-colors ${
                              replyMode === o.v
                                ? 'border-slate-500 bg-slate-100 dark:bg-slate-800'
                                : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'
                            }`}
                          >
                            <div className="text-xs font-medium">{o.t}</div>
                            <div className="text-[11px] text-slate-500 mt-0.5">{o.d}</div>
                          </button>
                        ))}
                      </div>
                    </div>
                    <div>
                      <div className="text-xs font-medium mb-1.5 text-slate-600 dark:text-slate-300">
                        AI 介入深度（仅「全自动」档位下才有意义）
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        {AI_CHAT_MODE_OPTIONS.map((o) => (
                          <button
                            key={o.value}
                            type="button"
                            onClick={() => setWorkAiMode(o.value)}
                            className={`text-left p-2 rounded-lg border transition-colors ${
                              workAiMode === o.value
                                ? 'border-slate-500 bg-slate-100 dark:bg-slate-800'
                                : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'
                            }`}
                          >
                            <div className="text-xs font-medium">{o.label}</div>
                            <div className="text-[11px] text-slate-500 mt-0.5">{o.desc}</div>
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* 防风控参数 */}
              <div className="border-t border-slate-200 dark:border-slate-700 pt-4">
                <div className="text-sm font-medium mb-1">防风控参数</div>
                <div className="text-xs text-slate-500 mb-3">模拟人工节奏，降低触发闲鱼安全问卷的概率</div>
                <div className="grid grid-cols-2 gap-3">
                  <label className="block">
                    <span className="text-xs text-slate-600 dark:text-slate-400">随机延迟下限（秒）</span>
                    <input type="number" min={0} max={120} value={riskDelayMin}
                      onChange={(e) => setRiskDelayMin(Number(e.target.value))}
                      className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" />
                  </label>
                  <label className="block">
                    <span className="text-xs text-slate-600 dark:text-slate-400">随机延迟上限（秒）</span>
                    <input type="number" min={0} max={120} value={riskDelayMax}
                      onChange={(e) => setRiskDelayMax(Number(e.target.value))}
                      className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" />
                  </label>
                  <label className="block">
                    <span className="text-xs text-slate-600 dark:text-slate-400">每分钟最多回复（条）</span>
                    <input type="number" min={0} max={600} value={riskRate}
                      onChange={(e) => setRiskRate(Number(e.target.value))}
                      className="mt-1 w-full px-2 py-1.5 text-sm rounded border border-slate-200 dark:border-slate-700 bg-transparent" />
                  </label>
                  <div className="flex items-end pb-1">
                    <label className="flex items-center gap-2 cursor-pointer text-xs text-slate-600 dark:text-slate-400">
                      <input type="checkbox" checked={riskRotate}
                        onChange={(e) => setRiskRotate(e.target.checked)}
                        className="w-4 h-4" />
                      话术轮换（价格不变，只换说法）
                    </label>
                  </div>
                </div>
                <div className="mt-3 text-xs text-slate-400">
                  建议：延迟 3–15 秒、每分钟不超过 20 条。检测到闲鱼安全问卷会自动停发。
                </div>
              </div>

              <div className="rounded-lg bg-slate-50 dark:bg-slate-800/60 p-3 text-xs text-slate-500 dark:text-slate-400 leading-relaxed">
                <div className="font-medium text-slate-700 dark:text-slate-300 mb-1">人工优先</div>
                只要你在自己的闲鱼 App 里给这个买家回过一句话，这个会话的自动回复就会
                暂停（时长按账号的「自动回复延迟/暂停」设置，默认 10 分钟），
                票务报价和 AI 都会让路，不会跟你抢着发。机器人自己发的消息不会被误判成人工。
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={replyPolicySaving}>取消</button>
              <button type="button" onClick={handleSaveReplyPolicy} className="btn-ios-primary" disabled={replyPolicySaving}>
                {replyPolicySaving ? '保存中...' : '保存工作方式'}
              </button>
            </div>
          </div>
        </div>
      )}

      {activeModal === 'reply-delay' && replyDelayAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">自动回复延迟</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="bg-blue-50 dark:bg-blue-900/20 rounded-lg p-3 text-sm text-blue-700 dark:text-blue-300">
                <p>账号: <span className="font-medium">{replyDelayAccount.id}</span></p>
              </div>

              <div className="input-group">
                <label className="input-label">延迟时间（秒）</label>
                <input
                  type="number"
                  value={replyDelay}
                  onChange={(e) => setReplyDelay(Math.max(0, Math.min(3600, parseInt(e.target.value) || 0)))}
                  className="input-ios"
                  min={0}
                  max={3600}
                  step={1}
                />
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  {replyDelay === 0
                    ? '当前设置: 立即回复（不延迟）'
                    : `当前设置: 延迟 ${replyDelay} 秒后回复`}
                </p>
              </div>

              <div className="grid grid-cols-5 gap-2">
                <button
                  type="button"
                  onClick={() => setReplyDelay(0)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${replyDelay === 0 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  立即
                </button>
                <button
                  type="button"
                  onClick={() => setReplyDelay(3)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${replyDelay === 3 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  3秒
                </button>
                <button
                  type="button"
                  onClick={() => setReplyDelay(5)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${replyDelay === 5 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  5秒
                </button>
                <button
                  type="button"
                  onClick={() => setReplyDelay(10)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${replyDelay === 10 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  10秒
                </button>
                <button
                  type="button"
                  onClick={() => setReplyDelay(30)}
                  className={`px-3 py-2 text-xs rounded-lg border transition-colors ${replyDelay === 30 ? 'bg-blue-500 text-white border-blue-500' : 'border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
                >
                  30秒
                </button>
              </div>

              <div className="bg-slate-50 dark:bg-slate-800/50 rounded-lg p-3 text-xs text-slate-500 dark:text-slate-400">
                <p className="font-medium mb-1">说明：</p>
                <ul className="space-y-0.5 list-disc list-inside">
                  <li>自动回复在发送前会先等待设定的秒数</li>
                  <li>设为0表示立即回复，不做延迟</li>
                  <li>延迟可让回复显得更自然，降低风控风险</li>
                  <li>最大可设置 3600 秒（1小时）</li>
                </ul>
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary" disabled={replyDelaySaving}>
                取消
              </button>
              <button
                onClick={handleSaveReplyDelay}
                className="btn-ios-primary"
                disabled={replyDelaySaving}
              >
                {replyDelaySaving ? (
                  <span className="flex items-center gap-2">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    保存中...
                  </span>
                ) : (
                  '保存'
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 禁止发货规则设置弹窗 */}
      {activeModal === 'delivery-disabled' && deliveryDisabledAccount && (
        <DeliveryBlockRulesModal
          accountId={deliveryDisabledAccount.id}
          accountDisplayId={deliveryDisabledAccount.id}
          onClose={closeModal}
        />
      )}

      {/* 退款订单注销设置弹窗 */}
      {activeModal === 'refund-cancel' && refundCancelAccount && (
        <RefundCancelModal
          accountId={refundCancelAccount.id}
          accountDisplayId={refundCancelAccount.id}
          onClose={closeModal}
        />
      )}

      {/* 同意后发货设置弹窗 */}
      {activeModal === 'agree-deliver' && agreeDeliverAccount && (
        <AgreeDeliverModal
          accountId={agreeDeliverAccount.id}
          accountDisplayId={agreeDeliverAccount.id}
          onClose={closeModal}
        />
      )}

      {/* 人脸验证弹窗 */}
      {activeModal === 'face-verification' && faceVerificationAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg">
            <div className="modal-header">
              <h2 className="modal-title">人脸验证</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body">
              <div className="bg-blue-50 dark:bg-blue-900/20 rounded-lg p-3 text-sm text-blue-700 dark:text-blue-300 mb-4">
                <p>账号: <span className="font-medium">{faceVerificationAccount.id}</span></p>
              </div>
              
              {faceVerificationLoading ? (
                <div className="flex flex-col items-center justify-center py-12">
                  <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
                  <p className="mt-3 text-sm text-slate-500">加载中...</p>
                </div>
              ) : faceVerificationScreenshot ? (
                <div className="space-y-4">
                  <div className="flex justify-center">
                    <img 
                      src={`${faceVerificationScreenshot.path}?t=${Date.now()}`} 
                      alt="人脸验证二维码" 
                      className="max-w-full rounded-lg border-2 border-slate-200 dark:border-slate-700"
                      style={{ maxHeight: '400px' }}
                    />
                  </div>
                  <div className="text-center">
                    <p className="text-sm text-slate-600 dark:text-slate-300">
                      请使用手机闲鱼APP扫描上方二维码完成验证
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                      创建时间: {faceVerificationScreenshot.created_time_str}
                    </p>
                  </div>
                  <div className="flex justify-center">
                    <button
                      onClick={() => setDeleteFaceConfirm(true)}
                      className="btn-ios-secondary text-red-600 hover:bg-red-50 dark:hover:bg-red-900/30"
                    >
                      <Trash2 className="w-4 h-4" />
                      删除截图
                    </button>
                  </div>
                </div>
              ) : (
                <div className="flex flex-col items-center justify-center py-12">
                  <ScanFace className="w-12 h-12 text-slate-300 dark:text-slate-600" />
                  <p className="mt-3 text-sm text-slate-500">暂无验证截图</p>
                  <p className="text-xs text-slate-400 mt-1">当需要人脸验证时，截图会自动保存在这里</p>
                </div>
              )}
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary">
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 确认收货消息弹窗 */}
      {activeModal === 'confirm-receipt' && confirmReceiptAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-lg">
            <div className="modal-header">
              <h2 className="modal-title">确认收货消息</h2>
              <button type="button" onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="bg-emerald-50 dark:bg-emerald-900/20 rounded-lg p-3 text-sm text-emerald-700 dark:text-emerald-300">
                <p>账号: <span className="font-medium">{confirmReceiptAccount.id}</span></p>
              </div>
              
              {/* 启用开关 */}
              <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">启用确认收货消息</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">开启后，买家确认收货时自动发送消息</p>
                </div>
                <label className="switch-ios">
                  <input
                    type="checkbox"
                    checked={confirmReceiptEnabled}
                    onChange={(e) => setConfirmReceiptEnabled(e.target.checked)}
                  />
                  <span className="switch-slider" />
                </label>
              </div>
              
              {/* 消息内容 */}
              <div className="input-group">
                <label className="input-label">消息内容</label>
                <textarea
                  value={confirmReceiptContent}
                  onChange={(e) => setConfirmReceiptContent(e.target.value)}
                  placeholder="例如：感谢您的购买，欢迎下次光临！如有问题请随时联系~"
                  className="input-ios min-h-[100px] resize-none"
                  maxLength={500}
                />
                <p className="input-hint">{confirmReceiptContent.length}/500</p>
              </div>
              
              {/* 图片上传 */}
              <div className="input-group">
                <label className="input-label">消息图片（可选）</label>
                <div className="flex items-start gap-3">
                  {confirmReceiptImage ? (
                    <div className="relative w-24 h-24 rounded-lg overflow-hidden border border-slate-200 dark:border-slate-700">
                      <img
                        src={confirmReceiptImage}
                        alt="消息图片"
                        className="w-full h-full object-cover"
                      />
                      <button
                        type="button"
                        onClick={() => setConfirmReceiptImage('')}
                        className="absolute top-1 right-1 p-1 bg-red-500 text-white rounded-full hover:bg-red-600"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => confirmReceiptImageInputRef.current?.click()}
                      disabled={confirmReceiptImageUploading}
                      className="w-24 h-24 flex flex-col items-center justify-center border-2 border-dashed border-slate-300 dark:border-slate-600 rounded-lg hover:border-emerald-500 dark:hover:border-emerald-500 transition-colors"
                    >
                      {confirmReceiptImageUploading ? (
                        <Loader2 className="w-6 h-6 text-slate-400 animate-spin" />
                      ) : (
                        <>
                          <ImagePlus className="w-6 h-6 text-slate-400" />
                          <span className="text-xs text-slate-400 mt-1">上传图片</span>
                        </>
                      )}
                    </button>
                  )}
                  <input
                    ref={confirmReceiptImageInputRef}
                    type="file"
                    accept="image/*"
                    onChange={handleConfirmReceiptImageUpload}
                    className="hidden"
                  />
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  支持 JPG、PNG、GIF 格式，最大 5MB
                </p>
                <p className="text-xs text-amber-600 dark:text-amber-400 mt-1">
                  发送顺序：如果同时配置了图片和文字，将先发送图片，再发送文字内容
                </p>
              </div>

              {/* 使用说明 */}
              <div className="p-3 bg-blue-50 dark:bg-blue-900/20 rounded-lg">
                <p className="text-xs text-blue-600 dark:text-blue-400">
                  <strong>使用说明：</strong><br />
                  • 当买家点击「确认收货」后，系统会自动向买家发送此消息<br />
                  • 可用于感谢购买、引导好评、推荐其他商品等<br />
                  • 每笔订单只会发送一次确认收货消息
                </p>
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary">
                取消
              </button>
              <button
                type="button"
                onClick={handleSaveConfirmReceipt}
                disabled={confirmReceiptSaving}
                className="btn-ios-primary"
              >
                {confirmReceiptSaving && <Loader2 className="w-4 h-4 animate-spin" />}
                保存
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 自动评价配置弹窗 */}
      {activeModal === 'auto-rate' && autoRateAccount && (
        <div className="modal-overlay">
          <div className="modal-content max-w-md">
            <div className="modal-header">
              <h2 className="modal-title">自动评价配置</h2>
              <button onClick={closeModal} className="modal-close">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="modal-body space-y-4">
              <div className="input-group">
                <label className="input-label">账号</label>
                <input
                  type="text"
                  value={autoRateAccount.id}
                  disabled
                  className="input-ios bg-slate-100 dark:bg-slate-700"
                />
              </div>
              
              {/* 启用开关 */}
              <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">启用自动评价</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">开启后，收到评价请求时自动评价买家</p>
                </div>
                <button
                  type="button"
                  onClick={() => setAutoRateEnabled(!autoRateEnabled)}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                    autoRateEnabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                      autoRateEnabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>
              
              {/* 评价类型选择 */}
              <div className="input-group">
                <label className="input-label">评价内容来源</label>
                <div className="flex gap-4">
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      type="radio"
                      name="rateType"
                      value="text"
                      checked={autoRateType === 'text'}
                      onChange={() => setAutoRateType('text')}
                      className="w-4 h-4 text-blue-600"
                    />
                    <span className="text-sm text-slate-700 dark:text-slate-300">固定文字</span>
                  </label>
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      type="radio"
                      name="rateType"
                      value="api"
                      checked={autoRateType === 'api'}
                      onChange={() => setAutoRateType('api')}
                      className="w-4 h-4 text-blue-600"
                    />
                    <span className="text-sm text-slate-700 dark:text-slate-300">API获取</span>
                  </label>
                </div>
              </div>
              
              {/* 固定文字输入 */}
              {autoRateType === 'text' && (
                <div className="input-group">
                  <label className="input-label">评价内容</label>
                  <textarea
                    value={autoRateTextContent}
                    onChange={(e) => setAutoRateTextContent(e.target.value)}
                    placeholder="例如：不错的买家，交易愉快！"
                    className="input-ios min-h-[80px] resize-none"
                    maxLength={200}
                  />
                  <p className="input-hint">{autoRateTextContent.length}/200</p>
                </div>
              )}
              
              {/* API地址输入 */}
              {autoRateType === 'api' && (
                <div className="input-group">
                  <label className="input-label">API地址</label>
                  <input
                    type="text"
                    value={autoRateApiUrl}
                    onChange={(e) => setAutoRateApiUrl(e.target.value)}
                    placeholder="https://example.com/api/rate"
                    className="input-ios"
                  />
                  <p className="input-hint">API返回的全部内容将作为评价内容，超时时间30秒</p>
                </div>
              )}

              {/* 好评后自动发送消息（#232） */}
              <div className="flex items-center justify-between py-3 border-b border-slate-100 dark:border-slate-700">
                <div>
                  <p className="font-medium text-slate-900 dark:text-slate-100">好评后自动发送消息</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">需同时启用自动评价；评价买家成功后自动发送下方配置的消息</p>
                </div>
                <button
                  type="button"
                  onClick={() => setAutoRateThanksEnabled(!autoRateThanksEnabled)}
                  className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                    autoRateThanksEnabled ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                      autoRateThanksEnabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>

              {autoRateThanksEnabled && (
                <div className="input-group">
                  <label className="input-label">好评后发送的消息内容</label>
                  <textarea
                    value={autoRateThanksContent}
                    onChange={(e) => setAutoRateThanksContent(e.target.value)}
                    placeholder="例如：感谢您的支持！有问题随时联系我，欢迎下次光临~"
                    className="input-ios min-h-[80px] resize-none"
                    maxLength={500}
                  />
                  <p className="input-hint">{autoRateThanksContent.length}/500</p>
                </div>
              )}

              {/* 使用说明 */}
              <div className="p-3 bg-blue-50 dark:bg-blue-900/20 rounded-lg">
                <p className="text-xs text-blue-600 dark:text-blue-400">
                  <strong>使用说明：</strong><br />
                  • 当收到「快给ta一个评价吧」消息时，系统会自动评价买家<br />
                  • 固定文字：使用您设置的固定评价内容<br />
                  • API获取：请求API地址，将返回内容作为评价内容<br />
                  • 评价成功后会自动更新订单的评价状态<br />
                  • 开启「好评后自动发送消息」后，评价买家成功会自动发送配置的消息，每个订单仅发送一次
                </p>
              </div>
            </div>
            <div className="modal-footer">
              <button type="button" onClick={closeModal} className="btn-ios-secondary">
                取消
              </button>
              <button
                type="button"
                onClick={handleSaveAutoRate}
                disabled={autoRateSaving}
                className="btn-ios-primary"
              >
                {autoRateSaving && <Loader2 className="w-4 h-4 animate-spin" />}
                保存
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 删除账号确认弹窗 */}
      <ConfirmModal
        isOpen={deleteAccountConfirm.open}
        title="删除确认"
        message="确定要删除这个账号吗？删除后无法恢复。"
        confirmText="删除"
        cancelText="取消"
        type="danger"
        loading={deleting}
        onConfirm={() => deleteAccountConfirm.id && handleDelete(deleteAccountConfirm.id)}
        onCancel={() => setDeleteAccountConfirm({ open: false, id: null })}
      />

      {/* 删除人脸验证截图确认弹窗 */}
      <ConfirmModal
        isOpen={deleteFaceConfirm}
        title="删除确认"
        message="确定要删除该验证截图吗？"
        confirmText="删除"
        cancelText="取消"
        type="danger"
        loading={deleting}
        onConfirm={handleDeleteFaceVerification}
        onCancel={() => setDeleteFaceConfirm(false)}
      />

      {/* 导入弹窗 */}
      {showImportModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={() => !importing && setShowImportModal(false)}>
          <div className="bg-white dark:bg-slate-800 rounded-xl shadow-xl w-full max-w-md mx-4 p-6" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-lg font-semibold text-slate-800 dark:text-slate-200">导入账号数据</h3>
              <button onClick={() => !importing && setShowImportModal(false)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* 拖拽/选择文件区域 */}
            <div
              className={`border-2 border-dashed rounded-lg p-8 text-center cursor-pointer transition-colors ${
                importFile
                  ? 'border-green-300 bg-green-50 dark:border-green-700 dark:bg-green-900/20'
                  : 'border-slate-300 dark:border-slate-600 hover:border-blue-400 dark:hover:border-blue-500'
              }`}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation() }}
              onDrop={(e) => {
                e.preventDefault()
                e.stopPropagation()
                const file = e.dataTransfer.files[0]
                if (file && file.name.endsWith('.xlsx')) {
                  setImportFile(file)
                } else {
                  addToast({ type: 'warning', message: '请选择 .xlsx 格式的文件' })
                }
              }}
              onClick={() => {
                const input = document.createElement('input')
                input.type = 'file'
                input.accept = '.xlsx'
                input.onchange = (e) => {
                  const file = (e.target as HTMLInputElement).files?.[0]
                  if (file) setImportFile(file)
                }
                input.click()
              }}
            >
              {importFile ? (
                <div className="space-y-2">
                  <CheckCircle className="w-10 h-10 text-green-500 mx-auto" />
                  <p className="text-sm font-medium text-slate-700 dark:text-slate-300">{importFile.name}</p>
                  <p className="text-xs text-slate-500">{(importFile.size / 1024).toFixed(1)} KB</p>
                </div>
              ) : (
                <div className="space-y-2">
                  <Upload className="w-10 h-10 text-slate-400 mx-auto" />
                  <p className="text-sm text-slate-600 dark:text-slate-400">拖拽文件到此处，或点击选择文件</p>
                  <p className="text-xs text-slate-400">支持 .xlsx 格式</p>
                </div>
              )}
            </div>

            {/* 操作按钮 */}
            <div className="flex gap-3 mt-6">
              <button
                onClick={() => handleImport(false)}
                disabled={!importFile || importing}
                className="flex-1 btn-ios-secondary disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {importing ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
                保存
              </button>
              <button
                onClick={() => handleImport(true)}
                disabled={!importFile || importing}
                className="flex-1 btn-ios-primary disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {importing ? <Loader2 className="w-4 h-4 animate-spin" /> : null}
                保存并全部启用
              </button>
            </div>

            <p className="text-xs text-slate-400 dark:text-slate-500 mt-3 text-center">
              「保存」按Excel中状态导入 · 「保存并全部启用」强制启用所有账号
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
