<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  CheckCircle2,
  ExternalLink,
  FileText,
  Printer,
  RefreshCw,
  ShieldCheck,
  UserCheck,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import { api, API_BASE } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { tr } from '@/i18n'
import type { PublicLegalDocumentItem, PublicLegalSoftwareInfo } from '@/types'

interface InlineSegment {
  kind: 'text' | 'strong' | 'code'
  text: string
}

interface ParsedBlock {
  kind: 'h1' | 'h2' | 'h3' | 'clause' | 'p' | 'ul'
  segments?: InlineSegment[]
  items?: InlineSegment[][]
  anchorId?: string
}

interface ParsedSection {
  id: string
  isIpHighlight: boolean
  heading?: InlineSegment[]
  blocks: ParsedBlock[]
}

const IP_KEYWORDS = ['知识产权', '权属']
const DATA_REQUEST_KEYWORDS = ['账号与数据', '联系方式', '权利申请']

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const loading = ref(true)
const errorText = ref('')
const logoFailed = ref(false)
const software = ref<PublicLegalSoftwareInfo>({
  site_name: '猫影短剧',
  site_short_name: '猫影',
  site_subtitle: 'NOVEL STUDIO',
  product_type: 'AI 漫剧与短剧全流程创作生产软件',
  capabilities: '故事与剧本改编、角色/场景资产设定、分镜设计、AI 图像生成、AI 配音音效与视频成片合成',
  ip_ownership_summary: '在法律法规规定允许的范围内，用户（制作者）使用本软件提交的输入内容及制作生成的全部漫剧、短剧、剧本、角色设定图、分镜、音频与视频成片的全部知识产权及财产权益均归属于制作者所有。',
  version: '3.9.0',
  site_url: '',
  site_logo: '/studio-logo.webp',
  contact_info: '',
  icp_beian: '',
  updated_at: '',
})
const documents = ref<PublicLegalDocumentItem[]>([])
const activeDocId = ref('terms')

const activeDocument = computed<PublicLegalDocumentItem | null>(() => (
  documents.value.find(doc => doc.id === activeDocId.value) ?? documents.value[0] ?? null
))

const creatorIdentityLabel = computed(() => {
  if (auth.enabled === true && auth.isLoggedIn && auth.user) {
    const nick = (auth.user.nickname || auth.user.username || '').trim()
    const uname = (auth.user.username || '').trim()
    const team = auth.membership?.team_name?.trim()
    const userPart = nick && uname && nick !== uname ? `${nick} (@${uname})` : (nick || uname)
    return team ? `${userPart} · ${team}` : userPart
  }
  return tr('本软件授权创作者 / 本地工作台制作者')
})

const softwareBadgeLabel = computed(() => (
  `${software.value.site_name} · AI 漫剧与短剧创作软件 · v${software.value.version}`
))

const standaloneLegalUrl = computed(() => {
  const slug = activeDocument.value?.id || 'terms'
  return `${API_BASE}/auth/legal/${encodeURIComponent(slug)}`
})

function parseInlineSegments(raw: string): InlineSegment[] {
  const segments: InlineSegment[] = []
  const pattern = /(\*\*(.+?)\*\*|`(.+?)`)/g
  let lastIndex = 0
  for (const match of raw.matchAll(pattern)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      segments.push({ kind: 'text', text: raw.slice(lastIndex, idx) })
    }
    if (match[2] !== undefined) {
      segments.push({ kind: 'strong', text: match[2] })
    } else if (match[3] !== undefined) {
      segments.push({ kind: 'code', text: match[3] })
    }
    lastIndex = idx + match[0].length
  }
  if (lastIndex < raw.length) {
    segments.push({ kind: 'text', text: raw.slice(lastIndex) })
  }
  return segments.length ? segments : [{ kind: 'text', text: raw }]
}

function parseMarkdownSections(md: string): ParsedSection[] {
  const sections: ParsedSection[] = []
  let current: ParsedSection = { id: 'intro', isIpHighlight: false, blocks: [] }
  let pendingList: InlineSegment[][] | null = null
  let sectionSeq = 0

  const flushList = () => {
    if (pendingList && pendingList.length) {
      current.blocks.push({ kind: 'ul', items: pendingList })
    }
    pendingList = null
  }

  for (const rawLine of (md || '').split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      continue
    }
    if (line.startsWith('## ')) {
      flushList()
      if (current.heading || current.blocks.length) {
        sections.push(current)
      }
      sectionSeq += 1
      const titleText = line.slice(3).trim()
      const isIp = IP_KEYWORDS.some(keyword => titleText.includes(keyword))
      const isDataReq = DATA_REQUEST_KEYWORDS.some(keyword => titleText.includes(keyword))
      current = {
        id: isIp ? 'ip-ownership' : (isDataReq ? 'account-data-requests' : `sec-${sectionSeq}`),
        isIpHighlight: isIp,
        heading: parseInlineSegments(titleText),
        blocks: [],
      }
      continue
    }
    if (line.startsWith('# ')) {
      flushList()
      current.blocks.push({ kind: 'h1', segments: parseInlineSegments(line.slice(2).trim()) })
      continue
    }
    if (line.startsWith('### ')) {
      flushList()
      current.blocks.push({ kind: 'h3', segments: parseInlineSegments(line.slice(4).trim()) })
      continue
    }
    if (/^\d+\.\d+\s+/.test(line)) {
      flushList()
      current.blocks.push({ kind: 'clause', segments: parseInlineSegments(line) })
      continue
    }
    if (/^(?:[-*]|\d+\.)\s+/.test(line)) {
      if (!pendingList) pendingList = []
      pendingList.push(parseInlineSegments(line.replace(/^(?:[-*]|\d+\.)\s+/, '')))
      continue
    }
    flushList()
    current.blocks.push({ kind: 'p', segments: parseInlineSegments(line) })
  }

  flushList()
  if (current.heading || current.blocks.length) {
    sections.push(current)
  }
  return sections
}

const parsedSections = computed<ParsedSection[]>(() => (
  parseMarkdownSections(activeDocument.value?.content_md || '')
))

const hasIpSectionInActiveDoc = computed(() => (
  parsedSections.value.some(sec => sec.isIpHighlight)
))

async function loadLegalDocuments() {
  loading.value = true
  errorText.value = ''
  try {
    const resp = await api.publicLegalDocuments()
    software.value = resp.data.software
    logoFailed.value = false
    documents.value = resp.data.documents || []
    const requestedDoc = typeof route.query.doc === 'string' ? route.query.doc.trim() : ''
    if (requestedDoc && documents.value.some(doc => doc.id === requestedDoc)) {
      activeDocId.value = requestedDoc
    } else if (documents.value.length && !documents.value.some(doc => doc.id === activeDocId.value)) {
      activeDocId.value = documents.value[0]!.id
    }
    if (route.query.section === 'ip') {
      await nextTick()
      scrollToIpClause()
    }
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : tr('读取服务协议失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

function selectDoc(docId: string) {
  activeDocId.value = docId
  void router.replace({ path: '/legal', query: docId === 'terms' ? {} : { doc: docId } })
}

async function scrollToIpClause() {
  if (!hasIpSectionInActiveDoc.value) {
    const termsDoc = documents.value.find(doc => doc.id === 'terms') ?? documents.value.find(doc => doc.id === 'ip-ownership')
    if (termsDoc) {
      activeDocId.value = termsDoc.id
      await nextTick()
    }
  }
  const el = document.getElementById('ip-ownership')
  if (el && typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}

function printPage() {
  if (typeof window !== 'undefined' && typeof window.print === 'function') {
    window.print()
  }
}

watch(() => route.query.doc, newDoc => {
  if (typeof newDoc === 'string' && documents.value.some(doc => doc.id === newDoc)) {
    activeDocId.value = newDoc
  }
})

onMounted(() => {
  void loadLegalDocuments()
})
</script>

<template>
  <main class="legal-page">
    <div class="legal-page__container">
      <!-- 软件产品信息与权属协议认证头卡（确保同一画面同时展示软件信息与明文权属约定） -->
      <section class="legal-software-card" :aria-label="tr('AI 制作软件信息与知识产权权属认证')">
        <div class="legal-software-card__header">
          <div class="legal-software-brand">
            <img
              v-if="software.site_logo && !logoFailed"
              :src="software.site_logo"
              alt=""
              class="legal-software-brand__logo"
              @error="logoFailed = true"
            />
            <div class="legal-software-brand__copy">
              <div class="legal-software-brand__title-row">
                <h1>{{ software.site_name }}</h1>
                <span class="legal-chip is-accent">{{ software.product_type }}</span>
                <span class="legal-chip">MIT License</span>
                <span class="legal-chip">v{{ software.version }}</span>
              </div>
              <p>{{ software.site_subtitle }} · {{ software.capabilities }}</p>
            </div>
          </div>

          <div class="legal-software-card__actions">
            <AppButton
              variant="secondary"
              size="sm"
              type="button"
              data-test="jump-ip-clause"
              @click="scrollToIpClause"
            >
              <ShieldCheck :size="14" />
              <span>{{ tr('直达第 9 条 · 知识产权归属') }}</span>
            </AppButton>
            <a
              :href="standaloneLegalUrl"
              target="_blank"
              rel="noopener noreferrer"
              class="legal-external-btn"
              data-test="open-standalone-legal"
            >
              <ExternalLink :size="14" />
              <span>{{ tr('独立协议页') }}</span>
            </a>
            <AppButton
              variant="ghost"
              size="sm"
              type="button"
              data-test="print-legal-doc"
              @click="printPage"
            >
              <Printer :size="14" />
              <span>{{ tr('打印 / 导出 PDF') }}</span>
            </AppButton>
          </div>
        </div>

        <div class="legal-software-grid">
          <div class="legal-software-meta">
            <span>{{ tr('AI 制作软件与开源许可') }}</span>
            <strong>{{ software.site_name }}（NovelVids · MIT 开源许可）</strong>
          </div>
          <div class="legal-software-meta">
            <span>{{ tr('当前使用账号 / 制作者') }}</span>
            <strong class="is-creator"><UserCheck :size="14" />{{ creatorIdentityLabel }}</strong>
          </div>
          <div class="legal-software-meta">
            <span>{{ tr('制作生成内容权属归属') }}</span>
            <strong class="is-verified"><CheckCircle2 :size="14" />{{ tr('明文约定全部知识产权归制作者所有') }}</strong>
          </div>
          <div class="legal-software-meta">
            <span>{{ tr('协议生效 / 更新日期') }}</span>
            <strong>{{ software.updated_at || '2026-12-31' }}<template v-if="software.site_url"> · {{ software.site_url }}</template></strong>
          </div>
        </div>

        <div class="legal-ip-banner" role="note">
          <ShieldCheck :size="16" class="legal-ip-banner__icon" aria-hidden="true" />
          <div>
            <strong>{{ tr('软件创作成果知识产权归属声明：') }}</strong>
            <span>{{ software.ip_ownership_summary }}</span>
          </div>
        </div>
      </section>

      <!-- 协议文档切换导航 -->
      <nav v-if="documents.length" class="legal-doc-tabs" :aria-label="tr('协议文档切换')">
        <button
          v-for="doc in documents"
          :key="doc.id"
          type="button"
          class="legal-doc-tab"
          :class="{ 'is-active': doc.id === activeDocument?.id }"
          :aria-pressed="doc.id === activeDocument?.id"
          :data-test="`legal-tab-${doc.id}`"
          @click="selectDoc(doc.id)"
        >
          <FileText :size="14" aria-hidden="true" />
          <span>{{ doc.title }}</span>
        </button>
      </nav>

      <!-- 加载态 / 错误态 / 空态 -->
      <section v-if="loading" class="legal-state-card" aria-live="polite">
        <RefreshCw :size="18" class="is-spinning" aria-hidden="true" />
        <span>{{ tr('正在加载软件服务协议与知识产权条款…') }}</span>
      </section>

      <section v-else-if="errorText" class="legal-state-card is-error" role="alert">
        <p>{{ errorText }}</p>
        <AppButton variant="secondary" size="sm" type="button" @click="loadLegalDocuments">
          <RefreshCw :size="14" />
          <span>{{ tr('重新加载') }}</span>
        </AppButton>
      </section>

      <section v-else-if="!activeDocument" class="legal-state-card">
        <p>{{ tr('暂无已发布的协议文档') }}</p>
      </section>

      <!-- 协议正文卡片 -->
      <article v-else class="legal-document-card">
        <div class="legal-document-card__meta">
          <span>{{ software.site_name }}（v{{ software.version }}）</span>
          <span aria-hidden="true">·</span>
          <span>《{{ activeDocument.title }}》</span>
          <template v-if="software.updated_at">
            <span aria-hidden="true">·</span>
            <span>{{ tr('更新日期：') }}{{ software.updated_at }}</span>
          </template>
          <template v-if="software.contact_info">
            <span aria-hidden="true">·</span>
            <span>{{ software.contact_info }}</span>
          </template>
        </div>

        <section
          v-for="sec in parsedSections"
          :id="sec.id"
          :key="sec.id"
          class="legal-section"
          :class="{ 'is-ip-highlight': sec.isIpHighlight }"
        >
          <div v-if="sec.heading" class="legal-section__head">
            <h2>
              <template v-for="(seg, sIdx) in sec.heading" :key="sIdx">
                <strong v-if="seg.kind === 'strong'">{{ seg.text }}</strong>
                <code v-else-if="seg.kind === 'code'">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </h2>
            <span v-if="sec.isIpHighlight" class="legal-section__software-tag">
              {{ softwareBadgeLabel }}
            </span>
          </div>

          <template v-for="(block, bIdx) in sec.blocks" :key="bIdx">
            <h1 v-if="block.kind === 'h1'" class="legal-doc-h1">
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.kind === 'strong'">{{ seg.text }}</strong>
                <code v-else-if="seg.kind === 'code'">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </h1>

            <h3 v-else-if="block.kind === 'h3'" class="legal-doc-h3">
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.kind === 'strong'">{{ seg.text }}</strong>
                <code v-else-if="seg.kind === 'code'">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </h3>

            <ul v-else-if="block.kind === 'ul'" class="legal-doc-list">
              <li v-for="(item, iIdx) in block.items" :key="iIdx">
                <template v-for="(seg, sIdx) in item" :key="sIdx">
                  <strong v-if="seg.kind === 'strong'">{{ seg.text }}</strong>
                  <code v-else-if="seg.kind === 'code'">{{ seg.text }}</code>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </li>
            </ul>

            <p v-else :class="{ 'is-clause': block.kind === 'clause' }">
              <template v-for="(seg, sIdx) in block.segments" :key="sIdx">
                <strong v-if="seg.kind === 'strong'">{{ seg.text }}</strong>
                <code v-else-if="seg.kind === 'code'">{{ seg.text }}</code>
                <template v-else>{{ seg.text }}</template>
              </template>
            </p>
          </template>
        </section>
      </article>
    </div>
  </main>
</template>

<style scoped>
.legal-page {
  min-height: 100%;
  padding: 24px 24px 72px;
  background: var(--app-surface-muted, #f6f7fb);
  color: var(--app-text, #1f2432);
}

.legal-page__container {
  max-width: 960px;
  margin: 0 auto;
  display: grid;
  gap: 16px;
}

.legal-software-card {
  display: grid;
  gap: 14px;
  padding: 20px 22px;
  border: 1px solid var(--app-border, #e3e6ef);
  border-radius: 15px;
  background: var(--app-surface, #fff);
  box-shadow: 0 6px 20px rgb(15 23 42 / 4%);
}

.legal-software-card__header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--app-border, #e3e6ef);
}

.legal-software-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.legal-software-brand__logo {
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  border-radius: 11px;
  object-fit: cover;
  border: 1px solid var(--app-border, #e3e6ef);
}

.legal-software-brand__copy {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.legal-software-brand__title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.legal-software-brand__title-row h1 {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: var(--app-text);
  line-height: 1.3;
}

.legal-software-brand__copy p {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 12px;
  line-height: 1.5;
}

.legal-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
}

.legal-chip.is-accent {
  border-color: color-mix(in srgb, var(--app-accent) 28%, transparent);
  background: var(--app-accent-soft);
  color: var(--app-accent);
}

.legal-software-card__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.legal-external-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}

.legal-external-btn:hover {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.legal-external-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.legal-software-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 10px 18px;
}

.legal-software-meta {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.legal-software-meta > span {
  font-size: 11px;
  color: var(--app-text-muted);
}

.legal-software-meta > strong {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--app-text);
  overflow-wrap: anywhere;
}

.legal-software-meta > strong.is-creator {
  color: var(--app-accent);
}

.legal-software-meta > strong.is-verified {
  color: color-mix(in srgb, #10b981 80%, var(--app-text));
}

.legal-ip-banner {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 11px 14px;
  border-radius: 11px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent-soft) 65%, var(--app-surface));
  color: var(--app-text);
  font-size: 12.5px;
  line-height: 1.65;
}

.legal-ip-banner__icon {
  flex: 0 0 auto;
  margin-top: 3px;
  color: var(--app-accent);
}

.legal-doc-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.legal-doc-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 14px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-weight: 550;
  cursor: pointer;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}

.legal-doc-tab:hover {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}

.legal-doc-tab:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.legal-doc-tab.is-active {
  border-color: var(--app-accent);
  background: var(--app-accent);
  color: #fff;
  font-weight: 650;
}

.legal-state-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 180px;
  padding: 28px;
  border: 1px solid var(--app-border);
  border-radius: 15px;
  background: var(--app-surface);
  color: var(--app-text-muted);
  font-size: 13px;
}

.legal-state-card.is-error {
  border-color: color-mix(in srgb, var(--app-danger, #ef4444) 32%, var(--app-border));
  color: var(--app-danger, #ef4444);
}

.is-spinning {
  animation: legal-spin 1s linear infinite;
}

@keyframes legal-spin {
  to { transform: rotate(360deg); }
}

.legal-document-card {
  padding: 30px 34px;
  border: 1px solid var(--app-border, #e3e6ef);
  border-radius: 15px;
  background: var(--app-surface, #fff);
  box-shadow: 0 6px 20px rgb(15 23 42 / 4%);
  line-height: 1.82;
}

.legal-document-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 20px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--app-border);
  color: var(--app-text-muted);
  font-size: 12px;
}

.legal-doc-h1 {
  margin: 0 0 12px;
  font-size: 22px;
  font-weight: 750;
  color: var(--app-text);
  line-height: 1.35;
}

.legal-section + .legal-section {
  margin-top: 22px;
}

.legal-section__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.legal-section__head h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
  color: var(--app-text);
  line-height: 1.4;
}

.legal-section__software-tag {
  padding: 2px 10px;
  border-radius: 999px;
  border: 1px solid var(--app-border);
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 600;
}

.legal-section.is-ip-highlight {
  margin: 24px -14px;
  padding: 18px 18px 8px;
  border: 1.5px solid color-mix(in srgb, #ef4444 78%, var(--app-text));
  border-radius: 13px;
  background: rgb(239 68 68 / 6%);
  scroll-margin-top: 76px;
}

.legal-doc-h3 {
  margin: 16px 0 8px;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--app-text);
}

.legal-section p,
.legal-doc-list li {
  margin: 0 0 11px;
  color: var(--app-text-secondary);
  font-size: 14px;
  overflow-wrap: anywhere;
}

.legal-section p.is-clause {
  text-align: justify;
}

.legal-section strong,
.legal-doc-list strong {
  color: var(--app-text);
  font-weight: 650;
}

.legal-section code,
.legal-doc-list code {
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-size: 12.5px;
}

.legal-doc-list {
  margin: 0 0 12px;
  padding-left: 20px;
}

@media (max-width: 680px) {
  .legal-page { padding: 16px 14px 48px; }
  .legal-document-card { padding: 20px 18px; }
  .legal-section.is-ip-highlight { margin-inline: -8px; padding-inline: 12px; }
}

@media print {
  .legal-software-card__actions,
  .legal-doc-tabs {
    display: none !important;
  }
  .legal-page {
    padding: 0;
    background: #fff;
  }
  .legal-software-card,
  .legal-document-card {
    box-shadow: none;
  }
}
</style>
