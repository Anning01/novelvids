<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Coins,
  Copy,
  CreditCard,
  Download,
  ExternalLink,
  Eye,
  LoaderCircle,
  Plus,
  QrCode,
  Receipt,
  RefreshCw,
  RotateCcw,
  XCircle,
} from 'lucide-vue-next'
import { tr } from '@/i18n'
import { api } from '@/api'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppDataTableCard from '@/components/AppDataTableCard.vue'
import AppDateRangeFilter from '@/components/AppDateRangeFilter.vue'
import AppModalDialog from '@/components/AppModalDialog.vue'
import AppPageHeader from '@/components/AppPageHeader.vue'
import AppSearchInput from '@/components/AppSearchInput.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppStatRibbon, { type AppStatRibbonItem } from '@/components/AppStatRibbon.vue'
import AppTableSortHeader, { type TableSortOrder } from '@/components/AppTableSortHeader.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { refreshPublicSiteSettings, siteSettings } from '@/features/system/siteSettingsStore'
import { downloadCsv } from '@/shared/csvExport'
import type { DateRangeValue } from '@/shared/dateRange'
import { notice } from '@/shared/notice'
import type { RechargeOrderItem } from '@/types'

const auth = useAuthStore()

const orders = ref<RechargeOrderItem[]>([])
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)
const totalOrders = ref(0)
const selectedStatus = ref('all')
const searchKeyword = ref('')
const dateRange = ref<DateRangeValue>({ startDate: '', endDate: '' })
const sortBy = ref<string | null>(null)
const sortOrder = ref<TableSortOrder>(null)
const syncingOrderNo = ref<string | null>(null)
const copiedKey = ref<string | null>(null)

const summaryData = ref<{
  paid_amount: string | number
  paid_count: number
  pending_count: number
  refunded_count: number
  refunded_amount: string | number
} | null>(null)

// 订单详情抽屉/弹窗
const detailOrder = ref<RechargeOrderItem | null>(null)

// 发起新充值弹窗（供有归属团队的成员/管理员快速充值）
const showRechargeModal = ref(false)
const rechargeAmount = ref('100')
const rechargeChannel = ref<'wxpay' | 'alipay'>('wxpay')
const rechargeNote = ref('')
const creatingRecharge = ref(false)

const onlinePaymentEnabled = computed(() =>
  siteSettings.loaded ? siteSettings.data?.payment_enabled !== false : true,
)
const enabledPaymentChannels = computed<Array<'wxpay' | 'alipay'>>(() => {
  if (!siteSettings.loaded) return ['wxpay']
  const list = (siteSettings.data?.payment_methods || []).filter(
    (m): m is 'wxpay' | 'alipay' => m === 'wxpay' || m === 'alipay',
  )
  return list.length ? list : ['wxpay']
})
const quickAmountPills = computed<string[]>(() => {
  const configured = siteSettings.data?.payment_quick_amounts
  if (Array.isArray(configured) && configured.length > 0) {
    return configured.map(n => String(n))
  }
  return ['20', '50', '100', '300', '500', '1000']
})
const minRechargeAmount = computed(() => Number(siteSettings.data?.payment_min_amount ?? 1) || 1)
const maxRechargeAmount = computed(() => Number(siteSettings.data?.payment_max_amount ?? 50000) || 50000)

function isAlipayMethod(method?: string | null) {
  return String(method || '').replace(/^mapay_/, '').startsWith('alipay')
}

function hasAdjustment(order: RechargeOrderItem) {
  return order.payable_amount != null && Number(order.payable_amount) !== Number(order.amount)
}

function isPageRedirect(order?: Pick<RechargeOrderItem, 'payment_method' | 'code_url'> | null) {
  if (!order) return false
  return ['alipay_page', 'mapay_wxpay_page', 'mapay_alipay_page'].includes(order.payment_method) && Boolean(order.code_url && !order.code_url.includes('mock_'))
}

function formatPaymentMethodLabel(method?: string | null, detailed = false) {
  const m = String(method || 'wechat_native')
  if (m.startsWith('mapay_')) return isAlipayMethod(m) ? tr('码支付 · 支付宝') : tr('码支付 · 微信支付')
  if (m === 'alipay_page') return detailed ? tr('支付宝网页收银台') : tr('支付宝')
  if (m.startsWith('alipay')) return detailed ? tr('支付宝当面付扫码') : tr('支付宝')
  return detailed ? tr('微信支付 Native 扫码') : tr('微信支付')
}

function openNewRechargeModal() {
  if (!onlinePaymentEnabled.value) {
    notice.info(tr('在线充值暂未开放，请联系管理员'))
    return
  }
  if (!enabledPaymentChannels.value.includes(rechargeChannel.value)) {
    rechargeChannel.value = enabledPaymentChannels.value[0] || 'wxpay'
  }
  showRechargeModal.value = true
}

// 待支付订单弹出扫码支付弹窗
const payingOrder = ref<RechargeOrderItem | null>(null)
const qrCodeDataUrl = ref('')
const qrCodeLoading = ref(false)
const remainingSeconds = ref(0)
let pollTimer: ReturnType<typeof setInterval> | null = null
let countdownTimer: ReturnType<typeof setInterval> | null = null
let searchDebounceTimer: ReturnType<typeof setTimeout> | null = null
let lastLoadedQuery = ''

// 超级管理员退款弹窗状态
const refundingOrder = ref<RechargeOrderItem | null>(null)
const refundReason = ref('')
const refundSubmitting = ref(false)
const mapayRefundEnabled = ref(false)

const statusFilterOptions = computed(() => [
  { value: 'all', label: tr('全部订单状态') },
  { value: 'pending', label: tr('待支付') },
  { value: 'paid', label: tr('已支付') },
  { value: 'refunding', label: tr('退款处理中') },
  { value: 'refunded', label: tr('已退款') },
  { value: 'refund_closed', label: tr('退款已关闭') },
  { value: 'expired', label: tr('已过期') },
  { value: 'closed', label: tr('已关闭') },
])

const activeTeamForRecharge = computed(() => {
  if (auth.activeTeamId) {
    const matched = auth.memberships.find(m => m.team_id === auth.activeTeamId)
    if (matched) return matched
  }
  return auth.memberships[0] ?? null
})

function statusMeta(status: string): {
  label: string
  tone: 'success' | 'warning' | 'danger' | 'info' | 'muted' | 'neutral'
  icon: typeof CheckCircle2
} {
  switch (status) {
    case 'paid':
      return { label: tr('已支付'), tone: 'success', icon: CheckCircle2 }
    case 'refunding':
      return { label: tr('退款处理中'), tone: 'warning', icon: Clock }
    case 'refund_closed':
      return { label: tr('退款已关闭'), tone: 'muted', icon: XCircle }
    case 'refunded':
      return { label: tr('已退款'), tone: 'info', icon: RotateCcw }
    case 'pending':
      return { label: tr('待支付'), tone: 'warning', icon: Clock }
    case 'expired':
      return { label: tr('已过期'), tone: 'muted', icon: XCircle }
    case 'closed':
      return { label: tr('已关闭'), tone: 'muted', icon: XCircle }
    case 'failed':
      return { label: tr('支付失败'), tone: 'danger', icon: XCircle }
    default:
      return { label: status, tone: 'neutral', icon: Clock }
  }
}

function formatMoney(amount: number | string | null | undefined) {
  const val = Number(amount ?? 0)
  return Number.isFinite(val) ? val.toFixed(2) : '0.00'
}

function formatUserDisplay(nickname?: string | null, username?: string | null) {
  if (nickname) return nickname
  if (!username) return '-'
  if (username.startsWith('qiling-')) return tr('微信用户')
  return username
}

function formatDate(isoStr?: string | null) {
  if (!isoStr) return '-'
  try {
    const d = new Date(isoStr)
    if (Number.isNaN(d.getTime())) return isoStr
    return d.toLocaleString('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    })
  } catch {
    return isoStr
  }
}

const headerSubtitle = computed(() => {
  if (auth.deploymentRole === 'studio') {
    return tr('管理团队充值订单，查看支付状态并导出凭证。')
  }
  if (auth.isSuperAdmin) {
    return tr('查看全平台充值订单、刷新支付状态并导出对账 CSV。')
  }
  return tr('查看个人发起的充值订单记录、继续待支付扫码与核对到账时间。')
})

const summaryStats = computed<AppStatRibbonItem[]>(() => {
  const paidOrders = orders.value.filter(o => o.status === 'paid')
  const pendingOrders = orders.value.filter(o => o.status === 'pending')
  const refundedOrders = orders.value.filter(o => o.status === 'refunded' || o.status === 'refunding')

  const paidAmt = summaryData.value?.paid_amount
    ?? paidOrders.reduce((acc, item) => acc + Number(item.amount || 0), 0)
  const paidCnt = summaryData.value?.paid_count ?? paidOrders.length
  const pendingCnt = summaryData.value?.pending_count ?? pendingOrders.length
  const refundedCnt = summaryData.value?.refunded_count ?? refundedOrders.length
  const refundedAmt = summaryData.value?.refunded_amount
    ?? refundedOrders.reduce((acc, item) => acc + Number(item.amount || 0), 0)

  return [
    {
      key: 'paid_amount',
      label: tr('累计到账金额'),
      value: `¥ ${formatMoney(paidAmt)}`,
      icon: Coins,
      tone: 'success',
    },
    {
      key: 'paid_count',
      label: tr('已支付订单'),
      value: paidCnt,
      unit: tr('笔'),
      icon: CheckCircle2,
      tone: 'accent',
    },
    {
      key: 'pending_count',
      label: tr('待支付订单'),
      value: pendingCnt,
      unit: tr('笔'),
      hint: pendingCnt > 0 ? tr('有效期见订单详情') : undefined,
      icon: Clock,
      tone: pendingCnt > 0 ? 'warning' : 'neutral',
    },
    {
      key: 'refunded',
      label: tr('退款订单'),
      value: refundedCnt,
      unit: tr('笔'),
      hint: Number(refundedAmt) > 0 ? `¥${formatMoney(refundedAmt)}` : undefined,
      icon: RotateCcw,
      tone: 'info',
    },
  ]
})

const hasActiveFilters = computed(
  () =>
    selectedStatus.value !== 'all'
    || Boolean(searchKeyword.value.trim())
    || Boolean(dateRange.value.startDate || dateRange.value.endDate)
    || Boolean(sortBy.value && sortOrder.value),
)

const displayOrders = computed(() => {
  if (!sortBy.value || !sortOrder.value) return orders.value
  const dir = sortOrder.value === 'asc' ? 1 : -1
  return [...orders.value].sort((a, b) => {
    switch (sortBy.value) {
      case 'out_trade_no':
        return a.out_trade_no.localeCompare(b.out_trade_no) * dir
      case 'team_name':
        return (a.team_name || '').localeCompare(b.team_name || '', 'zh-CN') * dir
      case 'username':
        return formatUserDisplay(a.nickname, a.username).localeCompare(formatUserDisplay(b.nickname, b.username), 'zh-CN') * dir
      case 'amount':
        return (Number(a.amount || 0) - Number(b.amount || 0)) * dir
      case 'status':
        return a.status.localeCompare(b.status) * dir
      case 'created_at':
        return (a.created_at || '').localeCompare(b.created_at || '') * dir
      case 'paid_at':
        return (a.paid_at || '').localeCompare(b.paid_at || '') * dir
      default:
        return 0
    }
  })
})

async function loadOrders() {
  const trimmedSearch = searchKeyword.value.trim()
  const activeStatus = selectedStatus.value !== 'all' && selectedStatus.value !== '' ? selectedStatus.value : undefined
  const hasDates = Boolean(dateRange.value.startDate || dateRange.value.endDate)
  const hasSort = Boolean(sortBy.value && sortOrder.value)
  lastLoadedQuery = `${page.value}|${pageSize.value}|${activeStatus || ''}|${trimmedSearch}|${dateRange.value.startDate}|${dateRange.value.endDate}|${sortBy.value || ''}|${sortOrder.value || ''}`
  loading.value = true
  try {
    const queryPayload: {
      page: number
      page_size: number
      status: string | undefined
      search: string | undefined
      start_date?: string
      end_date?: string
      sort_by?: string
      sort_order?: string
    } = {
      page: page.value,
      page_size: pageSize.value,
      status: activeStatus,
      search: trimmedSearch || undefined,
    }
    if (hasDates) {
      if (dateRange.value.startDate) queryPayload.start_date = dateRange.value.startDate
      if (dateRange.value.endDate) queryPayload.end_date = dateRange.value.endDate
    }
    if (hasSort && sortBy.value && sortOrder.value) {
      queryPayload.sort_by = sortBy.value
      queryPayload.sort_order = sortOrder.value
    }
    const res = await api.rechargeOrders(queryPayload)
    orders.value = res.data?.items ?? []
    totalOrders.value =
      res.data?.pagination?.total
      ?? (res.data as unknown as { total?: number })?.total
      ?? orders.value.length
    if (res.data?.summary) {
      summaryData.value = res.data.summary as typeof summaryData.value
    }
    if (!orders.value.length && page.value > 1) {
      page.value -= 1
      await loadOrders()
    }
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('加载订单失败'))
  } finally {
    loading.value = false
  }
}

watch(searchKeyword, value => {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
  searchDebounceTimer = setTimeout(() => {
    const activeStatus = selectedStatus.value !== 'all' && selectedStatus.value !== '' ? selectedStatus.value : ''
    const nextSig = `1|${pageSize.value}|${activeStatus}|${value.trim()}|${dateRange.value.startDate}|${dateRange.value.endDate}|${sortBy.value || ''}|${sortOrder.value || ''}`
    if (nextSig === lastLoadedQuery) return
    page.value = 1
    void loadOrders()
  }, 320)
})

watch([sortBy, sortOrder], () => {
  page.value = 1
  void loadOrders()
})

watch(
  dateRange,
  () => {
    page.value = 1
    void loadOrders()
  },
  { deep: true },
)

function handleSearch() {
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer)
    searchDebounceTimer = null
  }
  page.value = 1
  void loadOrders()
}

function handleStatusFilter(val: string) {
  if (selectedStatus.value === val) return
  selectedStatus.value = val
  page.value = 1
  void loadOrders()
}

function resetFilters() {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
  selectedStatus.value = 'all'
  searchKeyword.value = ''
  dateRange.value = { startDate: '', endDate: '' }
  sortBy.value = null
  sortOrder.value = null
  page.value = 1
  void loadOrders()
}

function changePage(next: number) {
  page.value = next
  void loadOrders()
}

function changePageSize(size: number) {
  pageSize.value = size
  page.value = 1
  void loadOrders()
}

async function handleCopy(text: string) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = text
    setTimeout(() => {
      if (copiedKey.value === text) copiedKey.value = null
    }, 1800)
  } catch {
    notice.info(text)
  }
}

async function submitNewRecharge() {
  const target = activeTeamForRecharge.value
  if (!target) return
  const amt = Number(rechargeAmount.value)
  if (!Number.isFinite(amt) || amt <= 0) {
    notice.error(tr('请输入有效的充值金额'))
    return
  }
  if (amt < minRechargeAmount.value || amt > maxRechargeAmount.value) {
    notice.error(tr('单笔充值金额须在 ¥{p0} ~ ¥{p1} 之间', { p0: minRechargeAmount.value, p1: maxRechargeAmount.value }))
    return
  }
  creatingRecharge.value = true
  try {
    const res = await api.createRechargeOrder({
      team_id: target.team_id,
      amount: amt,
      ...(rechargeChannel.value === 'alipay' ? { payment_method: 'alipay' as const } : {}),
      note: rechargeNote.value.trim() || undefined,
    })
    showRechargeModal.value = false
    rechargeNote.value = ''
    await loadOrders()
    const createdItem: RechargeOrderItem = {
      ...res.data,
      team_name: target.team_name,
      user_id: auth.user?.id ?? 0,
      username: auth.user?.username ?? '',
      nickname: auth.user?.nickname ?? '',
      note: '',
    }
    if (isPageRedirect(createdItem) && !hasAdjustment(createdItem) && createdItem.code_url) {
      window.open(createdItem.code_url, '_blank', 'noopener,noreferrer')
    }
    await openPayModal(createdItem)
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('创建充值订单失败'))
  } finally {
    creatingRecharge.value = false
  }
}

async function handleSync(order: RechargeOrderItem) {
  syncingOrderNo.value = order.out_trade_no
  try {
    const res = await api.syncRechargeOrder(order.out_trade_no)
    const detail = res.data
    order.status = detail.status
    order.paid_at = detail.paid_at
    order.transaction_id = detail.transaction_id

    if (detail.status === 'paid') {
      notice.success(tr('订单已完成支付，充值成功！'))
      await auth.refreshMe()
    } else if (detail.status === 'expired') {
      notice.info(tr('订单已超时过期'))
    } else if (detail.status === 'closed') {
      notice.info(tr('订单已关闭'))
    } else {
      notice.info(tr('订单状态同步完成：当前为 {p0}', { p0: statusMeta(detail.status).label }))
    }
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('同步订单状态失败'))
  } finally {
    syncingOrderNo.value = null
  }
}

async function openPayModal(order: RechargeOrderItem) {
  payingOrder.value = order
  qrCodeDataUrl.value = ''
  qrCodeLoading.value = true

  if (order.expires_at) {
    const expTime = new Date(order.expires_at).getTime()
    remainingSeconds.value = Math.max(0, Math.floor((expTime - Date.now()) / 1000))
  } else {
    remainingSeconds.value = 900
  }

  if (order.code_url && !isPageRedirect(order)) {
    try {
      const QRCode = (await import('qrcode')).default
      qrCodeDataUrl.value = await QRCode.toDataURL(order.code_url, {
        width: 220,
        margin: 1,
        color: { dark: '#000000', light: '#ffffff' },
      })
    } catch (err) {
      console.error('Failed to generate QR code', err)
    } finally {
      qrCodeLoading.value = false
    }
  } else {
    qrCodeLoading.value = false
  }

  startCountdown()
  startPolling(order.out_trade_no)
}

function closePayModal() {
  payingOrder.value = null
  stopPolling()
  stopCountdown()
}

function startCountdown() {
  stopCountdown()
  countdownTimer = setInterval(() => {
    if (remainingSeconds.value <= 1) {
      remainingSeconds.value = 0
      stopCountdown()
      if (payingOrder.value) {
        payingOrder.value.status = 'expired'
      }
    } else {
      remainingSeconds.value -= 1
    }
  }, 1000)
}

function stopCountdown() {
  if (countdownTimer) {
    clearInterval(countdownTimer)
    countdownTimer = null
  }
}

function startPolling(outTradeNo: string) {
  stopPolling()
  pollTimer = setInterval(async () => {
    try {
      const res = await api.queryRechargeOrder(outTradeNo)
      if (res.data.status === 'paid') {
        stopPolling()
        stopCountdown()
        if (payingOrder.value) {
          payingOrder.value.status = 'paid'
        }
        notice.success(tr('支付成功！充值已到账'))
        await auth.refreshMe()
        await loadOrders()
        setTimeout(() => {
          closePayModal()
        }, 1500)
      } else if (res.data.status === 'expired' || res.data.status === 'closed') {
        stopPolling()
        if (payingOrder.value) {
          payingOrder.value.status = res.data.status
        }
      }
    } catch {
      // transient network error, keep polling
    }
  }, 2000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const formattedCountdown = computed(() => {
  const mins = Math.floor(remainingSeconds.value / 60)
  const secs = remainingSeconds.value % 60
  return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`
})

function openRefundModal(order: RechargeOrderItem) {
  refundingOrder.value = order
  refundReason.value = ''
}

function closeRefundModal() {
  if (refundSubmitting.value) return
  refundingOrder.value = null
  refundReason.value = ''
}

async function submitRefund() {
  if (!refundingOrder.value || refundSubmitting.value) return
  refundSubmitting.value = true
  try {
    const res = await api.refundRechargeOrder(refundingOrder.value.out_trade_no, {
      reason: refundReason.value.trim() || undefined,
    })
    if (res.data.status === 'refunded') {
      notice.success(tr('退款成功，微信款项已原路退回并扣回团队余额'))
    } else {
      notice.info(tr('退款处理中，请同步订单确认结果'))
    }
    refundingOrder.value.status = res.data.status
    refundingOrder.value.refund_id = res.data.refund_id
    refundingOrder.value.refund_reason = res.data.refund_reason
    refundingOrder.value.refunded_at = res.data.refunded_at
    refundingOrder.value = null
    refundReason.value = ''
    await loadOrders()
    await auth.refreshMe()
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('退款失败'))
  } finally {
    refundSubmitting.value = false
  }
}

function exportOrdersCsv() {
  if (!orders.value.length) return
  const headers = [
    tr('商户订单号'),
    tr('微信支付流水号'),
    tr('充值目标团队'),
    ...(auth.isSuperAdmin ? [tr('充值用户')] : []),
    tr('充值金额(元)'),
    tr('支付方式'),
    tr('订单状态'),
    tr('创建时间'),
    tr('支付时间'),
    tr('备注'),
  ]
  const rows = orders.value.map(order => [
    order.out_trade_no,
    order.transaction_id || '',
    order.team_name || '',
    ...(auth.isSuperAdmin ? [formatUserDisplay(order.nickname, order.username)] : []),
    formatMoney(order.amount),
    formatPaymentMethodLabel(order.payment_method),
    statusMeta(order.status).label,
    formatDate(order.created_at),
    formatDate(order.paid_at),
    order.note || '',
  ])
  downloadCsv('recharge-orders.csv', headers, rows)
  notice.success(tr('已导出当前页订单 CSV'))
}

onMounted(() => {
  void refreshPublicSiteSettings()
  void loadOrders()
  if (auth.isSuperAdmin && typeof api.adminSystemSettings === 'function') {
    void api.adminSystemSettings().then(res => {
      mapayRefundEnabled.value = Boolean(res?.data?.mapay_refund_enabled)
    }).catch(() => {})
  }
})

onBeforeUnmount(() => {
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer)
})

onUnmounted(() => {
  stopPolling()
  stopCountdown()
})
</script>

<template>
  <main class="orders-page" role="main">
    <AppPageHeader :title="tr('订单管理')" :subtitle="headerSubtitle">
      <template #actions>
        <AppButton
          v-if="activeTeamForRecharge && onlinePaymentEnabled"
          type="button"
          variant="primary"
          size="sm"
          @click="openNewRechargeModal"
        >
          <Plus :size="15" aria-hidden="true" />
          <span>{{ tr('发起充值') }}</span>
        </AppButton>

        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="!orders.length || loading"
          @click="exportOrdersCsv"
        >
          <Download :size="14" aria-hidden="true" />
          <span>{{ tr('导出 CSV') }}</span>
        </AppButton>

        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :loading="loading"
          @click="loadOrders"
        >
          <RefreshCw :size="14" aria-hidden="true" />
          <span>{{ tr('刷新列表') }}</span>
        </AppButton>
      </template>
    </AppPageHeader>

    <AppStatRibbon
      :items="summaryStats"
      :aria-label="tr('充值订单统计概览')"
      :busy="loading"
      has-cost
    />

    <AppDataTableCard
      :loading="loading && !orders.length"
      :refreshing="loading && orders.length > 0"
      :loading-text="tr('正在加载订单数据…')"
      :empty="!orders.length"
      :empty-icon="Receipt"
      :empty-title="tr('暂无符合条件的充值订单')"
      :empty-description="tr('充值订单支持待支付15分钟自动超时维护')"
      :table-aria-label="tr('充值订单列表')"
      :page="page"
      :page-size="pageSize"
      :total="totalOrders"
      @page-change="changePage"
      @size-change="changePageSize"
    >
      <template #toolbar>
        <div class="toolbar-left">
          <form class="orders-search-form" @submit.prevent="handleSearch">
            <AppSearchInput
              v-model="searchKeyword"
              density="compact"
              class="orders-search-box"
              input-class="orders-search-input"
              :aria-label="tr('搜索订单')"
              :placeholder="auth.isSuperAdmin ? tr('搜索订单号 / 流水号 / 团队 / 用户…') : tr('搜索订单号 / 备注…')"
            />
          </form>

          <AppSelect
            :model-value="selectedStatus"
            density="compact"
            :options="statusFilterOptions"
            :ariaLabel="tr('订单状态筛选')"
            @update:model-value="handleStatusFilter"
          />
          <AppDateRangeFilter
            v-model="dateRange"
            density="compact"
            :label="tr('创建')"
            :aria-label="tr('按创建时间筛选')"
          />
          <AppButton
            v-if="hasActiveFilters"
            type="button"
            variant="ghost"
            size="sm"
            class="toolbar-reset-btn"
            @click="resetFilters"
          >
            <RotateCcw :size="13" aria-hidden="true" />
            {{ tr('重置') }}
          </AppButton>
        </div>
      </template>

      <template v-if="hasActiveFilters" #emptyActions>
        <AppButton type="button" variant="secondary" size="sm" @click="resetFilters">
          {{ tr('清空筛选条件') }}
        </AppButton>
      </template>

      <table class="app-data-table orders-table">
        <thead>
          <tr>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="out_trade_no" :label="tr('商户订单号')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="team_name" :label="tr('充值目标团队')" />
            </th>
            <th v-if="auth.isSuperAdmin" scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="username" :label="tr('充值用户')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="amount" :label="tr('充值金额')" />
            </th>
            <th scope="col">{{ tr('支付方式') }}</th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="status" :label="tr('订单状态')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="created_at" :label="tr('创建时间')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="paid_at" :label="tr('支付时间')" />
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="order in displayOrders" :key="order.id" class="orders-table-row">
            <td class="col-orderno">
              <div class="order-no-cell">
                <span class="order-no-text" :title="order.out_trade_no">{{ order.out_trade_no }}</span>
                <button
                  type="button"
                  class="copy-btn"
                  :aria-label="tr('复制订单号')"
                  :title="tr('复制订单号')"
                  @click="handleCopy(order.out_trade_no)"
                >
                  <Check v-if="copiedKey === order.out_trade_no" :size="12" class="is-copied" />
                  <Copy v-else :size="12" />
                </button>
              </div>
              <div v-if="order.transaction_id" class="order-txn-sub">
                {{ tr('流水：') }}{{ order.transaction_id }}
              </div>
              <div v-if="order.note" class="order-note-text" :title="order.note">{{ order.note }}</div>
            </td>

            <td>
              <span class="team-name">{{ order.team_name || '-' }}</span>
            </td>

            <td v-if="auth.isSuperAdmin">
              <span class="user-nickname">{{ formatUserDisplay(order.nickname, order.username) }}</span>
            </td>

            <td class="is-numeric">
              <span class="amount-val">¥ {{ formatMoney(order.amount) }}</span>
              <div v-if="hasAdjustment(order)" class="pay-meta-text">{{ tr('实需金额') }} ¥ {{ formatMoney(order.payable_amount) }}</div>
            </td>

            <td>
              <AppBadge :tone="isAlipayMethod(order.payment_method) ? 'info' : 'neutral'">
                {{ formatPaymentMethodLabel(order.payment_method) }}
              </AppBadge>
            </td>

            <td>
              <AppBadge class="status-badge" :tone="statusMeta(order.status).tone">{{ statusMeta(order.status).label }}</AppBadge>
            </td>

            <td class="col-time">{{ formatDate(order.created_at) }}</td>
            <td class="col-time">{{ formatDate(order.paid_at) }}</td>

            <td class="col-actions">
              <div class="app-table-actions">
                <AppButton
                  v-if="order.status === 'pending' && order.code_url"
                  variant="primary"
                  size="sm"
                  class="pay-btn"
                  @click="openPayModal(order)"
                >
                  <QrCode :size="13" aria-hidden="true" />
                  <span>{{ tr('去支付') }}</span>
                </AppButton>

                <AppButton
                  variant="ghost"
                  size="sm"
                  class="detail-btn"
                  @click="detailOrder = order"
                >
                  <Eye :size="13" aria-hidden="true" />
                  <span>{{ tr('详情') }}</span>
                </AppButton>

                <AppButton
                  variant="ghost"
                  size="sm"
                  class="sync-btn"
                  :loading="syncingOrderNo === order.out_trade_no"
                  :title="tr('刷新支付状态')"
                  @click="handleSync(order)"
                >
                  <RefreshCw :size="13" aria-hidden="true" />
                  <span>{{ tr('同步') }}</span>
                </AppButton>

                <AppButton
                  v-if="auth.isSuperAdmin && (!order.payment_method.startsWith('mapay_') || mapayRefundEnabled) && ['paid', 'refunding'].includes(order.status)"
                  variant="ghost"
                  size="sm"
                  class="refund-btn"
                  :title="tr('微信原路退回并扣回团队余额')"
                  @click="openRefundModal(order)"
                >
                  <RotateCcw :size="13" aria-hidden="true" />
                  <span>{{ tr('退款') }}</span>
                </AppButton>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </AppDataTableCard>

    <!-- 1. 发起充值弹窗 -->
    <AppModalDialog
      :open="showRechargeModal"
      :title="tr('团队账户充值')"
      :subtitle="activeTeamForRecharge ? tr('充值目标团队：{p0}', { p0: activeTeamForRecharge.team_name }) : ''"
      :icon="CreditCard"
      width="sm"
      as-form
      :busy="creatingRecharge"
      @close="showRechargeModal = false"
      @submit="submitNewRecharge"
    >
      <div v-if="enabledPaymentChannels.length > 1" class="payment-channel-pills" role="radiogroup" :aria-label="tr('选择支付方式')">
        <button
          v-if="enabledPaymentChannels.includes('wxpay')"
          type="button"
          class="channel-pill"
          :class="{ 'is-active': rechargeChannel === 'wxpay' }"
          @click="rechargeChannel = 'wxpay'"
        >
          {{ tr('微信支付') }}
        </button>
        <button
          v-if="enabledPaymentChannels.includes('alipay')"
          type="button"
          class="channel-pill is-alipay"
          :class="{ 'is-active': rechargeChannel === 'alipay' }"
          @click="rechargeChannel = 'alipay'"
        >
          {{ tr('支付宝') }}
        </button>
      </div>

      <div class="preset-pills">
        <button
          v-for="preset in quickAmountPills"
          :key="preset"
          type="button"
          class="preset-pill"
          :class="{ 'is-active': rechargeAmount === preset }"
          @click="rechargeAmount = preset"
        >
          ¥{{ preset }}
        </button>
      </div>

      <label class="app-modal-field">
        <span>{{ tr('充值金额（元）') }}</span>
        <input
          v-model="rechargeAmount"
          type="number"
          :min="minRechargeAmount"
          :max="maxRechargeAmount"
          step="0.01"
          required
          :placeholder="tr('请输入充值金额')"
        />
      </label>

      <label class="app-modal-field">
        <span>{{ tr('订单备注（可选）') }}</span>
        <input
          v-model="rechargeNote"
          type="text"
          maxlength="120"
          :placeholder="tr('如：短剧项目预算充值')"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="creatingRecharge" @click="showRechargeModal = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="creatingRecharge">
          <QrCode :size="14" aria-hidden="true" />
          {{ rechargeChannel === 'alipay' ? tr('发起支付宝充值') : tr('生成微信支付二维码') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 2. 订单详情弹窗 -->
    <AppModalDialog
      :open="Boolean(detailOrder)"
      :title="tr('充值订单详情')"
      :subtitle="detailOrder ? detailOrder.out_trade_no : ''"
      :icon="Receipt"
      width="md"
      @close="detailOrder = null"
    >
      <template v-if="detailOrder">
        <div class="detail-amount-hero">
          <div>
            <span class="detail-hero-label">{{ tr('订单金额') }}</span>
            <strong class="detail-hero-value">¥ {{ formatMoney(detailOrder.amount) }}</strong>
          </div>
          <AppBadge :tone="statusMeta(detailOrder.status).tone">
            {{ statusMeta(detailOrder.status).label }}
          </AppBadge>
        </div>

        <dl class="detail-grid">
          <div v-if="hasAdjustment(detailOrder)" class="detail-row">
            <dt>{{ tr('实需金额') }}</dt>
            <dd>¥ {{ formatMoney(detailOrder.payable_amount) }}</dd>
          </div>
          <div class="detail-row">
            <dt>{{ tr('商户订单号') }}</dt>
            <dd class="font-mono">
              <span>{{ detailOrder.out_trade_no }}</span>
              <button type="button" class="copy-btn" @click="handleCopy(detailOrder.out_trade_no)">
                <Check v-if="copiedKey === detailOrder.out_trade_no" :size="12" class="is-copied" />
                <Copy v-else :size="12" />
              </button>
            </dd>
          </div>

          <div class="detail-row">
            <dt>{{ tr('支付平台流水号') }}</dt>
            <dd class="font-mono">
              <span>{{ detailOrder.transaction_id || '—' }}</span>
              <button
                v-if="detailOrder.transaction_id"
                type="button"
                class="copy-btn"
                @click="handleCopy(detailOrder.transaction_id!)"
              >
                <Check v-if="copiedKey === detailOrder.transaction_id" :size="12" class="is-copied" />
                <Copy v-else :size="12" />
              </button>
            </dd>
          </div>

          <div class="detail-row">
            <dt>{{ tr('充值目标团队') }}</dt>
            <dd>{{ detailOrder.team_name || `ID #${detailOrder.team_id}` }}</dd>
          </div>

          <div v-if="auth.isSuperAdmin || detailOrder.nickname || detailOrder.username" class="detail-row">
            <dt>{{ tr('发起用户') }}</dt>
            <dd>{{ formatUserDisplay(detailOrder.nickname, detailOrder.username) }}</dd>
          </div>

          <div class="detail-row">
            <dt>{{ tr('支付渠道') }}</dt>
            <dd>{{ formatPaymentMethodLabel(detailOrder.payment_method, true) }}</dd>
          </div>

          <div class="detail-row">
            <dt>{{ tr('创建时间') }}</dt>
            <dd>{{ formatDate(detailOrder.created_at) }}</dd>
          </div>

          <div class="detail-row">
            <dt>{{ tr('支付完成时间') }}</dt>
            <dd>{{ formatDate(detailOrder.paid_at) }}</dd>
          </div>

          <div v-if="detailOrder.expires_at" class="detail-row">
            <dt>{{ tr('超时截止时间') }}</dt>
            <dd>{{ formatDate(detailOrder.expires_at) }}</dd>
          </div>

          <div v-if="detailOrder.note" class="detail-row">
            <dt>{{ tr('订单备注') }}</dt>
            <dd>{{ detailOrder.note }}</dd>
          </div>

          <template v-if="detailOrder.refund_id || detailOrder.refunded_at || detailOrder.refund_reason">
            <div class="detail-row">
              <dt>{{ tr('退款单号') }}</dt>
              <dd class="font-mono">{{ detailOrder.refund_id || '—' }}</dd>
            </div>
            <div class="detail-row">
              <dt>{{ tr('退款时间') }}</dt>
              <dd>{{ formatDate(detailOrder.refunded_at) }}</dd>
            </div>
            <div class="detail-row">
              <dt>{{ tr('退款原因') }}</dt>
              <dd>{{ detailOrder.refund_reason || '—' }}</dd>
            </div>
          </template>
        </dl>
      </template>

      <template #footer>
        <AppButton
          v-if="detailOrder"
          type="button"
          variant="ghost"
          size="sm"
          :loading="syncingOrderNo === detailOrder.out_trade_no"
          @click="handleSync(detailOrder)"
        >
          <RefreshCw :size="13" aria-hidden="true" />
          {{ tr('刷新支付状态') }}
        </AppButton>
        <AppButton type="button" variant="secondary" size="sm" @click="detailOrder = null">
          {{ tr('关闭') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 3. 继续扫码付款弹窗 -->
    <AppModalDialog
      :open="Boolean(payingOrder)"
      :title="isAlipayMethod(payingOrder?.payment_method) ? tr('支付宝支付') : tr('微信扫码支付')"
      :icon="CreditCard"
      width="sm"
      @close="closePayModal"
    >
      <template v-if="payingOrder">
        <div class="pay-info-summary">
          <span class="pay-amount-display">{{ tr('实需金额') }} ¥ {{ formatMoney(payingOrder.payable_amount ?? payingOrder.amount) }}</span>
          <strong v-if="hasAdjustment(payingOrder) && payingOrder.status === 'pending' && remainingSeconds > 0">
            {{ tr('请按实需金额付款，到账 ¥{p0}。', { p0: formatMoney(payingOrder.amount) }) }}
          </strong>
          <span class="pay-meta-text">{{ tr('订单号：{p0}', { p0: payingOrder.out_trade_no }) }}</span>
          <span v-if="payingOrder.team_name" class="pay-meta-text">
            {{ tr('充值目标：{p0}', { p0: payingOrder.team_name }) }}
          </span>
        </div>

        <div v-if="payingOrder.status === 'paid'" class="pay-state-box is-success">
          <CheckCircle2 :size="48" class="state-icon" />
          <h4>{{ tr('支付成功！') }}</h4>
          <p>{{ tr('团队余额已更新，正在关闭窗口…') }}</p>
        </div>

        <div v-else-if="payingOrder.status === 'expired' || remainingSeconds === 0" class="pay-state-box is-expired">
          <XCircle :size="48" class="state-icon" />
          <h4>{{ tr('订单已超时过期') }}</h4>
          <p>{{ tr('请重新发起充值。') }}</p>
        </div>

        <div v-else class="qrcode-wrapper">
          <template v-if="isPageRedirect(payingOrder)">
            <div class="alipay-redirect-box">
              <p>{{ tr('请在收银台完成付款') }}</p>
              <a
                v-if="payingOrder?.code_url"
                :href="payingOrder.code_url"
                target="_blank"
                rel="noopener noreferrer"
                class="alipay-open-link"
              >
                <ExternalLink :size="14" aria-hidden="true" />
                {{ payingOrder.payment_method === 'alipay_page' ? tr('前往支付宝收银台支付') : tr('前往码支付收银台') }}
              </a>
            </div>
          </template>
          <template v-else>
            <div v-if="qrCodeLoading" class="qrcode-loading">
              <LoaderCircle class="is-spinning" :size="28" aria-hidden="true" />
              <span>{{ tr('正在加载二维码…') }}</span>
            </div>
            <img v-else-if="qrCodeDataUrl" :src="qrCodeDataUrl" :alt="tr('支付二维码')" class="qrcode-img" />
            <div v-else class="qrcode-fail">
              <p>{{ tr('未获取到二维码，请点击同步或重新下单') }}</p>
            </div>
          </template>

          <div class="qrcode-instructions">
            <p v-if="!isPageRedirect(payingOrder)" class="qrcode-tip">
              <QrCode :size="15" aria-hidden="true" />
              {{ isAlipayMethod(payingOrder?.payment_method) ? tr('请使用支付宝完成支付') : tr('请使用手机微信扫一扫完成支付') }}
            </p>
            <p class="qrcode-subtip">{{ tr('支付成功后自动到账，请勿关闭页面') }}</p>
            <div class="countdown-badge" :class="{ 'is-expiring': remainingSeconds < 180 }">
              <Clock :size="13" aria-hidden="true" />
              <span>{{ tr('订单有效期剩余：{p0}', { p0: formattedCountdown }) }}</span>
            </div>
          </div>
        </div>
      </template>

      <template #footer>
        <AppButton variant="secondary" size="sm" @click="closePayModal">
          {{ tr('关闭') }}
        </AppButton>
        <AppButton
          v-if="payingOrder && payingOrder.status === 'pending' && remainingSeconds > 0"
          variant="ghost"
          size="sm"
          :loading="syncingOrderNo === payingOrder.out_trade_no"
          @click="handleSync(payingOrder)"
        >
          {{ tr('主动查询支付结果') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 4. 超管退款确认弹窗 -->
    <AppModalDialog
      :open="Boolean(refundingOrder)"
      :title="tr('充值订单退款')"
      :icon="RotateCcw"
      tone="danger"
      width="md"
      :busy="refundSubmitting"
      class="refund-modal-card"
      @close="closeRefundModal"
    >
      <template v-if="refundingOrder">
        <div class="refund-warning-box">
          <AlertTriangle :size="18" class="refund-warning-icon" aria-hidden="true" />
          <div class="refund-warning-content">
            <strong>{{ tr('退款扣回说明') }}</strong>
            <p>
              {{
                tr(
                  '确认后将向微信发起原路退款，并自动从「{p0}」扣回充值金额 ¥{p1}。若该团队当前可用余额不足以扣回，系统将拒绝退款。',
                  { p0: refundingOrder.team_name, p1: formatMoney(refundingOrder.amount) },
                )
              }}
            </p>
          </div>
        </div>

        <dl class="detail-grid">
          <div class="detail-row">
            <dt>{{ tr('商户订单号') }}</dt>
            <dd class="font-mono">{{ refundingOrder.out_trade_no }}</dd>
          </div>
          <div class="detail-row">
            <dt>{{ tr('充值目标团队') }}</dt>
            <dd>{{ refundingOrder.team_name }}</dd>
          </div>
          <div class="detail-row">
            <dt>{{ tr('充值金额') }}</dt>
            <dd class="amount-val">¥ {{ formatMoney(refundingOrder.amount) }}</dd>
          </div>
          <div v-if="refundingOrder.nickname || refundingOrder.username" class="detail-row">
            <dt>{{ tr('充值用户') }}</dt>
            <dd>{{ formatUserDisplay(refundingOrder.nickname, refundingOrder.username) }}</dd>
          </div>
        </dl>

        <label class="app-modal-field">
          <span>{{ tr('退款原因（可选）') }}</span>
          <input
            id="refund-reason-input"
            v-model="refundReason"
            type="text"
            class="refund-reason-input"
            maxlength="200"
            :placeholder="tr('如：用户协商退款 / 误操作充值')"
          />
        </label>
      </template>

      <template #footer>
        <AppButton variant="secondary" size="sm" :disabled="refundSubmitting" @click="closeRefundModal">
          {{ tr('取消') }}
        </AppButton>
        <AppButton variant="danger" size="sm" :loading="refundSubmitting" @click="submitRefund">
          {{ tr('确认退款并扣款') }}
        </AppButton>
      </template>
    </AppModalDialog>
  </main>
</template>

<style scoped>
.orders-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.orders-page :deep(.app-page-header) {
  margin-bottom: 0;
}

.toolbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.toolbar-reset-btn {
  height: 34px;
  padding: 0 10px;
}

.orders-search-form {
  display: flex;
  align-items: center;
  flex: 0 1 280px;
  min-width: 220px;
  max-width: 300px;
}

.orders-search-box {
  flex: 1 1 auto;
}

.order-no-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.order-no-text,
.font-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
}

.order-txn-sub {
  margin-top: 2px;
  color: var(--app-text-muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
}

.order-note-text {
  margin-top: 2px;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.copy-btn {
  display: inline-grid;
  width: 22px;
  height: 22px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-muted);
  background: transparent;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}

.copy-btn:hover {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.copy-btn .is-copied {
  color: var(--creation-success, #059669);
}

.team-name {
  font-weight: 580;
}

.amount-val {
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.col-time {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.refund-btn {
  color: #dc2626;
}

.refund-btn:hover:not(:disabled) {
  color: #b91c1c;
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
}

.preset-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-pill {
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 12.5px;
  font-weight: 620;
  cursor: pointer;
  transition: all 140ms ease;
}

.preset-pill:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
}

.preset-pill.is-active {
  color: var(--app-accent);
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.detail-amount-hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 13px 16px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: color-mix(in srgb, var(--app-surface-muted) 65%, var(--app-surface));
}

.detail-hero-label {
  display: block;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.detail-hero-value {
  display: block;
  margin-top: 2px;
  color: var(--app-text);
  font-size: 22px;
  font-weight: 740;
  font-variant-numeric: tabular-nums;
}

.detail-grid {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface);
}

.detail-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
}

.detail-row dt {
  color: var(--app-text-secondary);
  flex-shrink: 0;
}

.detail-row dd {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--app-text);
  text-align: right;
  word-break: break-all;
}

.payment-channel-pills {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.channel-pill {
  height: 36px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font: inherit;
  font-size: 13px;
  font-weight: 620;
  cursor: pointer;
  transition: all 0.15s ease;
}

.channel-pill.is-active {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
  color: var(--app-accent);
}

.channel-pill.is-alipay.is-active {
  border-color: #1677ff;
  background: color-mix(in srgb, #1677ff 12%, var(--app-surface));
  color: #1677ff;
}

.alipay-redirect-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 18px 14px;
  border: 1px dashed var(--app-border);
  border-radius: 12px;
  background: var(--app-surface);
  text-align: center;
}

.alipay-redirect-box p {
  margin: 0;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.alipay-open-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 16px;
  border-radius: 9px;
  background: #1677ff;
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
}

.alipay-open-link:hover {
  background: #0958d9;
}

.pay-info-summary {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 12px;
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.pay-amount-display {
  color: var(--app-text);
  font-size: 24px;
  font-weight: 760;
  font-variant-numeric: tabular-nums;
}

.pay-meta-text {
  color: var(--app-text-secondary);
  font-size: 12px;
}

.pay-state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 24px 12px;
  text-align: center;
}

.pay-state-box.is-success .state-icon {
  color: var(--creation-success, #059669);
}

.pay-state-box.is-expired .state-icon {
  color: var(--app-text-muted);
}

.pay-state-box h4 {
  margin: 0;
  font-size: 16px;
}

.pay-state-box p {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
}

.qrcode-wrapper {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
}

.qrcode-img {
  width: 210px;
  height: 210px;
  padding: 10px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: #fff;
}

.qrcode-loading,
.qrcode-fail {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 210px;
  height: 210px;
  border: 1px dashed var(--app-border);
  border-radius: 12px;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  text-align: center;
}

.qrcode-instructions {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.qrcode-tip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--app-text);
  font-size: 13px;
  font-weight: 620;
}

.qrcode-subtip {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 12px;
}

.countdown-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 12px;
  font-weight: 620;
  font-variant-numeric: tabular-nums;
}

.countdown-badge.is-expiring {
  color: #dc2626;
  background: color-mix(in srgb, #ef4444 14%, var(--app-surface));
}

.refund-warning-box {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  border: 1px solid color-mix(in srgb, #ef4444 32%, var(--app-border));
  border-radius: 11px;
  color: var(--app-text);
  background: color-mix(in srgb, #ef4444 9%, var(--app-surface));
  font-size: 12.5px;
  line-height: 1.5;
}

.refund-warning-icon {
  flex-shrink: 0;
  margin-top: 2px;
  color: #dc2626;
}

.refund-warning-content strong {
  display: block;
  margin-bottom: 2px;
  color: #dc2626;
}

.refund-warning-content p {
  margin: 0;
  color: var(--app-text-secondary);
}

.is-spinning {
  animation: orders-spin 900ms linear infinite;
}

@keyframes orders-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .orders-page {
    padding: 18px 16px 40px;
  }

  .orders-search-form {
    width: 100%;
    max-width: none;
    margin-left: 0;
  }
}
</style>
