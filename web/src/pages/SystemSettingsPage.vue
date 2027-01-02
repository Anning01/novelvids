<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  ArrowUpCircle,
  Check,
  CheckCircle2,
  Copy,
  CreditCard,
  Database,
  ExternalLink,
  FileText,
  GitBranch,
  Globe,
  HardDrive,
  Mail,
  PackageCheck,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  ShieldCheck,
  Trash2,
  Upload,
} from 'lucide-vue-next'
import { ElDatePicker } from 'element-plus'
import '@/components/datePicker.css'
import AppButton from '@/components/AppButton.vue'
import AppSecretField from '@/components/AppSecretField.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppSwitch from '@/components/AppSwitch.vue'
import { api, API_BASE } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { refreshPublicSiteSettings } from '@/features/system/siteSettingsStore'
import { locale, tr, setLocale } from '@/i18n'
import { notice } from '@/shared/notice'
import { isNewerReleaseVersion } from '@/shared/releaseVersion'
import type { EmailTemplateItem, LoginAgreementDoc, StudioReleaseStatus } from '@/types'

type SettingsTabKey = 'general' | 'agreements' | 'auth' | 'email' | 'payment' | 'storage' | 'version'

const tabs: Array<{ key: SettingsTabKey; label: string; icon: typeof Globe }> = [
  { key: 'general', get label() { return tr('通用设置') }, icon: Globe },
  { key: 'agreements', get label() { return tr('登录条款') }, icon: FileText },
  { key: 'auth', get label() { return tr('注册与认证') }, icon: ShieldCheck },
  { key: 'email', get label() { return tr('邮件配置') }, icon: Mail },
  { key: 'payment', get label() { return tr('支付配置') }, icon: CreditCard },
  { key: 'storage', get label() { return tr('存储配置') }, icon: HardDrive },
  { key: 'version', get label() { return tr('版本与更新') }, icon: PackageCheck },
]

const validTabKeys = new Set<SettingsTabKey>(['general', 'agreements', 'auth', 'email', 'payment', 'storage', 'version'])
function resolveInitialTab(): SettingsTabKey {
  if (typeof window === 'undefined') return 'general'
  const hash = window.location.hash || ''
  const qIdx = hash.indexOf('?')
  if (qIdx >= 0) {
    const tabParam = new URLSearchParams(hash.slice(qIdx + 1)).get('tab') as SettingsTabKey | null
    if (tabParam && validTabKeys.has(tabParam)) return tabParam
  }
  return 'general'
}
const activeTab = ref<SettingsTabKey>(resolveInitialTab())
const auth = useAuthStore()
const loading = ref(true)
const saving = ref(false)
const secretConfigured = ref<Record<string, boolean>>({})
const clearedSecrets = ref<Set<string>>(new Set())

const form = ref({
  // 1. General
  site_name: '猫影短剧',
  site_short_name: '猫影',
  site_subtitle: 'NOVEL STUDIO',
  page_title: '猫影短剧 | AI 短剧创作工作台',
  site_url: 'http://localhost:3000',
  api_endpoint: 'http://localhost:9000',
  site_logo: '',
  prompt_language: 'zh',
  contact_info: '客服 QQ：864399407',
  doc_url: '',
  icp_beian: '',

  // 2. Agreements
  login_agreement_enabled: false,
  login_agreement_mode: 'checkbox',
  login_agreement_updated_at: '',
  login_agreements: [] as LoginAgreementDoc[],

  // 3. Auth & OAuth
  registration_enabled: true,
  email_verify_enabled: false,
  password_reset_enabled: false,
  turnstile_enabled: false,
  turnstile_site_key: '',
  turnstile_secret_key: '',
  email_suffix_whitelist: [] as string[],

  wechat_login_enabled: false,
  wechat_login_mode: 'mp',
  wechat_app_id: '',
  wechat_app_secret: '',
  wechat_mp_token: '',
  wechat_mp_aes_key: '',
  wechat_redirect_url: '',

  linuxdo_oauth_enabled: false,
  linuxdo_client_id: '',
  linuxdo_client_secret: '',
  linuxdo_redirect_url: '',

  github_oauth_enabled: false,
  github_client_id: '',
  github_client_secret: '',
  github_redirect_url: '',

  google_oauth_enabled: false,
  google_client_id: '',
  google_client_secret: '',
  google_redirect_url: '',

  // 4. SMTP
  smtp_host: '',
  smtp_port: 465,
  smtp_encryption: 'ssl',
  smtp_username: '',
  smtp_password: '',
  smtp_from_name: '猫影短剧',
  smtp_from_email: '',

  // 5. Payment
  payment_enabled: true,
  payment_min_amount: 1,
  payment_max_amount: 50000,
  payment_quick_amounts: [10, 50, 100, 300, 500, 1000] as number[],
  payment_order_timeout_minutes: 15,

  wxpay_enabled: true,
  wxpay_mode: 'native',
  wxpay_app_id: '',
  wxpay_mch_id: '',
  wxpay_api_v3_key: '',
  wxpay_serial_no: '',
  wxpay_private_key: '',
  wxpay_public_key: '',
  wxpay_public_key_id: '',
  wxpay_notify_url: '',

  mapay_wxpay_enabled: false,
  mapay_alipay_enabled: false,
  mapay_api_base: 'https://pay.mapay.cn/xpay/epay',
  mapay_payment_mode: 'mapi',
  mapay_pid: '',
  mapay_key: '',
  mapay_notify_url: '',
  mapay_return_url: '',
  mapay_wxpay_cid: '',
  mapay_alipay_cid: '',
  mapay_refund_enabled: false,
  alipay_enabled: false,
  alipay_mode: 'precreate',
  alipay_app_id: '',
  alipay_private_key: '',
  alipay_public_key: '',
  alipay_gateway: 'https://openapi.alipay.com/gateway.do',
  alipay_notify_url: '',
  alipay_return_url: '',

  // 6. Storage
  storage_driver: 'local' as 'local' | 'aliyun_oss' | 's3' | 'hybrid',
  media_direct_redirect_enabled: true,
  oss_endpoint: 'https://oss-cn-guangzhou.aliyuncs.com',
  oss_internal_endpoint: '',
  oss_bucket: '',
  oss_region: 'cn-guangzhou',
  oss_access_key_id: '',
  oss_access_key_secret: '',
  oss_public_base_url: '',
  oss_private_read: false,
  oss_cdn_auth_enabled: false,
  oss_cdn_auth_key: '',
  oss_cdn_auth_ttl_seconds: 14400,
  oss_prefix: 'media/',
  oss_temp_expire_days: 2,

  s3_endpoint: '',
  s3_region: 'auto',
  s3_bucket: '',
  s3_access_key_id: '',
  s3_secret_access_key: '',
  s3_public_base_url: '',
  s3_prefix: 'outputs/',
  s3_force_path_style: false,
  hybrid_large_threshold_mb: 10,

  // 7. Version & Team Model Policy
  release_banner_enabled: false,
  team_model_config_enabled: true,
})

const whitelistInput = ref('')
const quickAmountsText = ref('10, 50, 100, 300, 500, 1000')
const copiedKey = ref('')

// Email Template Studio state
const emailTemplates = ref<EmailTemplateItem[]>([])
const selectedEmailEvent = ref('verify_code')
const templateSubject = ref('')
const templateHtml = ref('')
const previewSubject = ref('')
const previewHtml = ref('')
const savingTemplate = ref(false)
const restoringTemplate = ref(false)
const testingSmtp = ref(false)
const sendingTestMail = ref(false)
const testRecipientEmail = ref('')

// Storage Test state
const testingOss = ref(false)
const testingS3 = ref(false)

// Release & Version state
const releaseStatusData = ref<StudioReleaseStatus | null>(null)
const checkingRelease = ref(false)
const upgradingRelease = ref(false)
const releaseCheckedAtText = ref('')

const releaseHasUpdate = computed(() => {
  const info = releaseStatusData.value
  if (!info || !info.latest) return false
  if (info.has_update === false) return false
  return isNewerReleaseVersion(info.latest.version, info.installed)
})

const canOnlineUpgrade = computed(() =>
  Boolean(
    releaseHasUpdate.value
    && releaseStatusData.value?.latest?.online
    && releaseStatusData.value?.updater
    && releaseStatusData.value.updater.phase !== 'recovery_needed',
  ),
)

const currentTemplate = computed(() =>
  emailTemplates.value.find(item => item.event === selectedEmailEvent.value) ?? emailTemplates.value[0] ?? null,
)

const r2DevDomainWarning = computed(() =>
  (form.value.storage_driver === 's3' || form.value.storage_driver === 'hybrid')
  && form.value.s3_public_base_url.toLowerCase().includes('.r2.dev'),
)

async function revealSecret(field: string): Promise<string> {
  const { data } = await api.revealAdminSystemSecret(field)
  return data.value || ''
}

function applyAdminResponse(data: Record<string, unknown>) {
  const configuredMap: Record<string, boolean> = {}
  const nextForm = { ...form.value } as Record<string, unknown>
  for (const [k, v] of Object.entries(data)) {
    if (k.endsWith('_configured')) {
      configuredMap[k.slice(0, -'_configured'.length)] = Boolean(v)
      continue
    }
    if (k in nextForm && v !== undefined && v !== null) {
      nextForm[k] = v
    }
  }
  form.value = nextForm as typeof form.value
  secretConfigured.value = configuredMap
  clearedSecrets.value = new Set()
  quickAmountsText.value = (form.value.payment_quick_amounts || [10, 50, 100, 300, 500, 1000]).join(', ')
}

function syncSelectedTemplateFields() {
  const tpl = currentTemplate.value
  if (!tpl) return
  templateSubject.value = tpl.subject
  templateHtml.value = tpl.html
  previewSubject.value = tpl.preview.subject
  previewHtml.value = tpl.preview.html
}

watch(selectedEmailEvent, () => {
  syncSelectedTemplateFields()
})

async function loadAll() {
  loading.value = true
  try {
    const [settingsRes, tplRes, relRes] = await Promise.all([
      api.adminSystemSettings(),
      api.emailTemplates(),
      typeof api.releaseStatus === 'function' ? api.releaseStatus(false).catch(() => null) : Promise.resolve(null),
    ])
    applyAdminResponse(settingsRes.data)
    emailTemplates.value = tplRes.data.items || []
    if (relRes?.data) {
      releaseStatusData.value = relRes.data
    }
    syncSelectedTemplateFields()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('系统设置加载失败'))
  } finally {
    loading.value = false
  }
}

async function handleCheckRelease(manual = true) {
  if (checkingRelease.value) return
  checkingRelease.value = true
  try {
    const { data } = await api.releaseStatus(true)
    releaseStatusData.value = data
    releaseCheckedAtText.value = new Date().toLocaleTimeString()
    if (manual) {
      if (releaseHasUpdate.value && data.latest?.version) {
        notice.info(tr('发现新版本 v{p0}', { p0: data.latest.version }))
      } else {
        notice.success(tr('当前已是最新版本 v{p0}', { p0: data.installed }))
      }
    }
  } catch (error) {
    if (manual) {
      notice.error(error instanceof Error ? error.message : tr('检查更新失败'))
    }
  } finally {
    checkingRelease.value = false
  }
}

async function handleTriggerUpgrade() {
  const targetVer = releaseStatusData.value?.latest?.version
  if (!targetVer || upgradingRelease.value) return
  upgradingRelease.value = true
  try {
    const { data } = await api.triggerReleaseUpgrade(targetVer)
    if (releaseStatusData.value) {
      releaseStatusData.value = { ...releaseStatusData.value, updater: data }
    }
    notice.success(tr('已发起工作台在线升级，请留意升级进度'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('发起在线升级失败'))
  } finally {
    upgradingRelease.value = false
  }
}

async function saveSettings() {
  if (saving.value) return
  if (r2DevDomainWarning.value) {
    notice.error(tr('R2 默认 *.r2.dev 域名在国内无法直连，请更换为自定义 CDN 域名后再保存'))
    return
  }
  saving.value = true
  try {
    const parsedAmounts = quickAmountsText.value
      .split(/[,，\s]+/)
      .map(item => Number(item.trim()))
      .filter(num => Number.isFinite(num) && num > 0)
    if (parsedAmounts.length) {
      form.value.payment_quick_amounts = parsedAmounts
    }
    const { data } = await api.updateAdminSystemSettings(
      { ...form.value },
      [...clearedSecrets.value],
    )
    applyAdminResponse(data)
    if (form.value.prompt_language === 'zh' || form.value.prompt_language === 'en') {
      setLocale(form.value.prompt_language)
    }
    await Promise.all([
      refreshPublicSiteSettings(true),
      auth.refreshAuthStatus(),
    ])
    notice.success(tr('系统设置已保存并立即生效'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('系统设置保存失败'))
  } finally {
    saving.value = false
  }
}

function handleLogoUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (file.size > 500 * 1024) {
    notice.error(tr('Logo 图片大小不能超过 500KB'))
    input.value = ''
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    if (typeof reader.result === 'string') {
      form.value.site_logo = reader.result
    }
  }
  reader.readAsDataURL(file)
  input.value = ''
}

const restoringAgreements = ref(false)

function addAgreementDoc() {
  const index = form.value.login_agreements.length + 1
  form.value.login_agreements.push({
    id: `policy-${index}`,
    title: `补充协议 ${index}`,
    content_md: `# 补充协议 ${index}\n\n在此输入 Markdown 格式的协议正文。`,
  })
}

async function restoreDefaultAgreements() {
  restoringAgreements.value = true
  try {
    const resp = await api.defaultLoginAgreements()
    if (Array.isArray(resp.data?.items) && resp.data.items.length) {
      form.value.login_agreements = resp.data.items.map(item => ({ ...item }))
      notice.success(tr('已载入官方标准权属协议模板，点击右上角「保存配置」即可生效'))
    }
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('载入默认协议模板失败'))
  } finally {
    restoringAgreements.value = false
  }
}

function removeAgreementDoc(idx: number) {
  if (form.value.login_agreements.length <= 1) {
    notice.info(tr('请至少保留一份服务协议文档'))
    return
  }
  form.value.login_agreements.splice(idx, 1)
}

function addEmailSuffix() {
  const tokens = whitelistInput.value
    .split(/[,，\s]+/)
    .map(item => item.trim().toLowerCase())
    .filter(Boolean)
    .map(item => (item.startsWith('@') || item.startsWith('*.') ? item : `@${item}`))
  for (const tok of tokens) {
    if (!form.value.email_suffix_whitelist.includes(tok)) {
      form.value.email_suffix_whitelist.push(tok)
    }
  }
  whitelistInput.value = ''
}

function removeEmailSuffix(sfx: string) {
  form.value.email_suffix_whitelist = form.value.email_suffix_whitelist.filter(item => item !== sfx)
}

function resolvedApiBaseOrigin(): string {
  const raw = form.value.api_endpoint.trim().replace(/\/+$/, '')
  if (raw) return raw
  if (typeof window !== 'undefined') return window.location.origin
  return 'http://localhost:9000'
}

function generateAndCopyUrl(targetField: 'wechat_redirect_url' | 'linuxdo_redirect_url' | 'github_redirect_url' | 'google_redirect_url' | 'wxpay_notify_url' | 'alipay_notify_url' | 'alipay_return_url' | 'mapay_notify_url' | 'mapay_return_url', pathSuffix: string, useSiteOrigin = false) {
  const base = useSiteOrigin
    ? (form.value.site_url.trim().replace(/\/+$/, '') || (typeof window !== 'undefined' ? window.location.origin : 'http://localhost:3000'))
    : resolvedApiBaseOrigin()
  const url = `${base}${pathSuffix}`
  form.value[targetField] = url
  copyText(url, targetField)
}

async function copyText(text: string, key: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 1500)
  } catch {
    // Ignore clipboard error
  }
}

async function refreshEmailPreview() {
  if (!currentTemplate.value) return
  try {
    const { data } = await api.previewEmailTemplate({
      event: currentTemplate.value.event,
      subject: templateSubject.value,
      html: templateHtml.value,
    })
    previewSubject.value = data.subject
    previewHtml.value = data.html
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('邮件预览渲染失败'))
  }
}

async function handleSaveTemplate() {
  if (!currentTemplate.value || savingTemplate.value) return
  savingTemplate.value = true
  try {
    const { data } = await api.saveEmailTemplate(currentTemplate.value.event, {
      subject: templateSubject.value,
      html: templateHtml.value,
    })
    emailTemplates.value = data.items || []
    syncSelectedTemplateFields()
    notice.success(tr('邮件主题与 HTML 模板已保存'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('保存邮件模板失败'))
  } finally {
    savingTemplate.value = false
  }
}

async function handleRestoreTemplate() {
  if (!currentTemplate.value || restoringTemplate.value) return
  restoringTemplate.value = true
  try {
    const { data } = await api.restoreEmailTemplate(currentTemplate.value.event)
    emailTemplates.value = data.items || []
    syncSelectedTemplateFields()
    notice.success(tr('已恢复官方默认邮件模板'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('恢复默认模板失败'))
  } finally {
    restoringTemplate.value = false
  }
}

function currentSmtpPayload() {
  return {
    smtp_host: form.value.smtp_host,
    smtp_port: form.value.smtp_port,
    smtp_encryption: form.value.smtp_encryption,
    smtp_username: form.value.smtp_username,
    smtp_password: form.value.smtp_password,
    smtp_from_name: form.value.smtp_from_name,
    smtp_from_email: form.value.smtp_from_email,
  }
}

async function handleTestSmtp() {
  if (testingSmtp.value) return
  testingSmtp.value = true
  try {
    const { data } = await api.testSmtpConnection(currentSmtpPayload())
    notice.success(data.message || tr('SMTP 连接测试成功'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('SMTP 连接测试失败'))
  } finally {
    testingSmtp.value = false
  }
}

async function handleSendTestEmail() {
  if (sendingTestMail.value || !testRecipientEmail.value.trim()) return
  sendingTestMail.value = true
  try {
    const { data } = await api.sendTestEmail(
      currentSmtpPayload(),
      testRecipientEmail.value.trim(),
      selectedEmailEvent.value,
    )
    notice.success(tr('测试邮件已发送：{p0}', { p0: data.subject }))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('测试邮件发送失败'))
  } finally {
    sendingTestMail.value = false
  }
}

async function handleTestStorage(target: 'aliyun_oss' | 's3') {
  if (target === 'aliyun_oss') testingOss.value = true
  else testingS3.value = true
  try {
    const { data } = await api.testStorageConnection(target, { ...form.value })
    notice.success(data.message)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('存储连通性测试失败'))
  } finally {
    if (target === 'aliyun_oss') testingOss.value = false
    else testingS3.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <main class="system-settings-page">
    <header class="system-settings-header">
      <div>
        <span class="system-settings-eyebrow">SYSTEM CONFIGURATION</span>
        <div class="system-settings-title-row">
          <h1>{{ tr('系统设置') }}</h1>
          <button
            v-if="releaseStatusData?.installed"
            type="button"
            class="sys-header-version-pill"
            :class="{ 'has-update': releaseHasUpdate }"
            data-test="sys-header-version-pill"
            @click="activeTab = 'version'"
          >
            <span class="sys-header-version-pill__ver">v{{ releaseStatusData.installed }}</span>
            <span class="sys-header-version-pill__state">
              {{ releaseHasUpdate && releaseStatusData.latest ? tr('可升级 v{p0}', { p0: releaseStatusData.latest.version }) : tr('已是最新') }}
            </span>
          </button>
        </div>
        <p>{{ tr('统一管理站点品牌、合规登录条款、邮箱注册与第三方认证、邮件 HTML 模板、微信/支付宝支付以及 OSS/S3 对象存储。') }}</p>
      </div>
      <div class="system-settings-header__actions">
        <AppButton variant="secondary" size="md" type="button" :disabled="loading || saving" @click="loadAll">
          <RefreshCw :size="15" />{{ tr('重新读取') }}
        </AppButton>
        <AppButton variant="primary" size="md" type="button" :loading="saving" :disabled="loading || r2DevDomainWarning" data-test="save-system-settings" @click="saveSettings">
          <Save :size="15" />{{ tr('保存系统设置') }}
        </AppButton>
      </div>
    </header>

    <!-- Sticky Tab Bar -->
    <nav class="sys-tabs-shell" role="tablist" :aria-label="tr('系统设置分类')">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        role="tab"
        class="sys-tab-btn"
        :class="{ 'is-active': activeTab === tab.key }"
        :aria-selected="activeTab === tab.key"
        :data-test="`sys-tab-${tab.key}`"
        @click="activeTab = tab.key"
      >
        <component :is="tab.icon" :size="16" />
        <span>{{ tab.label }}</span>
      </button>
    </nav>

    <div v-if="loading" class="sys-loading-state">{{ tr('正在读取系统设置…') }}</div>

    <form v-else class="sys-sections" novalidate @submit.prevent="saveSettings">
      <!-- ==================== TAB 1: 通用设置 ==================== -->
      <div v-show="activeTab === 'general'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('站点品牌与基础信息') }}</h2>
              <p>{{ tr('自定义猫影工作台的名称、浏览器标题、站点端点地址与侧边栏标识。') }}</p>
            </div>
          </header>

          <div class="sys-grid-2">
            <label class="sys-field">
              <span>{{ tr('站点完整名称') }}</span>
              <input v-model="form.site_name" type="text" name="site-name" placeholder="猫影短剧" />
              <small>{{ tr('展示在登录页主标题、邮件落款与协议页抬头。') }}</small>
            </label>
            <label class="sys-field">
              <span>{{ tr('侧边栏短名称') }}</span>
              <input v-model="form.site_short_name" type="text" placeholder="猫影" />
              <small>{{ tr('展示在工作台左上角 Logo 右侧。') }}</small>
            </label>
            <label class="sys-field">
              <span>{{ tr('站点副标题') }}</span>
              <input v-model="form.site_subtitle" type="text" placeholder="NOVEL STUDIO" />
            </label>
            <label class="sys-field">
              <span>{{ tr('浏览器页面标题（Title）') }}</span>
              <input v-model="form.page_title" type="text" placeholder="猫影短剧 | AI 短剧创作工作台" />
            </label>
            <label class="sys-field">
              <span>{{ tr('前端公开访问地址') }}</span>
              <input v-model="form.site_url" type="url" class="is-mono" placeholder="https://studio.example.com" />
              <small>{{ tr('用于生成密码重置链接、支付同步回跳地址与授权回调。') }}</small>
            </label>
            <label class="sys-field">
              <span>{{ tr('后端 API 端点地址') }}</span>
              <input v-model="form.api_endpoint" type="url" class="is-mono" placeholder="https://api.example.com" />
              <small>{{ tr('用于生成第三方 OAuth 回调地址与支付异步通知 Webhook 地址。') }}</small>
            </label>
          </div>

          <div class="sys-logo-editor">
            <div class="sys-logo-preview">
              <img :src="form.site_logo || '/studio-logo.webp'" alt="Site Logo" />
            </div>
            <div class="sys-logo-controls">
              <strong>{{ tr('站点 Logo 与浏览器图标') }}</strong>
              <p>{{ tr('支持上传 PNG / JPG / WEBP / SVG（不超过 500KB），或直接粘贴图片 URL 地址。') }}</p>
              <div class="sys-logo-inputs">
                <input v-model="form.site_logo" type="text" :placeholder="tr('留空使用默认猫影 Logo，或粘贴 https:// / data:image/...')" />
                <label class="sys-upload-btn">
                  <Upload :size="14" />
                  <span>{{ tr('上传图片') }}</span>
                  <input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml" hidden @change="handleLogoUpload" />
                </label>
                <AppButton v-if="form.site_logo" variant="secondary" size="sm" type="button" @click="form.site_logo = ''">
                  {{ tr('恢复默认') }}
                </AppButton>
              </div>
            </div>
          </div>
        </section>

        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('客服联系与本地化偏好') }}</h2>
              <p>{{ tr('配置用户登录页、充值页及通知邮件中展示的客服联系方式与默认语言。') }}</p>
            </div>
          </header>

          <div class="sys-grid-2">
            <label class="sys-field">
              <span>{{ tr('客服联系方式') }}</span>
              <input v-model="form.contact_info" type="text" placeholder="客服微信 / QQ：864399407" />
            </label>
            <div class="sys-field">
              <span>{{ tr('默认界面与提示词语言') }}</span>
              <AppSelect
                v-model="form.prompt_language"
                menu-width="trigger"
                :aria-label="tr('默认界面与提示词语言')"
                :options="[
                  { value: 'zh', label: tr('简体中文（zh-CN）') },
                  { value: 'en', label: 'English (en-US)' },
                ]"
              />
            </div>
            <label class="sys-field">
              <span>{{ tr('帮助文档 / 教程地址（可选）') }}</span>
              <input v-model="form.doc_url" type="url" placeholder="https://docs.example.com" />
            </label>
            <label class="sys-field">
              <span>{{ tr('ICP 备案号（可选）') }}</span>
              <input v-model="form.icp_beian" type="text" placeholder="粤ICP备xxxxxxxx号" />
            </label>
          </div>
        </section>

        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('团队模型权限策略') }}</h2>
              <p>{{ tr('控制普通用户与各团队是否允许自行添加和管理自定义模型密钥。') }}</p>
            </div>
          </header>

          <div class="sys-toggle-grid">
            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.team_model_config_enabled }"
              @click="form.team_model_config_enabled = !form.team_model_config_enabled"
            >
              <div>
                <strong>{{ tr('允许团队自定义配置模型') }}</strong>
                <p>{{ tr('关闭后，普通用户与各团队隐藏「模型配置」入口且无法自行添加密钥，全站统一使用超级管理员配置的平台模型。') }}</p>
              </div>
              <AppSwitch
                v-model="form.team_model_config_enabled"
                :aria-label="tr('允许团队自定义配置模型')"
                data-test="toggle-team-model-config"
                @click.stop
              />
            </div>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 2: 登录条款 ==================== -->
      <div v-show="activeTab === 'agreements'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('用户协议、隐私政策与登录条款') }}</h2>
              <p>{{ tr('开启后，用户在登录或注册前必须同意以下协议文档；支持自定义 Markdown 正文并自动生成公开访问页。') }}</p>
            </div>
            <AppSwitch
              v-model="form.login_agreement_enabled"
              :aria-label="tr('用户协议、隐私政策与登录条款')"
              :label="form.login_agreement_enabled ? tr('已启用自定义条款') : tr('未启用（沿用默认环境变量协议）')"
            />
          </header>

          <div class="sys-grid-2">
            <div class="sys-field">
              <span>{{ tr('登录页确认方式') }}</span>
              <AppSelect
                v-model="form.login_agreement_mode"
                menu-width="trigger"
                :aria-label="tr('登录页确认方式')"
                :options="[
                  { value: 'checkbox', label: tr('复选框勾选（勾选同意后可登录/注册）') },
                  { value: 'modal', label: tr('弹窗确认模式') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('条款生效 / 更新日期') }}</span>
              <div class="sys-el-date-single">
                <ElDatePicker
                  v-model="form.login_agreement_updated_at"
                  type="date"
                  clearable
                  format="YYYY-MM-DD"
                  value-format="YYYY-MM-DD"
                  placeholder="YYYY-MM-DD"
                  popper-class="app-el-date-popper"
                />
              </div>
            </div>
          </div>

          <div class="sys-agreement-toolbar">
            <strong>{{ tr('协议文档列表') }} ({{ form.login_agreements.length }})</strong>
            <div style="display: flex; flex-wrap: wrap; align-items: center; gap: 8px;">
              <AppButton
                variant="ghost"
                size="sm"
                type="button"
                data-test="restore-default-agreements"
                :loading="restoringAgreements"
                @click="restoreDefaultAgreements"
              >
                <RotateCcw :size="14" />{{ tr('恢复标准权属协议模板') }}
              </AppButton>
              <AppButton variant="secondary" size="sm" type="button" @click="addAgreementDoc">
                <Plus :size="14" />{{ tr('新增协议文档') }}
              </AppButton>
            </div>
          </div>

          <div class="sys-agreement-list">
            <article v-for="(doc, idx) in form.login_agreements" :key="idx" class="sys-subcard">
              <div class="sys-subcard__head">
                <div class="sys-grid-2" style="flex: 1;">
                  <label class="sys-field">
                    <span>{{ tr('文档名称') }}</span>
                    <input v-model="doc.title" type="text" placeholder="例如：用户服务协议" />
                  </label>
                  <label class="sys-field">
                    <span>{{ tr('公开路由标识（Slug）') }}</span>
                    <div class="sys-addon-input">
                      <span>/api/auth/legal/</span>
                      <input v-model="doc.id" type="text" class="is-mono" placeholder="terms" />
                    </div>
                  </label>
                </div>
                <div class="sys-subcard__actions">
                  <a
                    :href="`${API_BASE}/auth/legal/${encodeURIComponent(doc.id || 'terms')}`"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="sys-inline-link"
                  >
                    {{ tr('预览页面') }}<ExternalLink :size="13" />
                  </a>
                  <AppButton variant="danger" size="xs" icon-only type="button" :aria-label="tr('删除协议')" @click="removeAgreementDoc(idx)">
                    <Trash2 :size="14" />
                  </AppButton>
                </div>
              </div>
              <label class="sys-field">
                <span>{{ tr('协议正文（支持 Markdown 标题、列表与加粗）') }}</span>
                <textarea v-model="doc.content_md" rows="7" class="is-mono" />
              </label>
            </article>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 3: 注册与认证 ==================== -->
      <div v-show="activeTab === 'auth'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('账号注册与邮箱验证策略') }}</h2>
              <p>{{ tr('控制是否允许新用户自助注册，以及是否强制通过 SMTP 发送邮箱验证码完成核验。') }}</p>
            </div>
          </header>

          <div class="sys-toggle-grid">
            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.registration_enabled }"
              @click="form.registration_enabled = !form.registration_enabled"
            >
              <div>
                <strong>{{ tr('开放自助注册') }}</strong>
                <p>{{ tr('关闭后仅允许管理员通过团队邀请链接或后台创建账号。') }}</p>
              </div>
              <AppSwitch
                v-model="form.registration_enabled"
                :aria-label="tr('开放自助注册')"
                @click.stop
              />
            </div>

            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.email_verify_enabled }"
              @click="form.email_verify_enabled = !form.email_verify_enabled"
            >
              <div>
                <strong>{{ tr('开启 SMTP 邮箱验证码注册') }}</strong>
                <p>{{ tr('开启后注册页将要求输入邮箱并校验 6 位邮件验证码（请先在「邮件配置」填好 SMTP）。') }}</p>
              </div>
              <AppSwitch
                v-model="form.email_verify_enabled"
                :aria-label="tr('开启 SMTP 邮箱验证码注册')"
                @click.stop
              />
            </div>

            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.password_reset_enabled }"
              @click="form.password_reset_enabled = !form.password_reset_enabled"
            >
              <div>
                <strong>{{ tr('允许邮箱找回密码') }}</strong>
                <p>{{ tr('允许已绑定邮箱的用户通过邮件验证码自助重置登录密码。') }}</p>
              </div>
              <AppSwitch
                v-model="form.password_reset_enabled"
                :aria-label="tr('允许邮箱找回密码')"
                @click.stop
              />
            </div>

            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.turnstile_enabled }"
              @click="form.turnstile_enabled = !form.turnstile_enabled"
            >
              <div>
                <strong>{{ tr('开启 Cloudflare Turnstile 人机验证') }}</strong>
                <p>{{ tr('开启后注册账号必须通过 Cloudflare 人机安全校验，有效拦截机器人批量注册。') }}</p>
              </div>
              <AppSwitch
                v-model="form.turnstile_enabled"
                :aria-label="tr('开启 Cloudflare Turnstile 人机验证')"
                @click.stop
              />
            </div>
          </div>

          <div v-if="form.turnstile_enabled" class="sys-grid">
            <div class="sys-field">
              <span>{{ tr('Turnstile Site Key') }}</span>
              <input v-model="form.turnstile_site_key" type="text" placeholder="0x4AAAAAAA..." />
            </div>
            <div class="sys-field">
              <span>{{ tr('Turnstile Secret Key') }}</span>
              <AppSecretField
                v-model="form.turnstile_secret_key"
                :aria-label="tr('Turnstile Secret Key')"
                placeholder="0x4AAAAAAA..."
                :configured="Boolean(secretConfigured.turnstile_secret_key)"
                :reveal-fetcher="() => revealSecret('turnstile_secret_key')"
              />
            </div>
          </div>

          <div class="sys-field">
            <span>{{ tr('允许注册的邮箱后缀白名单（留空则不限制）') }}</span>
            <div class="sys-chip-box">
              <span v-for="sfx in form.email_suffix_whitelist" :key="sfx" class="sys-chip">
                {{ sfx }}
                <button type="button" @click="removeEmailSuffix(sfx)">×</button>
              </span>
              <input
                v-model="whitelistInput"
                type="text"
                :placeholder="tr('输入如 @qq.com、@gmail.com 后按回车添加')"
                @keydown.enter.prevent="addEmailSuffix"
                @blur="addEmailSuffix"
              />
            </div>
          </div>
        </section>

        <!-- WeChat Login -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('微信扫码登录') }}</h2>
              <p>{{ tr('支持微信公众号（服务号带参二维码关注登录）或微信开放平台网站应用扫码登录。') }}</p>
            </div>
            <AppSwitch
              v-model="form.wechat_login_enabled"
              :aria-label="tr('微信扫码登录')"
              :label="form.wechat_login_enabled ? tr('已启用') : tr('未启用')"
            />
          </header>

          <div class="sys-grid-2">
            <div class="sys-field">
              <span>{{ tr('微信接入模式') }}</span>
              <AppSelect
                v-model="form.wechat_login_mode"
                menu-width="trigger"
                :aria-label="tr('微信接入模式')"
                :options="[
                  { value: 'mp', label: tr('微信公众号（服务号扫码关注 / 网页授权）') },
                  { value: 'open', label: tr('微信开放平台（PC 网站应用扫码）') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>AppID</span>
              <AppSecretField v-model="form.wechat_app_id" aria-label="微信 AppID" placeholder="wx..." />
            </div>
            <div class="sys-field">
              <span>AppSecret</span>
              <AppSecretField
                v-model="form.wechat_app_secret"
                aria-label="微信 AppSecret"
                :placeholder="tr('请输入密钥')"
                :configured="Boolean(secretConfigured.wechat_app_secret)"
                :reveal-fetcher="() => revealSecret('wechat_app_secret')"
              />
            </div>
            <div v-if="form.wechat_login_mode === 'mp'" class="sys-field">
              <span>{{ tr('公众号消息校验 Token（可选）') }}</span>
              <AppSecretField
                v-model="form.wechat_mp_token"
                :aria-label="tr('公众号消息校验 Token（可选）')"
                :placeholder="tr('公众号服务器配置 Token')"
                :configured="Boolean(secretConfigured.wechat_mp_token)"
                :reveal-fetcher="() => revealSecret('wechat_mp_token')"
              />
            </div>
            <label class="sys-field is-span-2">
              <span>{{ tr('微信授权回调地址（Redirect URI）') }}</span>
              <div class="sys-url-gen-row">
                <input v-model="form.wechat_redirect_url" type="url" class="is-mono" :placeholder="`${resolvedApiBaseOrigin()}/api/auth/oauth/wechat/callback`" />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('wechat_redirect_url', '/api/auth/oauth/wechat/callback')">
                  <component :is="copiedKey === 'wechat_redirect_url' ? Check : Copy" :size="14" />
                  {{ copiedKey === 'wechat_redirect_url' ? tr('已复制') : tr('生成并复制') }}
                </AppButton>
              </div>
            </label>
          </div>
        </section>

        <!-- Third-party OAuth: LinuxDo / GitHub / Google -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('第三方 OAuth 快捷登录（LinuxDo / GitHub / Google）') }}</h2>
              <p>{{ tr('开启并配置对应平台的 Client ID 与密钥后，登录页将自动展示快捷登录按钮并支持首次登录自动建号。') }}</p>
            </div>
          </header>

          <div class="sys-oauth-cards">
            <!-- LinuxDo -->
            <div class="sys-subcard">
              <div class="sys-subcard__head">
                <div>
                  <strong>LinuxDo Connect</strong>
                  <p>{{ tr('Linux.do 社区 OAuth2 快捷登录（connect.linux.do）') }}</p>
                </div>
                <AppSwitch
                  v-model="form.linuxdo_oauth_enabled"
                  aria-label="LinuxDo Connect"
                  :label="form.linuxdo_oauth_enabled ? tr('已启用') : tr('关闭')"
                />
              </div>
              <div class="sys-grid-2">
                <div class="sys-field">
                  <span>Client ID</span>
                  <AppSecretField v-model="form.linuxdo_client_id" aria-label="LinuxDo Client ID" />
                </div>
                <div class="sys-field">
                  <span>Client Secret</span>
                  <AppSecretField
                    v-model="form.linuxdo_client_secret"
                    aria-label="LinuxDo Client Secret"
                    :placeholder="tr('请输入密钥')"
                    :configured="Boolean(secretConfigured.linuxdo_client_secret)"
                    :reveal-fetcher="() => revealSecret('linuxdo_client_secret')"
                  />
                </div>
                <label class="sys-field is-span-2">
                  <span>{{ tr('回调地址（Redirect URI）') }}</span>
                  <div class="sys-url-gen-row">
                    <input v-model="form.linuxdo_redirect_url" type="url" class="is-mono" :placeholder="`${resolvedApiBaseOrigin()}/api/auth/oauth/linuxdo/callback`" />
                    <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('linuxdo_redirect_url', '/api/auth/oauth/linuxdo/callback')">
                      <component :is="copiedKey === 'linuxdo_redirect_url' ? Check : Copy" :size="14" />
                      {{ copiedKey === 'linuxdo_redirect_url' ? tr('已复制') : tr('生成并复制') }}
                    </AppButton>
                  </div>
                </label>
              </div>
            </div>

            <!-- GitHub -->
            <div class="sys-subcard">
              <div class="sys-subcard__head">
                <div>
                  <strong>GitHub OAuth</strong>
                  <p>{{ tr('GitHub Developer Settings → OAuth Apps（权限 read:user user:email）') }}</p>
                </div>
                <AppSwitch
                  v-model="form.github_oauth_enabled"
                  aria-label="GitHub OAuth"
                  :label="form.github_oauth_enabled ? tr('已启用') : tr('关闭')"
                />
              </div>
              <div class="sys-grid-2">
                <div class="sys-field">
                  <span>Client ID</span>
                  <AppSecretField v-model="form.github_client_id" aria-label="GitHub Client ID" />
                </div>
                <div class="sys-field">
                  <span>Client Secret</span>
                  <AppSecretField
                    v-model="form.github_client_secret"
                    aria-label="GitHub Client Secret"
                    :placeholder="tr('请输入密钥')"
                    :configured="Boolean(secretConfigured.github_client_secret)"
                    :reveal-fetcher="() => revealSecret('github_client_secret')"
                  />
                </div>
                <label class="sys-field is-span-2">
                  <span>{{ tr('回调地址（Authorization callback URL）') }}</span>
                  <div class="sys-url-gen-row">
                    <input v-model="form.github_redirect_url" type="url" class="is-mono" :placeholder="`${resolvedApiBaseOrigin()}/api/auth/oauth/github/callback`" />
                    <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('github_redirect_url', '/api/auth/oauth/github/callback')">
                      <component :is="copiedKey === 'github_redirect_url' ? Check : Copy" :size="14" />
                      {{ copiedKey === 'github_redirect_url' ? tr('已复制') : tr('生成并复制') }}
                    </AppButton>
                  </div>
                </label>
              </div>
            </div>

            <!-- Google -->
            <div class="sys-subcard">
              <div class="sys-subcard__head">
                <div>
                  <strong>Google OAuth</strong>
                  <p>{{ tr('Google Cloud Console → OAuth 2.0 客户端 ID（openid email profile）') }}</p>
                </div>
                <AppSwitch
                  v-model="form.google_oauth_enabled"
                  aria-label="Google OAuth"
                  :label="form.google_oauth_enabled ? tr('已启用') : tr('关闭')"
                />
              </div>
              <div class="sys-grid-2">
                <div class="sys-field">
                  <span>Client ID</span>
                  <AppSecretField v-model="form.google_client_id" aria-label="Google Client ID" />
                </div>
                <div class="sys-field">
                  <span>Client Secret</span>
                  <AppSecretField
                    v-model="form.google_client_secret"
                    aria-label="Google Client Secret"
                    :placeholder="tr('请输入密钥')"
                    :configured="Boolean(secretConfigured.google_client_secret)"
                    :reveal-fetcher="() => revealSecret('google_client_secret')"
                  />
                </div>
                <label class="sys-field is-span-2">
                  <span>{{ tr('已获授权的重定向 URI') }}</span>
                  <div class="sys-url-gen-row">
                    <input v-model="form.google_redirect_url" type="url" class="is-mono" :placeholder="`${resolvedApiBaseOrigin()}/api/auth/oauth/google/callback`" />
                    <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('google_redirect_url', '/api/auth/oauth/google/callback')">
                      <component :is="copiedKey === 'google_redirect_url' ? Check : Copy" :size="14" />
                      {{ copiedKey === 'google_redirect_url' ? tr('已复制') : tr('生成并复制') }}
                    </AppButton>
                  </div>
                </label>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 4: 邮件配置（独立模块 + HTML 模板工作台） ==================== -->
      <div v-show="activeTab === 'email'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('SMTP 邮件发信服务器') }}</h2>
              <p>{{ tr('配置用于发送注册验证码、密码重置及充值/余额通知的 SMTP 服务，支持保存前直接测试连通性与发信。') }}</p>
            </div>
            <AppButton variant="secondary" size="sm" type="button" :loading="testingSmtp" @click="handleTestSmtp">
              <Database :size="14" />{{ tr('测试 SMTP 连接') }}
            </AppButton>
          </header>

          <div class="sys-grid-3">
            <label class="sys-field">
              <span>{{ tr('SMTP 主机地址') }}</span>
              <input v-model="form.smtp_host" type="text" class="is-mono" placeholder="smtp.qq.com / smtpdm.aliyun.com" />
            </label>
            <label class="sys-field">
              <span>{{ tr('SMTP 端口') }}</span>
              <input v-model.number="form.smtp_port" type="number" min="1" max="65535" placeholder="465" />
            </label>
            <div class="sys-field">
              <span>{{ tr('加密方式') }}</span>
              <AppSelect
                v-model="form.smtp_encryption"
                menu-width="trigger"
                :aria-label="tr('加密方式')"
                :options="[
                  { value: 'ssl', label: tr('SSL / TLS（推荐 465 端口）') },
                  { value: 'starttls', label: tr('STARTTLS（推荐 587 端口）') },
                  { value: 'none', label: tr('无加密（25 端口）') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('SMTP 登录账号') }}</span>
              <AppSecretField v-model="form.smtp_username" :aria-label="tr('SMTP 登录账号')" placeholder="noreply@example.com" />
            </div>
            <div class="sys-field">
              <span>{{ tr('SMTP 密码 / 授权码') }}</span>
              <AppSecretField
                v-model="form.smtp_password"
                :aria-label="tr('SMTP 密码 / 授权码')"
                :placeholder="tr('输入 SMTP 授权码')"
                :configured="Boolean(secretConfigured.smtp_password)"
                :reveal-fetcher="() => revealSecret('smtp_password')"
              />
            </div>
            <label class="sys-field">
              <span>{{ tr('发件人显示名称') }}</span>
              <input v-model="form.smtp_from_name" type="text" placeholder="猫影短剧" />
            </label>
            <label class="sys-field is-span-3">
              <span>{{ tr('发件人邮箱地址（From Email）') }}</span>
              <input v-model="form.smtp_from_email" type="email" placeholder="noreply@example.com" />
            </label>
          </div>

          <div class="sys-test-mail-bar">
            <input
              v-model="testRecipientEmail"
              type="email"
              :placeholder="tr('输入测试收件邮箱，将按下方当前选中的邮件模板发送实测邮件')"
            />
            <AppButton variant="soft" size="sm" type="button" :loading="sendingTestMail" :disabled="!testRecipientEmail.trim()" @click="handleSendTestEmail">
              <Send :size="14" />{{ tr('发送测试邮件') }}
            </AppButton>
          </div>
        </section>

        <!-- Email Subject & HTML Template Studio -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('邮件主题与 HTML 模板编辑器') }}</h2>
              <p>{{ tr('支持按业务事件自定义邮件标题与 HTML 样式模板，右侧沙箱实时预览渲染结果。') }}</p>
            </div>
            <div class="sys-template-actions">
              <AppButton variant="secondary" size="sm" type="button" @click="refreshEmailPreview">
                <RefreshCw :size="14" />{{ tr('刷新预览') }}
              </AppButton>
              <AppButton variant="secondary" size="sm" type="button" :loading="restoringTemplate" @click="handleRestoreTemplate">
                <RotateCcw :size="14" />{{ tr('恢复官方模板') }}
              </AppButton>
              <AppButton variant="primary" size="sm" type="button" :loading="savingTemplate" data-test="save-email-template" @click="handleSaveTemplate">
                <Save :size="14" />{{ tr('保存当前模板') }}
              </AppButton>
            </div>
          </header>

          <div v-if="currentTemplate" class="sys-template-studio">
            <div class="sys-template-selector-bar">
              <div class="sys-field">
                <span>{{ tr('选择邮件触发事件') }}</span>
                <AppSelect
                  v-model="selectedEmailEvent"
                  menu-width="trigger"
                  data-test="email-event-select"
                  :aria-label="tr('选择邮件触发事件')"
                  :options="emailTemplates.map(item => ({ value: item.event, label: `${item.title}（${item.category}）` }))"
                />
              </div>
              <div class="sys-template-meta">
                <span class="sys-badge" :class="currentTemplate.is_custom ? 'is-accent' : 'is-neutral'">
                  {{ currentTemplate.is_custom ? tr('已自定义模板') : tr('官方默认模板') }}
                </span>
                <p>{{ currentTemplate.description }}</p>
              </div>
            </div>

            <div class="sys-template-split">
              <!-- Left: Subject + HTML Editor + Placeholders -->
              <div class="sys-template-editor-col">
                <label class="sys-field">
                  <span>{{ tr('邮件主题（Subject）') }}</span>
                  <input v-model="templateSubject" type="text" maxlength="200" @change="refreshEmailPreview" />
                </label>

                <label class="sys-field">
                  <span>{{ tr('HTML 正文源码') }}</span>
                  <textarea v-model="templateHtml" rows="17" class="is-mono sys-html-textarea" @blur="refreshEmailPreview" />
                </label>

                <div class="sys-placeholders-box">
                  <span>{{ tr('可用变量占位符（点击复制）：') }}</span>
                  <div class="sys-placeholder-chips">
                    <button
                      v-for="ph in currentTemplate.placeholders"
                      :key="ph"
                      type="button"
                      class="sys-placeholder-chip"
                      @click="copyText(`{{${ph}}}`, `ph-${ph}`)"
                    >
                      <code>{{ '{' + '{' + ph + '}' + '}' }}</code>
                      <Check v-if="copiedKey === `ph-${ph}`" :size="12" />
                    </button>
                  </div>
                </div>
              </div>

              <!-- Right: Live Sandboxed HTML Preview -->
              <div class="sys-template-preview-col">
                <div class="sys-preview-subject-bar">
                  <small>{{ tr('主题预览') }}</small>
                  <strong>{{ previewSubject }}</strong>
                </div>
                <iframe
                  sandbox=""
                  :title="tr('邮件 HTML 实时预览')"
                  :srcdoc="previewHtml"
                  class="sys-email-iframe"
                />
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 5: 支付配置 ==================== -->
      <div v-show="activeTab === 'payment'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('在线充值全局规则') }}</h2>
              <p>{{ tr('控制团队账户在线充值开关、单笔限额、订单有效时长与快捷金额档位。') }}</p>
            </div>
            <AppSwitch
              v-model="form.payment_enabled"
              :aria-label="tr('在线充值全局规则')"
              :label="form.payment_enabled ? tr('在线充值已开启') : tr('在线充值已关闭')"
            />
          </header>

          <div class="sys-grid-3">
            <label class="sys-field">
              <span>{{ tr('单笔最低充值（元）') }}</span>
              <input v-model.number="form.payment_min_amount" type="number" min="0.01" step="0.01" />
            </label>
            <label class="sys-field">
              <span>{{ tr('单笔最高充值（元）') }}</span>
              <input v-model.number="form.payment_max_amount" type="number" min="1" step="1" />
            </label>
            <label class="sys-field">
              <span>{{ tr('订单超时关闭（分钟）') }}</span>
              <input v-model.number="form.payment_order_timeout_minutes" type="number" min="5" max="120" />
            </label>
            <label class="sys-field is-span-3">
              <span>{{ tr('快捷充值金额档位（元，逗号分隔）') }}</span>
              <input v-model="quickAmountsText" type="text" placeholder="10, 50, 100, 300, 500, 1000" />
            </label>
          </div>
        </section>

        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('码支付（MaPay） / 易支付（EasyPay 通用协议）') }}</h2>
              <p>{{ tr('兼容彩虹易支付、ZPay、VPay 与码支付等标准 V1 网关；开启后新订单优先走该通道，关闭后恢复下方对应的官方直连渠道。') }}</p>
            </div>
          </header>
          <div class="sys-grid-2">
            <AppSwitch v-model="form.mapay_wxpay_enabled" :label="tr('码支付 · 微信支付')" :aria-label="tr('码支付 · 微信支付')" />
            <AppSwitch v-model="form.mapay_alipay_enabled" :label="tr('码支付 · 支付宝')" :aria-label="tr('码支付 · 支付宝')" />
            <label class="sys-field">
              <span>{{ tr('易支付网关地址（API Base）') }}</span>
              <input
                v-model="form.mapay_api_base"
                type="url"
                class="is-mono"
                :aria-label="tr('易支付网关地址（API Base）')"
                placeholder="https://pay.mapay.cn/xpay/epay"
              />
              <small>{{ tr('支持任意兼容易支付 V1 协议的 HTTPS 网关根地址（自动兼容末尾带 /mapi.php 或 /submit.php）。') }}</small>
            </label>
            <div class="sys-field">
              <span>{{ tr('下单交互模式') }}</span>
              <AppSelect
                v-model="form.mapay_payment_mode"
                menu-width="trigger"
                :aria-label="tr('下单交互模式')"
                :options="[
                  { value: 'mapi', label: tr('API 扫码优先（mapi.php，站内直接展示收款码）') },
                  { value: 'submit', label: tr('收银台页面跳转（submit.php，跳转支付平台收银台）') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('码支付商户 ID（PID）') }}</span>
              <AppSecretField v-model="form.mapay_pid" :aria-label="tr('码支付商户 ID（PID）')" />
            </div>
            <div class="sys-field">
              <span>{{ tr('码支付商户密钥（KEY）') }}</span>
              <AppSecretField
                v-model="form.mapay_key"
                :aria-label="tr('码支付商户密钥（KEY）')"
                :configured="Boolean(secretConfigured.mapay_key)"
                :reveal-fetcher="() => revealSecret('mapay_key')"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('码支付异步通知地址') }}</span>
              <div class="sys-url-gen-row">
                <input v-model="form.mapay_notify_url" type="url" class="is-mono" :aria-label="tr('码支付异步通知地址')" />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('mapay_notify_url', '/api/team/balance/recharge/mapay/notify')">
                  {{ copiedKey === 'mapay_notify_url' ? tr('已复制') : tr('生成并复制') }}
                </AppButton>
              </div>
            </div>
            <div class="sys-field">
              <span>{{ tr('同步跳转地址（Return URL，可选）') }}</span>
              <div class="sys-url-gen-row">
                <input
                  v-model="form.mapay_return_url"
                  type="url"
                  class="is-mono"
                  :aria-label="tr('同步跳转地址（Return URL，可选）')"
                  :placeholder="`${form.site_url.trim().replace(/\/+$/, '') || 'http://localhost:3000'}/`"
                />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('mapay_return_url', '/', true)">
                  {{ copiedKey === 'mapay_return_url' ? tr('已复制') : tr('生成并复制') }}
                </AppButton>
              </div>
            </div>
            <label class="sys-field">
              <span>{{ tr('微信渠道 ID（CID，可选）') }}</span>
              <input
                v-model="form.mapay_wxpay_cid"
                type="text"
                class="is-mono"
                :aria-label="tr('微信渠道 ID（CID，可选）')"
                :placeholder="tr('留空走商户后台默认轮询渠道')"
              />
            </label>
            <label class="sys-field">
              <span>{{ tr('支付宝渠道 ID（CID，可选）') }}</span>
              <input
                v-model="form.mapay_alipay_cid"
                type="text"
                class="is-mono"
                :aria-label="tr('支付宝渠道 ID（CID，可选）')"
                :placeholder="tr('留空走商户后台默认轮询渠道')"
              />
            </label>
            <div class="sys-toggle-grid is-span-2">
              <div
                class="sys-toggle-tile"
                :class="{ 'is-active': form.mapay_refund_enabled }"
                @click="form.mapay_refund_enabled = !form.mapay_refund_enabled"
              >
                <div>
                  <strong>{{ tr('开启易支付 API 在线原路退款') }}</strong>
                  <p>{{ tr('仅当上游易支付网关支持 api.php?act=refund 接口且商户已开通 API 退款权限时开启；默认关闭（由商户后台手动退款）。') }}</p>
                </div>
                <AppSwitch
                  v-model="form.mapay_refund_enabled"
                  :aria-label="tr('开启易支付 API 在线原路退款')"
                  data-test="toggle-mapay-refund"
                  @click.stop
                />
              </div>
            </div>
          </div>
        </section>

        <!-- WeChat Pay V3 -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('微信支付（官方 APIv3）') }}</h2>
              <p>{{ tr('支持 Native 扫码支付与微信内 JSAPI 支付，配置保存后立即热更新生效。') }}</p>
            </div>
            <AppSwitch
              v-model="form.wxpay_enabled"
              :aria-label="tr('微信支付（官方 APIv3）')"
              :label="form.wxpay_enabled ? tr('已启用') : tr('未启用')"
            />
          </header>

          <div class="sys-grid-2">
            <div class="sys-field">
              <span>{{ tr('支付模式') }}</span>
              <AppSelect
                v-model="form.wxpay_mode"
                menu-width="trigger"
                :aria-label="tr('支付模式')"
                :options="[
                  { value: 'native', label: tr('Native 扫码支付（PC / 网页通用二维码）') },
                  { value: 'jsapi', label: tr('JSAPI + Native 自动适配') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('应用 AppID') }}</span>
              <AppSecretField v-model="form.wxpay_app_id" :aria-label="tr('应用 AppID')" placeholder="wx..." />
            </div>
            <div class="sys-field">
              <span>{{ tr('微信支付商户号（MchID）') }}</span>
              <AppSecretField v-model="form.wxpay_mch_id" :aria-label="tr('微信支付商户号（MchID）')" :placeholder="tr('请输入 10 位商户号')" />
            </div>
            <div class="sys-field">
              <span>{{ tr('商户证书序列号（Serial No）') }}</span>
              <AppSecretField v-model="form.wxpay_serial_no" :aria-label="tr('商户证书序列号（Serial No）')" />
            </div>
            <div class="sys-field">
              <span>{{ tr('APIv3 密钥（32 位）') }}</span>
              <AppSecretField
                v-model="form.wxpay_api_v3_key"
                :aria-label="tr('APIv3 密钥（32 位）')"
                :placeholder="tr('请输入密钥')"
                :configured="Boolean(secretConfigured.wxpay_api_v3_key)"
                :reveal-fetcher="() => revealSecret('wxpay_api_v3_key')"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('微信支付公钥 ID（可选，新商户公钥模式）') }}</span>
              <AppSecretField v-model="form.wxpay_public_key_id" :aria-label="tr('微信支付公钥 ID（可选，新商户公钥模式）')" placeholder="PUB_KEY_ID_..." />
            </div>
            <div class="sys-field">
              <span>{{ tr('商户 API 私钥（apiclient_key.pem 内容）') }}</span>
              <AppSecretField
                v-model="form.wxpay_private_key"
                multiline
                :rows="3"
                :aria-label="tr('商户 API 私钥（apiclient_key.pem 内容）')"
                placeholder="-----BEGIN PRIVATE KEY----- ..."
                :configured="Boolean(secretConfigured.wxpay_private_key)"
                :reveal-fetcher="() => revealSecret('wxpay_private_key')"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('微信支付平台公钥（可选 PEM 内容）') }}</span>
              <AppSecretField
                v-model="form.wxpay_public_key"
                multiline
                :rows="3"
                :aria-label="tr('微信支付平台公钥（可选 PEM 内容）')"
                placeholder="-----BEGIN PUBLIC KEY----- ..."
                :configured="Boolean(secretConfigured.wxpay_public_key)"
                :reveal-fetcher="() => revealSecret('wxpay_public_key')"
              />
            </div>
            <label class="sys-field is-span-2">
              <span>{{ tr('支付结果异步通知地址（Notify URL）') }}</span>
              <div class="sys-url-gen-row">
                <input v-model="form.wxpay_notify_url" type="url" class="is-mono" :placeholder="`${resolvedApiBaseOrigin()}/api/team/balance/recharge/wechat/notify`" />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('wxpay_notify_url', '/api/team/balance/recharge/wechat/notify')">
                  <component :is="copiedKey === 'wxpay_notify_url' ? Check : Copy" :size="14" />
                  {{ copiedKey === 'wxpay_notify_url' ? tr('已复制') : tr('生成并复制') }}
                </AppButton>
              </div>
            </label>
          </div>
        </section>

        <!-- Alipay -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('支付宝支付（官方开放平台）') }}</h2>
              <p>{{ tr('支持当面付（alipay.trade.precreate 扫码）与电脑网站支付（alipay.trade.page.pay）。') }}</p>
            </div>
            <AppSwitch
              v-model="form.alipay_enabled"
              :aria-label="tr('支付宝支付（官方开放平台）')"
              :label="form.alipay_enabled ? tr('已启用') : tr('未启用')"
            />
          </header>

          <div class="sys-grid-2">
            <div class="sys-field">
              <span>{{ tr('支付宝收款模式') }}</span>
              <AppSelect
                v-model="form.alipay_mode"
                menu-width="trigger"
                :aria-label="tr('支付宝收款模式')"
                :options="[
                  { value: 'precreate', label: tr('当面付二维码优先（失败降级网页收银台）') },
                  { value: 'page', label: tr('跳转支付宝网页收银台') },
                ]"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('支付宝应用 AppID') }}</span>
              <AppSecretField v-model="form.alipay_app_id" :aria-label="tr('支付宝应用 AppID')" placeholder="202100..." />
            </div>
            <label class="sys-field is-span-2">
              <span>{{ tr('支付宝网关地址') }}</span>
              <input v-model="form.alipay_gateway" type="url" class="is-mono" placeholder="https://openapi.alipay.com/gateway.do" />
            </label>
            <div class="sys-field">
              <span>{{ tr('应用私钥（RSA2 PKCS8）') }}</span>
              <AppSecretField
                v-model="form.alipay_private_key"
                multiline
                :rows="3"
                :aria-label="tr('应用私钥（RSA2 PKCS8）')"
                :placeholder="tr('粘贴应用 RSA2 私钥')"
                :configured="Boolean(secretConfigured.alipay_private_key)"
                :reveal-fetcher="() => revealSecret('alipay_private_key')"
              />
            </div>
            <div class="sys-field">
              <span>{{ tr('支付宝公钥（Alipay Public Key）') }}</span>
              <AppSecretField
                v-model="form.alipay_public_key"
                multiline
                :rows="3"
                :aria-label="tr('支付宝公钥（Alipay Public Key）')"
                :placeholder="tr('粘贴支付宝公钥')"
                :configured="Boolean(secretConfigured.alipay_public_key)"
                :reveal-fetcher="() => revealSecret('alipay_public_key')"
              />
            </div>
            <label class="sys-field">
              <span>{{ tr('异步通知回调地址（Notify URL）') }}</span>
              <div class="sys-url-gen-row">
                <input v-model="form.alipay_notify_url" type="url" class="is-mono" />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('alipay_notify_url', '/api/team/balance/recharge/alipay/notify')">
                  {{ copiedKey === 'alipay_notify_url' ? tr('已复制') : tr('生成') }}
                </AppButton>
              </div>
            </label>
            <label class="sys-field">
              <span>{{ tr('同步跳转返回地址（Return URL）') }}</span>
              <div class="sys-url-gen-row">
                <input v-model="form.alipay_return_url" type="url" class="is-mono" />
                <AppButton variant="secondary" size="sm" type="button" @click="generateAndCopyUrl('alipay_return_url', '/#/orders', true)">
                  {{ copiedKey === 'alipay_return_url' ? tr('已复制') : tr('生成') }}
                </AppButton>
              </div>
            </label>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 6: 存储配置（OSS + S3 / Cloudflare R2） ==================== -->
      <div v-show="activeTab === 'storage'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('媒体与成片存储驱动架构') }}</h2>
              <p>{{ tr('支持本地磁盘、阿里云 OSS、S3 兼容存储（Cloudflare R2 / AWS S3 / MinIO）及零下行流量费的双层混合模式。') }}</p>
            </div>
          </header>

          <div class="sys-driver-grid">
            <label class="sys-driver-card" :class="{ 'is-selected': form.storage_driver === 'local' }">
              <input v-model="form.storage_driver" type="radio" value="local" />
              <strong>{{ tr('本地磁盘存储') }}</strong>
              <p>{{ tr('适合本地单机开发联调，所有素材与成片存放在 ./media 目录。') }}</p>
            </label>
            <label class="sys-driver-card" :class="{ 'is-selected': form.storage_driver === 'aliyun_oss' }">
              <input v-model="form.storage_driver" type="radio" value="aliyun_oss" />
              <strong>{{ tr('阿里云 OSS') }}</strong>
              <p>{{ tr('国内节点直传与拉取极速，适合国内全链路生产部署。') }}</p>
            </label>
            <label class="sys-driver-card" :class="{ 'is-selected': form.storage_driver === 's3' }">
              <input v-model="form.storage_driver" type="radio" value="s3" />
              <strong>{{ tr('S3 兼容存储（Cloudflare R2 / MinIO）') }}</strong>
              <p>{{ tr('标准 AWS SigV4 协议，配合 R2 + 自定义域名可享零下行流量费。') }}</p>
            </label>
            <label class="sys-driver-card" :class="{ 'is-selected': form.storage_driver === 'hybrid' }">
              <input v-model="form.storage_driver" type="radio" value="hybrid" />
              <strong>{{ tr('双层混合存储（推荐）') }}</strong>
              <p>{{ tr('高频浏览成片走 R2 免流量费，大体积临时参考视频走国内 OSS 极速直传并定期自动清理。') }}</p>
            </label>
          </div>

          <div
            v-if="form.storage_driver !== 'local'"
            class="sys-toggle-tile"
            :class="{ 'is-active': form.media_direct_redirect_enabled }"
            @click="form.media_direct_redirect_enabled = !form.media_direct_redirect_enabled"
          >
            <div>
              <strong>{{ tr('开启云存储 / CDN 媒体 307 直连下发（免服务器流量中转）') }}</strong>
              <p>{{ tr('启用后，成片库、公开作品集与各类导出下载通过权限校验后直接 307 跳转至配置的 CDN 或对象存储地址，视频流不再经过应用服务器；内网自建存储无法被浏览器直连时可关闭。') }}</p>
            </div>
            <AppSwitch
              v-model="form.media_direct_redirect_enabled"
              data-test="toggle-media-direct-redirect"
              :aria-label="tr('开启云存储 / CDN 媒体 307 直连下发（免服务器流量中转）')"
              @click.stop
            />
          </div>
        </section>

        <!-- Aliyun OSS Card -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('阿里云 OSS 存储配置') }}</h2>
              <p>{{ tr('用于阿里云 OSS 主存储模式，或混合模式下的国内大参考视频临时加速桶。') }}</p>
            </div>
            <AppButton variant="secondary" size="sm" type="button" :loading="testingOss" @click="handleTestStorage('aliyun_oss')">
              <Database :size="14" />{{ tr('测试 OSS 连接') }}
            </AppButton>
          </header>

          <div class="sys-grid-2">
            <label class="sys-field">
              <span>{{ tr('OSS Endpoint') }}</span>
              <input v-model="form.oss_endpoint" type="text" class="is-mono" placeholder="https://oss-cn-guangzhou.aliyuncs.com" />
            </label>
            <label class="sys-field">
              <span>{{ tr('OSS 内网 Endpoint（可选，同地域 ECS 免流量读写）') }}</span>
              <input v-model="form.oss_internal_endpoint" type="text" class="is-mono" placeholder="oss-cn-guangzhou-internal.aliyuncs.com" />
              <small>{{ tr('应用服务器与 OSS 同地域时可填内网域名（如 oss-cn-guangzhou-internal.aliyuncs.com），前端直传仍走上方公网 Endpoint。') }}</small>
            </label>
            <label class="sys-field">
              <span>{{ tr('Bucket 存储桶名称') }}</span>
              <input v-model="form.oss_bucket" type="text" class="is-mono" placeholder="dramas-x" />
            </label>
            <label class="sys-field">
              <span>{{ tr('Region 区域标识') }}</span>
              <input v-model="form.oss_region" type="text" class="is-mono" placeholder="cn-guangzhou" />
            </label>
            <label class="sys-field">
              <span>{{ tr('对象目录前缀') }}</span>
              <input v-model="form.oss_prefix" type="text" class="is-mono" placeholder="media/" />
            </label>
            <label class="sys-field">
              <span>{{ tr('临时参考素材自动过期天数') }}</span>
              <input v-model.number="form.oss_temp_expire_days" type="number" min="1" max="365" />
            </label>
            <div class="sys-field">
              <span>AccessKey ID</span>
              <AppSecretField v-model="form.oss_access_key_id" aria-label="OSS AccessKey ID" />
            </div>
            <div class="sys-field">
              <span>AccessKey Secret</span>
              <AppSecretField
                v-model="form.oss_access_key_secret"
                aria-label="OSS AccessKey Secret"
                :placeholder="tr('请输入密钥')"
                :configured="Boolean(secretConfigured.oss_access_key_secret)"
                :reveal-fetcher="() => revealSecret('oss_access_key_secret')"
              />
            </div>
            <label class="sys-field is-span-2">
              <span>{{ tr('公开访问自定义域名（可选 CDN 域名）') }}</span>
              <input v-model="form.oss_public_base_url" type="url" class="is-mono" placeholder="https://oss-cdn.example.com" />
            </label>

            <div
              class="sys-toggle-tile is-span-2"
              :class="{ 'is-active': form.oss_cdn_auth_enabled }"
              @click="form.oss_cdn_auth_enabled = !form.oss_cdn_auth_enabled"
            >
              <div>
                <strong>{{ tr('启用阿里云 CDN URL 鉴权（A 方式，边缘防盗刷 + 高缓存命中）') }}</strong>
                <p>{{ tr('需先填写上方自定义 CDN 域名并在阿里云 CDN 控制台开启 A 方式 URL 鉴权，系统将按时间窗口自动生成 ?auth_key= 边缘校验链接。') }}</p>
              </div>
              <AppSwitch
                v-model="form.oss_cdn_auth_enabled"
                data-test="toggle-oss-cdn-auth"
                :aria-label="tr('启用阿里云 CDN URL 鉴权（A 方式，边缘防盗刷 + 高缓存命中）')"
                @click.stop
              />
            </div>

            <template v-if="form.oss_cdn_auth_enabled">
              <div class="sys-field">
                <span>{{ tr('CDN URL 鉴权主密钥（Auth Key）') }}</span>
                <AppSecretField
                  v-model="form.oss_cdn_auth_key"
                  :aria-label="tr('CDN URL 鉴权主密钥（Auth Key）')"
                  :placeholder="tr('输入阿里云 CDN A 方式鉴权密钥')"
                  :configured="Boolean(secretConfigured.oss_cdn_auth_key)"
                  :reveal-fetcher="() => revealSecret('oss_cdn_auth_key')"
                />
              </div>
              <label class="sys-field">
                <span>{{ tr('CDN 鉴权链接有效期（秒）') }}</span>
                <input v-model.number="form.oss_cdn_auth_ttl_seconds" type="number" min="60" max="604800" />
              </label>
            </template>

            <div
              class="sys-toggle-tile is-span-2"
              :class="{ 'is-active': form.oss_private_read }"
              @click="form.oss_private_read = !form.oss_private_read"
            >
              <div>
                <strong>{{ tr('私有读写桶签名访问（未开启 CDN A 鉴权时使用 OSS V1 签名）') }}</strong>
                <p>{{ tr('存储桶设为私有读写且未配置 CDN URL 鉴权时勾选；若已启用下方阿里云 CDN URL 鉴权（A 方式），边缘节点通过私有 Bucket 回源即可，无需叠加 OSS 查询串签名。') }}</p>
              </div>
              <AppSwitch
                v-model="form.oss_private_read"
                data-test="toggle-oss-private-read"
                :aria-label="tr('私有读写桶签名访问（未开启 CDN A 鉴权时使用 OSS V1 签名）')"
                @click.stop
              />
            </div>
          </div>
        </section>

        <!-- S3 / Cloudflare R2 Card -->
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('S3 兼容存储配置（Cloudflare R2 / AWS S3 / MinIO）') }}</h2>
              <p>{{ tr('支持标准 S3 SigV4 签名，绑定 Cloudflare DNS 自定义子域名即可在国内顺畅访问且免除流量费。') }}</p>
            </div>
            <AppButton variant="secondary" size="sm" type="button" :loading="testingS3" @click="handleTestStorage('s3')">
              <Database :size="14" />{{ tr('测试 S3 / R2 连接') }}
            </AppButton>
          </header>

          <div v-if="r2DevDomainWarning" class="sys-warning-banner" role="alert">
            <AlertTriangle :size="16" />
            <span>{{ tr('检测到公开访问域名包含 *.r2.dev：该测试域名在国内网络无法直连，请绑定托管在 Cloudflare DNS 下的自定义域名（如 https://cdn.您的域名）。') }}</span>
          </div>

          <div class="sys-grid-2">
            <label class="sys-field">
              <span>{{ tr('S3 API Endpoint') }}</span>
              <input v-model="form.s3_endpoint" type="url" class="is-mono" placeholder="https://<account_id>.r2.cloudflarestorage.com" />
            </label>
            <label class="sys-field">
              <span>{{ tr('Region 区域（R2 填 auto）') }}</span>
              <input v-model="form.s3_region" type="text" class="is-mono" placeholder="auto" />
            </label>
            <label class="sys-field">
              <span>{{ tr('Bucket 存储桶名称') }}</span>
              <input v-model="form.s3_bucket" type="text" class="is-mono" placeholder="cat-studio-media" />
            </label>
            <label class="sys-field">
              <span>{{ tr('对象目录前缀') }}</span>
              <input v-model="form.s3_prefix" type="text" class="is-mono" placeholder="outputs/" />
            </label>
            <div class="sys-field">
              <span>AccessKey ID</span>
              <AppSecretField v-model="form.s3_access_key_id" aria-label="S3 AccessKey ID" />
            </div>
            <div class="sys-field">
              <span>Secret Access Key</span>
              <AppSecretField
                v-model="form.s3_secret_access_key"
                aria-label="S3 Secret Access Key"
                :placeholder="tr('请输入密钥')"
                :configured="Boolean(secretConfigured.s3_secret_access_key)"
                :reveal-fetcher="() => revealSecret('s3_secret_access_key')"
              />
            </div>
            <label class="sys-field">
              <span>{{ tr('公开访问基础 URL（自定义 CDN 域名）') }}</span>
              <input v-model="form.s3_public_base_url" type="url" class="is-mono" placeholder="https://cdn.example.com" />
            </label>
            <label v-if="form.storage_driver === 'hybrid'" class="sys-field">
              <span>{{ tr('混合分流阈值（大于此 MB 的参考素材走国内 OSS）') }}</span>
              <input v-model.number="form.hybrid_large_threshold_mb" type="number" min="1" max="2048" />
            </label>
            <div
              class="sys-toggle-tile is-span-2"
              :class="{ 'is-active': form.s3_force_path_style }"
              @click="form.s3_force_path_style = !form.s3_force_path_style"
            >
              <div>
                <strong>Force Path Style</strong>
                <p>{{ tr('启用路径风格访问（Force Path Style，自建 MinIO 建议勾选，Cloudflare R2 保持不勾选）') }}</p>
              </div>
              <AppSwitch
                v-model="form.s3_force_path_style"
                aria-label="Force Path Style"
                @click.stop
              />
            </div>
          </div>
        </section>
      </div>

      <!-- ==================== TAB 7: 版本与更新 ==================== -->
      <div v-show="activeTab === 'version'" class="sys-tab-panel">
        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('工作台版本与在线更新') }}</h2>
              <p>{{ tr('核对当前运行版本、Git 构建来源与远端最新发布状态；当本地版本与远端一致时不会弹出顶部升级提醒。') }}</p>
            </div>
            <div class="sys-version-header-actions">
              <span v-if="releaseCheckedAtText" class="sys-version-checked-at">
                {{ tr('上次检查：{p0}', { p0: releaseCheckedAtText }) }}
              </span>
              <AppButton
                variant="secondary"
                size="sm"
                type="button"
                data-test="check-release-btn"
                :loading="checkingRelease"
                @click="handleCheckRelease(true)"
              >
                <RefreshCw :size="14" />{{ tr('检查更新') }}
              </AppButton>
            </div>
          </header>

          <div class="sys-version-grid">
            <!-- Left: Installed Version -->
            <article class="sys-version-panel">
              <div class="sys-version-panel__eyebrow">{{ tr('当前运行版本') }}</div>
              <div class="sys-version-panel__hero">
                <strong class="sys-version-number">v{{ releaseStatusData?.installed || '3.0.0' }}</strong>
                <span class="sys-badge is-accent">
                  {{ releaseStatusData?.runtime?.mode === 'source' ? tr('源码 / Git 模式') : tr('正式发布包') }}
                </span>
                <span class="sys-badge is-neutral">
                  {{ releaseStatusData?.busy ? tr('后台任务执行中') : tr('后台任务空闲') }}
                </span>
              </div>
              <div
                v-if="releaseStatusData?.runtime?.branch || releaseStatusData?.runtime?.commit"
                class="sys-version-git-meta is-mono"
              >
                <GitBranch :size="13" />
                <span v-if="releaseStatusData?.runtime?.branch">{{ releaseStatusData.runtime.branch }}</span>
                <span v-if="releaseStatusData?.runtime?.commit">@ {{ releaseStatusData.runtime.commit }}</span>
              </div>
              <p v-if="releaseStatusData?.installed_summary" class="sys-version-summary">
                {{ locale === 'zh' ? releaseStatusData.installed_summary : (releaseStatusData.installed_summary_en || releaseStatusData.installed_summary) }}
              </p>
            </article>

            <!-- Right: Remote Latest & Upgrade Action -->
            <article
              class="sys-version-panel"
              :class="{
                'is-up-to-date': releaseStatusData?.latest && !releaseHasUpdate,
                'has-update': releaseHasUpdate,
              }"
            >
              <div class="sys-version-panel__eyebrow">{{ tr('远端版本状态') }}</div>

              <template v-if="!releaseStatusData?.latest">
                <p class="sys-version-summary">{{ tr('暂未获取到远端发布信息，可点击右上角「检查更新」重试。') }}</p>
              </template>

              <template v-else-if="!releaseHasUpdate">
                <div class="sys-version-status-title is-emerald">
                  <CheckCircle2 :size="18" />
                  <strong>{{ tr('当前已是最新版本') }} (v{{ releaseStatusData.installed }})</strong>
                </div>
                <p class="sys-version-summary">
                  {{ tr('当前运行版本与远端最新发布（v{p0}）一致，无需升级，页面顶部也不会弹出升级提示。', { p0: releaseStatusData.latest.version }) }}
                </p>
                <div class="sys-version-links">
                  <a
                    :href="releaseStatusData.latest.html_url || 'https://github.com/Anning01/novelvids/releases'"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="sys-inline-link"
                  >
                    {{ tr('查看发布记录') }}<ExternalLink :size="13" />
                  </a>
                </div>
              </template>

              <template v-else>
                <div class="sys-version-status-title is-amber">
                  <ArrowUpCircle :size="18" />
                  <strong>{{ tr('发现新版本 v{p0}', { p0: releaseStatusData.latest.version }) }}</strong>
                </div>
                <p class="sys-version-summary">
                  {{ locale === 'zh' ? releaseStatusData.latest.summary : releaseStatusData.latest.summary_en }}
                </p>
                <div v-if="canOnlineUpgrade" class="sys-version-actions">
                  <AppButton
                    variant="primary"
                    size="sm"
                    type="button"
                    :loading="upgradingRelease"
                    :disabled="Boolean(releaseStatusData.busy)"
                    @click="handleTriggerUpgrade"
                  >
                    {{ tr('立即在线升级至 v{p0}', { p0: releaseStatusData.latest.version }) }}
                  </AppButton>
                </div>
                <div v-else class="sys-version-source-hint">
                  <p>{{ tr('当前环境为本地 / Git 源码模式（或未启用主机容器更新服务），请通过 Git 拉取最新提交完成代码更新。') }}</p>
                  <a
                    href="https://github.com/Anning01/novelvids#在线升级"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="sys-inline-link"
                  >
                    {{ tr('查看升级指南') }}<ExternalLink :size="13" />
                  </a>
                </div>
              </template>
            </article>
          </div>
        </section>

        <section class="sys-card">
          <header class="sys-card__header">
            <div>
              <h2>{{ tr('更新提醒显示策略') }}</h2>
              <p>{{ tr('控制系统检测到更高版本时是否在工作台顶部展示横幅提醒。') }}</p>
            </div>
          </header>

          <div class="sys-toggle-grid">
            <div
              class="sys-toggle-tile"
              :class="{ 'is-active': form.release_banner_enabled }"
              @click="form.release_banner_enabled = !form.release_banner_enabled"
            >
              <div>
                <strong>{{ tr('开启顶部新版本提醒横幅') }}</strong>
                <p>{{ tr('默认关闭（源码部署环境始终静默不弹窗）；开启后当远端有更高发布版本时在工作台顶部提示。') }}</p>
              </div>
              <AppSwitch
                v-model="form.release_banner_enabled"
                :aria-label="tr('开启顶部新版本提醒横幅')"
                data-test="toggle-release-banner"
                @click.stop
              />
            </div>
          </div>
        </section>
      </div>

      <!-- Sticky Floating Save Dock -->
      <div class="sys-save-dock">
        <span>{{ tr('切换上方分类不会丢失未保存的修改') }}</span>
        <AppButton variant="primary" size="md" type="submit" :loading="saving" :disabled="r2DevDomainWarning">
          <Save :size="15" />{{ tr('保存系统设置') }}
        </AppButton>
      </div>
    </form>
  </main>
</template>

<style scoped>
.system-settings-page { min-height: 100%; padding: 28px 26px 88px; color: var(--app-text, #252937); background: var(--app-surface, #fff); }
.system-settings-header { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 20px; padding-bottom: 20px; margin-bottom: 18px; border-bottom: 1px solid var(--app-border, #e6e8ef); }
.system-settings-header > div:first-child { display: grid; gap: 5px; max-width: 720px; }
.system-settings-eyebrow { color: var(--app-accent, #5b5cf6); font-size: 9.5px; font-weight: 750; letter-spacing: .16em; }
.system-settings-title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.system-settings-header h1 { margin: 0; font-size: clamp(24px, 2.5vw, 30px); letter-spacing: -.025em; }
.sys-header-version-pill { display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 10px; border-radius: 999px; border: 1px solid rgb(16 185 129 / 28%); background: rgb(16 185 129 / 9%); color: #059669; font-size: 11.5px; font-weight: 650; cursor: pointer; transition: all .15s ease; }
.sys-header-version-pill:hover { border-color: rgb(16 185 129 / 48%); background: rgb(16 185 129 / 14%); }
.sys-header-version-pill.has-update { border-color: rgb(245 158 11 / 38%); background: rgb(245 158 11 / 11%); color: #b45309; }
.sys-header-version-pill__ver { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.sys-header-version-pill__state { padding-left: 6px; border-left: 1px solid currentColor; opacity: .88; }
.system-settings-header p { margin: 0; color: var(--app-text-muted, #848a9a); font-size: 12.5px; line-height: 1.6; }
.system-settings-header__actions { display: flex; align-items: center; gap: 10px; }

.sys-tabs-shell { position: sticky; top: 12px; z-index: 20; display: flex; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; gap: 6px; padding: 6px; margin-bottom: 20px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 14px; background: color-mix(in srgb, var(--app-surface-muted, #f6f7fb) 88%, transparent); backdrop-filter: blur(12px); }
.sys-tabs-shell::-webkit-scrollbar { display: none; }
.sys-tab-btn { flex: 1 0 auto; display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 38px; padding: 0 14px; border: 1px solid transparent; border-radius: 10px; background: transparent; color: var(--app-text-secondary, #575d6e); font-size: 12.5px; font-weight: 600; cursor: pointer; white-space: nowrap; transition: all .15s ease; }
.sys-tab-btn:hover { color: var(--app-text, #252937); background: color-mix(in srgb, var(--app-surface, #fff) 60%, transparent); }
.sys-tab-btn.is-active { color: var(--app-accent, #5b5cf6); background: var(--app-surface, #fff); border-color: color-mix(in srgb, var(--app-accent, #5b5cf6) 26%, var(--app-border, #e5e7ee)); box-shadow: 0 4px 14px rgb(37 41 57 / 6%); }

.sys-loading-state { display: grid; min-height: 240px; place-items: center; border: 1px dashed var(--app-border, #e5e7ee); border-radius: 14px; color: var(--app-text-muted, #848a9a); font-size: 13px; }
.sys-sections, .sys-tab-panel { display: grid; gap: 18px; }

.sys-card { display: grid; gap: 18px; padding: 20px 22px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 15px; background: var(--app-surface, #fff); box-shadow: 0 4px 16px rgb(37 41 57 / 3%); }
.sys-card__header { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 14px; padding-bottom: 14px; border-bottom: 1px solid var(--app-border, #eceef4); }
.sys-card__header h2 { margin: 0; font-size: 15.5px; color: var(--app-text, #252937); }
.sys-card__header p { margin: 4px 0 0; font-size: 12px; color: var(--app-text-muted, #848a9a); line-height: 1.55; }

.sys-grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 16px; }
.sys-grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px 16px; }
.is-span-2 { grid-column: span 2; }
.is-span-3 { grid-column: span 3; }

.sys-field { display: grid; gap: 6px; min-width: 0; }
.sys-field > span { font-size: 12px; font-weight: 600; color: var(--app-text-secondary, #525868); }
.sys-field > small { font-size: 11px; color: var(--app-text-muted, #8a90a0); line-height: 1.45; }
.sys-field input,
.sys-field select,
.sys-field textarea {
  width: 100%;
  min-width: 0;
  padding: 9px 12px;
  border: 1px solid var(--app-border, #dfe2ec);
  border-radius: 10px;
  background: var(--app-surface-muted, #f8f9fc);
  color: var(--app-text, #252937);
  font: inherit;
  font-size: 12.5px;
  transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease;
}
.sys-field input, .sys-field select { height: 38px; padding-block: 0; }
.sys-field textarea { line-height: 1.55; resize: vertical; }
.sys-field input:focus, .sys-field select:focus, .sys-field textarea:focus {
  outline: none;
  border-color: var(--app-accent, #5b5cf6);
  background: var(--app-surface, #fff);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent);
}
.sys-field :deep(.app-select) {
  width: 100%;
}
.sys-field :deep(.app-select__trigger) {
  min-height: 38px;
  height: 38px;
  padding: 0 12px;
  border: 1px solid var(--app-border, #dfe2ec);
  border-radius: 10px;
  background: var(--app-surface-muted, #f8f9fc);
  color: var(--app-text, #252937);
  font-size: 12.5px;
  box-shadow: none;
}
.sys-field :deep(.app-select__trigger:hover:not(:disabled)) {
  border-color: var(--app-border-strong, #d3d6e0);
  background: var(--app-surface-hover, #f0f1f6);
  color: var(--app-text, #252937);
}
.sys-field :deep(.app-select.is-open .app-select__trigger) {
  border-color: var(--app-accent, #5b5cf6);
  background: var(--app-surface, #fff);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent);
}
.sys-el-date-single {
  --el-color-primary: var(--app-accent, #5b5cf6);
  --el-bg-color: var(--app-surface-muted, #f8f9fc);
  --el-fill-color-blank: var(--app-surface-muted, #f8f9fc);
  --el-border-color: var(--app-border, #dfe2ec);
  --el-border-color-hover: var(--app-border-strong, #d3d6e0);
  --el-text-color-regular: var(--app-text, #252937);
  --el-text-color-placeholder: var(--app-text-muted, #8a90a0);
  width: 100%;
}
.sys-el-date-single :deep(.el-date-editor.el-input) {
  width: 100% !important;
  height: 38px;
}
.sys-el-date-single :deep(.el-input__wrapper) {
  width: 100%;
  height: 38px;
  padding: 0 12px;
  border-radius: 10px;
  background-color: var(--app-surface-muted, #f8f9fc);
  box-shadow: 0 0 0 1px var(--app-border, #dfe2ec) inset;
}
.sys-el-date-single :deep(.el-input__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--app-border-strong, #d3d6e0) inset;
}
.sys-el-date-single :deep(.el-input__wrapper.is-focus) {
  background-color: var(--app-surface, #fff);
  box-shadow:
    0 0 0 1px var(--app-accent, #5b5cf6) inset,
    0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent);
}
.sys-el-date-single :deep(.el-input__inner) {
  color: var(--app-text, #252937);
  font-size: 12.5px;
}
.is-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace !important; font-size: 12px !important; }

.sys-logo-editor { display: grid; grid-template-columns: 68px minmax(0, 1fr); align-items: center; gap: 16px; padding: 14px 16px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); }
.sys-logo-preview { display: grid; width: 68px; height: 68px; place-items: center; border-radius: 14px; border: 1px solid var(--app-border, #e5e7ee); background: var(--app-surface, #fff); overflow: hidden; }
.sys-logo-preview img { width: 48px; height: 48px; object-fit: contain; }
.sys-logo-controls { display: grid; gap: 6px; min-width: 0; }
.sys-logo-controls strong { font-size: 13px; }
.sys-logo-controls p { margin: 0; font-size: 11.5px; color: var(--app-text-muted, #848a9a); }
.sys-logo-inputs { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.sys-logo-inputs > input { flex: 1 1 240px; height: 34px; padding: 0 11px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 8px; background: var(--app-surface, #fff); color: inherit; font-size: 12px; }
.sys-upload-btn { display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 8px; background: var(--app-surface, #fff); color: var(--app-text, #252937); font-size: 12px; font-weight: 600; cursor: pointer; }
.sys-upload-btn:hover { border-color: var(--app-accent, #5b5cf6); color: var(--app-accent, #5b5cf6); }

.sys-switch { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; font-weight: 600; cursor: pointer; user-select: none; }
.sys-switch input { width: 16px; height: 16px; accent-color: var(--app-accent, #5b5cf6); cursor: pointer; }

.sys-agreement-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.sys-agreement-list, .sys-oauth-cards { display: grid; gap: 14px; }
.sys-subcard { display: grid; gap: 12px; padding: 15px 16px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); }
.sys-subcard__head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 12px; }
.sys-subcard__head strong { font-size: 13.5px; }
.sys-subcard__head p { margin: 3px 0 0; font-size: 11.5px; color: var(--app-text-muted, #848a9a); }
.sys-subcard__actions { display: flex; align-items: center; gap: 8px; }
.sys-inline-link { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; font-weight: 600; color: var(--app-accent, #5b5cf6); text-decoration: none; }
.sys-inline-link:hover { text-decoration: underline; }

.sys-addon-input { display: flex; align-items: center; border: 1px solid var(--app-border, #dfe2ec); border-radius: 10px; background: var(--app-surface, #fff); overflow: hidden; }
.sys-addon-input > span { padding: 0 10px; height: 38px; display: inline-flex; align-items: center; background: var(--app-surface-muted, #f1f3f8); color: var(--app-text-muted, #848a9a); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; border-right: 1px solid var(--app-border, #dfe2ec); white-space: nowrap; }
.sys-addon-input > input { border: 0 !important; border-radius: 0 !important; background: transparent !important; box-shadow: none !important; }

.sys-toggle-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
.sys-toggle-tile { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 13px 16px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); cursor: pointer; transition: border-color .15s ease, background-color .15s ease; }
.sys-toggle-tile:hover { border-color: var(--app-border-strong, #d3d6e0); }
.sys-toggle-tile.is-active { border-color: color-mix(in srgb, var(--app-accent, #5b5cf6) 34%, var(--app-border, #e5e7ee)); }
.sys-toggle-tile strong { display: block; font-size: 13px; color: var(--app-text, #252937); }
.sys-toggle-tile p { margin: 4px 0 0; font-size: 11.5px; color: var(--app-text-muted, #848a9a); line-height: 1.5; }

.sys-chip-box { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-height: 42px; padding: 6px 10px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 10px; background: var(--app-surface-muted, #f8f9fc); }
.sys-chip-box > input { flex: 1 1 200px; min-width: 140px; height: 28px; border: 0; outline: none; background: transparent; font-size: 12px; color: inherit; }
.sys-chip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 999px; background: var(--app-accent-soft, #eff0ff); color: var(--app-accent, #5b5cf6); font-size: 11.5px; font-weight: 600; }
.sys-chip button { border: 0; background: transparent; color: inherit; cursor: pointer; font-size: 13px; padding: 0 2px; line-height: 1; }

.sys-url-gen-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: center; }

.sys-test-mail-bar { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; padding: 12px 14px; border: 1px dashed var(--app-border, #dfe2ec); border-radius: 11px; background: var(--app-surface-muted, #f8f9fc); }
.sys-test-mail-bar > input { height: 34px; padding: 0 11px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 8px; background: var(--app-surface, #fff); color: inherit; font-size: 12.5px; }

.sys-template-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.sys-template-studio { display: grid; gap: 16px; }
.sys-template-selector-bar { display: grid; grid-template-columns: minmax(240px, 340px) minmax(0, 1fr); align-items: end; gap: 16px; padding: 12px 14px; border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); border: 1px solid var(--app-border, #e5e7ee); }
.sys-template-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.sys-template-meta p { margin: 0; font-size: 12px; color: var(--app-text-muted, #848a9a); }
.sys-badge { display: inline-flex; align-items: center; padding: 2px 9px; border-radius: 999px; font-size: 11px; font-weight: 650; }
.sys-badge.is-accent { color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); }
.sys-badge.is-neutral { color: var(--app-text-secondary, #575d6e); background: rgb(128 134 150 / 13%); }

.sys-template-split { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr); gap: 16px; align-items: start; }
.sys-template-editor-col { display: grid; gap: 12px; }
.sys-html-textarea { min-height: 360px; line-height: 1.5; }
.sys-placeholders-box { display: grid; gap: 8px; padding: 11px 13px; border-radius: 10px; background: var(--app-surface-muted, #f8f9fc); border: 1px solid var(--app-border, #e5e7ee); font-size: 11.5px; color: var(--app-text-secondary, #575d6e); }
.sys-placeholder-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.sys-placeholder-chip { display: inline-flex; align-items: center; gap: 4px; padding: 3px 9px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 999px; background: var(--app-surface, #fff); color: var(--app-accent, #5b5cf6); font-size: 11.5px; cursor: pointer; }
.sys-placeholder-chip:hover { border-color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); }

.sys-template-preview-col { display: grid; gap: 8px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; overflow: hidden; background: var(--app-surface-muted, #f8f9fc); }
.sys-preview-subject-bar { display: grid; gap: 2px; padding: 10px 14px; border-bottom: 1px solid var(--app-border, #e5e7ee); background: var(--app-surface, #fff); }
.sys-preview-subject-bar small { font-size: 10.5px; color: var(--app-text-muted, #848a9a); }
.sys-preview-subject-bar strong { font-size: 13px; color: var(--app-text, #252937); }
.sys-email-iframe { width: 100%; height: 465px; border: 0; background: #f4f4f5; }

.sys-driver-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; }
.sys-driver-card { position: relative; display: grid; align-content: start; gap: 6px; padding: 14px 15px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); cursor: pointer; transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease; }
.sys-driver-card input { position: absolute; top: 14px; right: 14px; accent-color: var(--app-accent, #5b5cf6); }
.sys-driver-card strong { padding-right: 22px; font-size: 13px; color: var(--app-text, #252937); }
.sys-driver-card p { margin: 0; font-size: 11.5px; line-height: 1.55; color: var(--app-text-muted, #848a9a); }
.sys-driver-card.is-selected { border-color: var(--app-accent, #5b5cf6); background: color-mix(in srgb, var(--app-accent, #5b5cf6) 5%, var(--app-surface, #fff)); box-shadow: 0 6px 18px rgb(91 92 246 / 10%); }

.sys-warning-banner { display: flex; align-items: flex-start; gap: 10px; padding: 11px 14px; border-radius: 10px; border: 1px solid rgb(245 158 11 / 42%); background: rgb(245 158 11 / 10%); color: #b45309; font-size: 12px; line-height: 1.55; }
.sys-checkbox-row { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--app-text-secondary, #575d6e); cursor: pointer; }
.sys-checkbox-row input { width: 16px; height: 16px; accent-color: var(--app-accent, #5b5cf6); }

.sys-version-header-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.sys-version-checked-at { font-size: 11.5px; color: var(--app-text-muted, #848a9a); }
.sys-version-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.sys-version-panel { display: grid; align-content: start; gap: 10px; padding: 18px 20px; border-radius: 13px; border: 1px solid var(--app-border, #e5e7ee); background: var(--app-surface-muted, #f8f9fc); }
.sys-version-panel.is-up-to-date { border-color: rgb(16 185 129 / 28%); background: color-mix(in srgb, #10b981 5%, var(--app-surface, #fff)); }
.sys-version-panel.has-update { border-color: rgb(245 158 11 / 36%); background: color-mix(in srgb, #f59e0b 6%, var(--app-surface, #fff)); }
.sys-version-panel__eyebrow { font-size: 11.5px; font-weight: 650; color: var(--app-text-muted, #848a9a); }
.sys-version-panel__hero { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.sys-version-number { font-size: 24px; font-weight: 780; letter-spacing: -.02em; color: var(--app-text, #252937); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.sys-version-git-meta { display: inline-flex; align-items: center; gap: 6px; width: fit-content; padding: 4px 10px; border-radius: 8px; border: 1px solid var(--app-border, #dfe2ec); background: var(--app-surface, #fff); color: var(--app-text-secondary, #575d6e); }
.sys-version-status-title { display: flex; align-items: center; gap: 7px; font-size: 15px; }
.sys-version-status-title.is-emerald { color: #059669; }
.sys-version-status-title.is-amber { color: #b45309; }
.sys-version-summary { margin: 0; font-size: 12.5px; line-height: 1.6; color: var(--app-text-secondary, #575d6e); }
.sys-version-links, .sys-version-actions { display: flex; align-items: center; gap: 10px; padding-top: 2px; }
.sys-version-source-hint { display: grid; gap: 6px; padding: 10px 12px; border-radius: 10px; border: 1px solid color-mix(in srgb, var(--app-accent, #5b5cf6) 24%, var(--app-border, #dfe2ec)); background: var(--app-surface, #fff); }
.sys-version-source-hint p { margin: 0; font-size: 12px; line-height: 1.55; color: var(--app-text-secondary, #575d6e); }

.sys-save-dock { position: sticky; bottom: 14px; z-index: 20; display: flex; align-items: center; justify-content: flex-end; gap: 14px; width: fit-content; margin-left: auto; padding: 8px 10px 8px 16px; border: 1px solid var(--app-border, #dfe2ec); border-radius: 999px; background: color-mix(in srgb, var(--app-surface, #fff) 92%, transparent); backdrop-filter: blur(12px); box-shadow: 0 12px 32px rgb(25 29 45 / 12%); }
.sys-save-dock > span { font-size: 11.5px; color: var(--app-text-muted, #848a9a); }

@media (max-width: 960px) {
  .sys-grid-2, .sys-grid-3, .sys-version-grid, .sys-template-split, .sys-template-selector-bar { grid-template-columns: minmax(0, 1fr); }
  .is-span-2, .is-span-3 { grid-column: span 1; }
}
</style>
