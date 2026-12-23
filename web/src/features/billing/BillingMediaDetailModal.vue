<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertCircle,
  Check,
  Clock,
  Copy,
  Download,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Layers,
  Sparkles,
  Volume2,
  X,
} from 'lucide-vue-next'
import { mediaUrl } from '@/api'
import { tr } from '@/i18n'
import { costSourceLabel, formatTokens, money, recordCost, recordStatus, usageLabel } from './recordDisplay'
import type { BillingRecord } from '@/types'

const props = defineProps<{
  record: BillingRecord | null
  projectName: string
  showSource?: boolean
  platformConsole?: boolean
}>()

const emit = defineEmits<{
  close: []
}>()

const activeImageIdx = ref(0)
const videoCompareSource = ref<'result' | 'source'>('result')
const copiedField = ref<'task' | 'prompt' | 'error' | ''>('')

watch(
  () => props.record?.id,
  () => {
    activeImageIdx.value = 0
    videoCompareSource.value = 'result'
    copiedField.value = ''
  },
)

const mediaUrls = computed(() => (props.record?.media_urls ?? []).filter(Boolean))

const hasVideoPreview = computed(
  () => Boolean(props.record && props.record.preview_kind === 'video' && mediaUrls.value.length > 0),
)
const hasImagePreview = computed(
  () => Boolean(props.record && props.record.preview_kind === 'image' && mediaUrls.value.length > 0),
)
const hasAudioPreview = computed(
  () => Boolean(props.record && props.record.preview_kind === 'audio' && mediaUrls.value.length > 0),
)
const hasMediaStage = computed(() => hasVideoPreview.value || hasImagePreview.value || hasAudioPreview.value)

const resolvedVideoSrc = computed(() => {
  if (!hasVideoPreview.value) return ''
  if (videoCompareSource.value === 'source' && props.record?.source_media_url) {
    return mediaUrl(props.record.source_media_url)
  }
  return mediaUrl(mediaUrls.value[0] || '')
})

const resolvedImageSrc = computed(() => {
  if (!hasImagePreview.value) return ''
  const target = mediaUrls.value[activeImageIdx.value] ?? mediaUrls.value[0] ?? ''
  return mediaUrl(target)
})

const resolvedAudioSrc = computed(() => {
  if (!hasAudioPreview.value) return ''
  return mediaUrl(mediaUrls.value[0] || '')
})

const fullTaskId = computed(() => {
  const r = props.record
  if (!r) return '—'
  return r.task_display_id || r.ai_task_id || (r.conversation_id ? `conv-${r.conversation_id}` : `rec-${r.id}`)
})

const submittedAtText = computed(() => {
  const r = props.record
  if (!r) return '—'
  return r.submitted_at || r.created_at || '—'
})

const finishedAtText = computed(() => {
  const r = props.record
  if (!r) return '—'
  if (r.finished_at) return r.finished_at
  if ([1, 2, 6].includes(r.status)) return tr('执行中…')
  return r.updated_at || r.created_at || '—'
})

const progressValue = computed(() => {
  const r = props.record
  if (!r) return 0
  if (typeof r.progress === 'number') return Math.max(0, Math.min(100, r.progress))
  return r.status === 3 ? 100 : [1, 2, 6].includes(r.status) ? 45 : 0
})

const tokenChips = computed(() => {
  const u = props.record?.usage || {}
  const inTok = Number(u.input_tokens || 0)
  const outTok = Number(u.output_tokens || 0)
  const cacheTok = Number(u.cache_read_tokens || 0)
  if (!inTok && !outTok && !cacheTok) return []
  const list = [
    { label: tr('输入 Token'), value: formatTokens(inTok) },
    { label: tr('输出 Token'), value: formatTokens(outTok) },
  ]
  if (cacheTok > 0) {
    list.push({ label: tr('缓存命中'), value: formatTokens(cacheTok) })
  }
  return list
})

function modalityLabel(value: string): string {
  const map: Record<string, string> = {
    text: tr('文本模型'),
    image: tr('生图模型'),
    video: tr('视频模型'),
    media_processing: tr('画质增强'),
    asr: tr('语音识别'),
    voice_design: tr('音色设计'),
    remove_watermark: tr('AI去水印'),
    remove_subtitles: tr('AI去字幕'),
    audio_enhancement: tr('音频增强'),
    drama_dubbing: tr('短剧出海'),
  }
  return map[value] || value
}

function taskLabel(value: number): string {
  const map: Record<number, string> = {
    1: tr('提取'),
    2: tr('参考图'),
    3: tr('分镜'),
    4: tr('视频'),
    5: tr('项目分析'),
    6: tr('重制'),
    7: tr('创作助手'),
    8: tr('画质增强'),
    9: tr('语音识别'),
    12: tr('音色设计'),
    13: tr('AI去水印'),
    14: tr('AI去字幕'),
    15: tr('音频质感增强'),
    16: tr('短剧出海翻译'),
  }
  return map[value] || tr('任务 {p0}', { p0: value })
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  if (seconds < 1) return tr('{p0} 毫秒', { p0: Math.round(seconds * 1000) })
  if (seconds < 60) return tr('{p0} 秒', { p0: seconds.toFixed(1) })
  const rounded = Math.round(seconds)
  return tr('{p0} 分 {p1} 秒', { p0: Math.floor(rounded / 60), p1: rounded % 60 })
}

async function copyText(value: string, kind: 'task' | 'prompt' | 'error') {
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    copiedField.value = kind
    setTimeout(() => {
      if (copiedField.value === kind) copiedField.value = ''
    }, 1600)
  } catch {
    // ignore clipboard restrictions
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && props.record) {
    event.stopPropagation()
    emit('close')
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <Transition name="billing-modal-fade">
      <div
        v-if="record"
        class="billing-detail-overlay"
        role="dialog"
        aria-modal="true"
        :aria-label="tr('任务计费与本地结果预览')"
        data-test="billing-detail-modal"
        @click.self="emit('close')"
      >
        <div class="billing-detail-dialog" :class="{ 'is-wide': hasMediaStage }">
          <!-- Top Bar -->
          <header class="detail-dialog-header">
            <div class="detail-dialog-header__left">
              <span class="detail-modality-pill" :data-kind="record.billing_type">
                <Film v-if="record.billing_type === 'video' || hasVideoPreview" :size="13" />
                <ImageIcon v-else-if="record.billing_type === 'image'" :size="13" />
                <Volume2 v-else-if="record.billing_type === 'asr' || record.billing_type === 'voice_design'" :size="13" />
                <Sparkles v-else :size="13" />
                {{ modalityLabel(record.billing_type) }}
              </span>
              <h3>{{ record.model_name || record.model }}</h3>
              <span class="detail-task-tag">{{ taskLabel(record.task_type) }}</span>
            </div>
            <button
              type="button"
              class="detail-close-btn"
              :aria-label="tr('关闭详情')"
              data-test="close-billing-detail"
              @click="emit('close')"
            >
              <X :size="17" />
            </button>
          </header>

          <div class="detail-dialog-body" :class="{ 'has-media': hasMediaStage }">
            <!-- Left / Top Media Preview Stage -->
            <section v-if="hasMediaStage" class="detail-media-stage">
              <!-- Video Player -->
              <template v-if="hasVideoPreview">
                <div class="detail-media-toolbar">
                  <div v-if="record.source_media_url" class="detail-compare-switch" role="group">
                    <button
                      type="button"
                      :class="{ 'is-active': videoCompareSource === 'result' }"
                      @click="videoCompareSource = 'result'"
                    >
                      {{ tr('处理后成片') }}
                    </button>
                    <button
                      type="button"
                      :class="{ 'is-active': videoCompareSource === 'source' }"
                      @click="videoCompareSource = 'source'"
                    >
                      {{ tr('处理前原片') }}
                    </button>
                  </div>
                  <span v-else class="detail-media-caption">{{ tr('本地缓存视频直连预览') }}</span>

                  <div class="detail-media-actions">
                    <a :href="resolvedVideoSrc" target="_blank" rel="noopener noreferrer" class="detail-media-link">
                      <ExternalLink :size="13" />{{ tr('新窗口播放') }}
                    </a>
                    <a :href="resolvedVideoSrc" download class="detail-media-link">
                      <Download :size="13" />{{ tr('下载本地视频') }}
                    </a>
                  </div>
                </div>

                <div class="detail-video-frame">
                  <video
                    :key="resolvedVideoSrc"
                    :src="resolvedVideoSrc"
                    controls
                    autoplay
                    playsinline
                    preload="metadata"
                    data-test="billing-local-video-player"
                  />
                </div>
              </template>

              <!-- Image Lightbox -->
              <template v-else-if="hasImagePreview">
                <div class="detail-media-toolbar">
                  <span class="detail-media-caption">
                    {{ tr('本地生成图片预览') }}
                    <template v-if="mediaUrls.length > 1"> ({{ activeImageIdx + 1 }} / {{ mediaUrls.length }})</template>
                  </span>
                  <div class="detail-media-actions">
                    <a :href="resolvedImageSrc" target="_blank" rel="noopener noreferrer" class="detail-media-link">
                      <ExternalLink :size="13" />{{ tr('查看原图') }}
                    </a>
                    <a :href="resolvedImageSrc" download class="detail-media-link">
                      <Download :size="13" />{{ tr('下载图片') }}
                    </a>
                  </div>
                </div>

                <div class="detail-image-frame">
                  <img
                    :src="resolvedImageSrc"
                    :alt="record.model_name || record.model"
                    data-test="billing-local-image-preview"
                  />
                </div>

                <div v-if="mediaUrls.length > 1" class="detail-thumb-strip">
                  <button
                    v-for="(imgUrl, idx) in mediaUrls"
                    :key="imgUrl"
                    type="button"
                    class="detail-thumb-btn"
                    :class="{ 'is-active': idx === activeImageIdx }"
                    @click="activeImageIdx = idx"
                  >
                    <img :src="mediaUrl(imgUrl)" :alt="`#${idx + 1}`" />
                  </button>
                </div>
              </template>

              <!-- Audio Player -->
              <template v-else-if="hasAudioPreview">
                <div class="detail-audio-card">
                  <Volume2 :size="24" />
                  <div>
                    <strong>{{ tr('本地音频结果试听') }}</strong>
                    <audio :src="resolvedAudioSrc" controls />
                  </div>
                </div>
              </template>
            </section>

            <!-- Right / Main Task & Cost Metadata Sheet -->
            <section class="detail-meta-sheet">
              <!-- Cost & Progress Highlight Hero -->
              <div class="detail-receipt-hero">
                <div class="detail-receipt-hero__cost">
                  <span>{{ tr('本次计费金额') }}</span>
                  <strong>{{ recordCost(record) }}</strong>
                  <small v-if="record.balance_after != null">
                    {{ tr('扣后余额') }} {{ money(Number(record.balance_after), record.currency) }}
                  </small>
                </div>
                <div class="detail-receipt-hero__status">
                  <span
                    class="detail-status-pill"
                    :class="{
                      'is-ok': record.status === 3 && record.settlement_status !== 'pending',
                      'is-run': [1, 2, 6].includes(record.status) || record.settlement_status === 'pending',
                      'is-err': [4, 5].includes(record.status),
                    }"
                  >
                    {{ recordStatus(record) }} · {{ progressValue }}%
                  </span>
                  <div class="detail-progress-bar">
                    <div
                      class="detail-progress-fill"
                      :class="{
                        'is-ok': record.status === 3,
                        'is-err': [4, 5].includes(record.status),
                      }"
                      :style="{ width: `${progressValue}%` }"
                    />
                  </div>
                </div>
              </div>

              <!-- Key-Value Grid -->
              <div class="detail-kv-grid">
                <div class="detail-kv-item is-span-2">
                  <span>{{ tr('任务 ID') }}</span>
                  <div class="detail-copy-row">
                    <code class="detail-mono">{{ fullTaskId }}</code>
                    <button type="button" class="detail-inline-copy" @click="copyText(fullTaskId, 'task')">
                      <component :is="copiedField === 'task' ? Check : Copy" :size="13" />
                      {{ copiedField === 'task' ? tr('已复制') : tr('复制') }}
                    </button>
                  </div>
                </div>

                <div class="detail-kv-item">
                  <span>{{ tr('归属项目') }}</span>
                  <strong>{{ projectName }}</strong>
                </div>

                <div class="detail-kv-item">
                  <span>{{ tr('所属渠道分组') }}</span>
                  <strong class="detail-group-text">
                    <Layers :size="13" />{{ record.group_name || tr('自有 / 未分组模型') }}
                  </strong>
                </div>

                <div class="detail-kv-item">
                  <span>{{ tr('提交时间') }}</span>
                  <strong class="detail-mono">{{ submittedAtText }}</strong>
                </div>

                <div class="detail-kv-item">
                  <span>{{ tr('完成时间') }}</span>
                  <strong class="detail-mono">{{ finishedAtText }}</strong>
                </div>

                <div class="detail-kv-item">
                  <span>{{ tr('任务总耗时') }}</span>
                  <strong class="detail-duration-badge">
                    <Clock :size="13" />{{ formatDuration(record.duration_seconds) }}
                  </strong>
                </div>

                <div v-if="showSource" class="detail-kv-item">
                  <span>{{ tr('扣费来源') }}</span>
                  <strong>{{ costSourceLabel(record.cost_source) }}</strong>
                </div>

                <div class="detail-kv-item is-span-2">
                  <span>{{ tr('用量明细') }}</span>
                  <strong>{{ usageLabel(record) }}</strong>
                  <div v-if="tokenChips.length" class="detail-token-chips">
                    <span v-for="chip in tokenChips" :key="chip.label">
                      {{ chip.label }}: <b>{{ chip.value }}</b>
                    </span>
                  </div>
                </div>
              </div>

              <!-- Prompt Preview -->
              <div v-if="record.prompt_preview" class="detail-prompt-card">
                <div class="detail-prompt-card__head">
                  <span>{{ tr('生成提示词摘要') }}</span>
                  <button type="button" class="detail-inline-copy" @click="copyText(record.prompt_preview, 'prompt')">
                    <component :is="copiedField === 'prompt' ? Check : Copy" :size="12" />
                    {{ copiedField === 'prompt' ? tr('已复制') : tr('复制提示词') }}
                  </button>
                </div>
                <p>{{ record.prompt_preview }}</p>
              </div>

              <!-- Error Alert -->
              <div v-if="record.error_message" class="detail-error-card" data-test="detail-error-card" role="alert">
                <div class="detail-error-card__head">
                  <div class="detail-error-card__title">
                    <AlertCircle :size="15" />
                    <div>
                      <strong>{{ tr('失败原因详情') }}</strong>
                      <small>{{ tr('错误消息') }}</small>
                    </div>
                  </div>
                  <button
                    type="button"
                    class="detail-inline-copy is-error"
                    data-test="copy-error-btn"
                    :aria-label="tr('复制错误信息')"
                    @click="copyText(record.error_message, 'error')"
                  >
                    <component :is="copiedField === 'error' ? Check : Copy" :size="12" />
                    {{ copiedField === 'error' ? tr('已复制') : tr('复制错误信息') }}
                  </button>
                </div>
                <p class="detail-error-card__body">{{ record.error_message }}</p>
              </div>
            </section>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.billing-detail-overlay {
  position: fixed;
  inset: 0;
  z-index: 2600;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(12 15 26 / 58%);
  backdrop-filter: blur(8px);
}

.billing-detail-dialog {
  width: min(580px, 100%);
  max-height: min(88vh, 860px);
  display: flex;
  flex-direction: column;
  border-radius: 20px;
  border: 1px solid var(--app-border, #e5e7ef);
  background: var(--app-surface, #fff);
  color: var(--app-text, #1f2330);
  box-shadow: 0 28px 80px rgb(10 13 24 / 32%);
  overflow: hidden;
}

.billing-detail-dialog.is-wide {
  width: min(1040px, 100%);
}

.detail-dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 15px 20px;
  border-bottom: 1px solid var(--app-border, #eceef4);
  background: var(--app-surface, #ffffff);
}

.detail-dialog-header__left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.detail-dialog-header h3 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  letter-spacing: -.01em;
}

.detail-modality-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 650;
  color: #5b5cf6;
  background: rgb(91 92 246 / 11%);
}
.detail-modality-pill[data-kind='video'] { color: #7c3aed; background: rgb(124 58 237 / 12%); }
.detail-modality-pill[data-kind='image'] { color: #0284c7; background: rgb(14 165 233 / 12%); }
.detail-modality-pill[data-kind='text'] { color: #059669; background: rgb(16 185 129 / 12%); }
.detail-modality-pill[data-kind='media_processing'],
.detail-modality-pill[data-kind='remove_watermark'],
.detail-modality-pill[data-kind='remove_subtitles'] { color: #d97706; background: rgb(245 158 11 / 14%); }

.detail-task-tag {
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 11px;
  color: var(--app-text-secondary, #5a6072);
  background: var(--app-surface-muted, #f3f4f8);
}

.detail-close-btn {
  display: grid;
  width: 32px;
  height: 32px;
  place-items: center;
  border-radius: 9px;
  border: 0;
  background: transparent;
  color: var(--app-text-muted, #848a9a);
  cursor: pointer;
  transition: background-color .15s ease, color .15s ease;
}
.detail-close-btn:hover {
  background: var(--app-surface-muted, #f3f4f8);
  color: var(--app-text, #1f2330);
}

.detail-dialog-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  overflow-y: auto;
}
.detail-dialog-body.has-media {
  grid-template-columns: minmax(0, 1.14fr) minmax(305px, 0.88fr);
}

.detail-media-stage {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px;
  background: var(--app-canvas, #f8f9fc);
  color: var(--app-text, #303442);
  border-right: 1px solid var(--app-border, #e3e5ec);
}

.detail-media-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.detail-media-caption {
  font-size: 12px;
  font-weight: 650;
  color: var(--app-text-secondary, #656b7b);
}

.detail-compare-switch {
  display: inline-flex;
  padding: 3px;
  border-radius: 9px;
  background: var(--app-surface-muted, #f2f3f7);
  border: 1px solid var(--app-border, #e3e5ec);
}
.detail-compare-switch button {
  padding: 4px 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-secondary, #656b7b);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all .15s ease;
}
.detail-compare-switch button.is-active {
  background: var(--app-surface, #fff);
  color: var(--app-accent, #5b5cf6);
  box-shadow: 0 2px 6px rgb(20 24 38 / 8%);
}

.detail-media-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.detail-media-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 10px;
  border-radius: 8px;
  border: 1px solid var(--app-border, #e3e5ec);
  background: var(--app-surface, #fff);
  color: var(--app-text-secondary, #656b7b);
  font-size: 11.5px;
  font-weight: 600;
  text-decoration: none;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}
.detail-media-link:hover {
  border-color: var(--app-accent, #5b5cf6);
  color: var(--app-accent, #5b5cf6);
  background: var(--app-surface-hover, #f0f1f6);
}

.detail-video-frame,
.detail-image-frame {
  flex: 1;
  min-height: 280px;
  max-height: 520px;
  display: grid;
  place-items: center;
  padding: 10px;
  border-radius: 14px;
  background: var(--app-surface, #fff);
  border: 1px solid var(--app-border, #e3e5ec);
  box-shadow: 0 6px 20px rgb(20 24 38 / 4%);
  overflow: hidden;
}

.detail-video-frame {
  padding: 0;
  background: var(--app-surface-muted, #f2f3f7);
}

.detail-video-frame video {
  width: 100%;
  max-height: 500px;
  object-fit: contain;
  outline: none;
}

.detail-image-frame img {
  max-width: 100%;
  max-height: 480px;
  border-radius: 8px;
  object-fit: contain;
}

.detail-thumb-strip {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 2px;
}
.detail-thumb-btn {
  width: 54px;
  height: 54px;
  padding: 0;
  border-radius: 8px;
  border: 2px solid var(--app-border, #e3e5ec);
  overflow: hidden;
  cursor: pointer;
  background: var(--app-surface, #fff);
  opacity: .76;
  transition: border-color .15s ease, opacity .15s ease;
}
.detail-thumb-btn.is-active {
  border-color: var(--app-accent, #5b5cf6);
  opacity: 1;
}
.detail-thumb-btn img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.detail-audio-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 20px;
  border-radius: 13px;
  border: 1px solid var(--app-border, #e3e5ec);
  background: var(--app-surface, #fff);
}
.detail-audio-card > div {
  flex: 1;
  display: grid;
  gap: 10px;
}
.detail-audio-card audio {
  width: 100%;
}

.detail-meta-sheet {
  display: grid;
  align-content: start;
  gap: 16px;
  padding: 20px;
}

.detail-receipt-hero {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 15px 16px;
  border-radius: 14px;
  background: linear-gradient(135deg, color-mix(in srgb, #5b5cf6 9%, var(--app-surface-muted, #f6f7fb)), var(--app-surface-muted, #f6f7fb));
  border: 1px solid color-mix(in srgb, #5b5cf6 20%, var(--app-border, #e5e7ef));
}

.detail-receipt-hero__cost {
  display: grid;
  gap: 3px;
}
.detail-receipt-hero__cost span {
  font-size: 11px;
  font-weight: 600;
  color: var(--app-text-muted, #848a9a);
}
.detail-receipt-hero__cost strong {
  font-size: 24px;
  font-weight: 780;
  letter-spacing: -.02em;
  font-variant-numeric: tabular-nums;
  color: var(--app-text, #1f2330);
}
.detail-receipt-hero__cost small {
  font-size: 11px;
  color: var(--app-text-secondary, #5a6072);
}

.detail-receipt-hero__status {
  display: grid;
  justify-items: end;
  gap: 7px;
  min-width: 130px;
}
.detail-status-pill {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 650;
  background: var(--app-surface, #fff);
  color: var(--app-text-secondary, #5a6072);
}
.detail-status-pill.is-ok { color: #059669; background: rgb(16 185 129 / 13%); }
.detail-status-pill.is-run { color: #4f46e5; background: rgb(99 102 241 / 13%); }
.detail-status-pill.is-err { color: #dc2626; background: rgb(239 68 68 / 13%); }

.detail-progress-bar {
  width: 136px;
  height: 6px;
  border-radius: 999px;
  background: rgb(148 163 184 / 24%);
  overflow: hidden;
}
.detail-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: #6366f1;
  transition: width .3s ease;
}
.detail-progress-fill.is-ok { background: #10b981; }
.detail-progress-fill.is-err { background: #ef4444; }

.detail-kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.detail-kv-item {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 11px;
  border: 1px solid var(--app-border, #eceef4);
  background: var(--app-surface-muted, #f8f9fc);
  min-width: 0;
}
.detail-kv-item.is-span-2 {
  grid-column: span 2;
}
.detail-kv-item > span {
  font-size: 11px;
  color: var(--app-text-muted, #848a9a);
}
.detail-kv-item > strong {
  font-size: 12.5px;
  font-weight: 650;
  color: var(--app-text, #1f2330);
  overflow-wrap: anywhere;
}
.detail-group-text,
.detail-duration-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.detail-duration-badge {
  color: var(--app-accent, #5b5cf6) !important;
  font-variant-numeric: tabular-nums;
}

.detail-copy-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.detail-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  word-break: break-all;
}
.detail-inline-copy {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 6px;
  border: 1px solid var(--app-border, #dfe2ec);
  background: var(--app-surface, #fff);
  color: var(--app-text-secondary, #5a6072);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.detail-inline-copy:hover {
  border-color: var(--app-accent, #5b5cf6);
  color: var(--app-accent, #5b5cf6);
}

.detail-token-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}
.detail-token-chips > span {
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--app-surface, #fff);
  border: 1px solid var(--app-border, #e5e7ef);
  font-size: 11px;
  color: var(--app-text-secondary, #5a6072);
}

.detail-prompt-card {
  display: grid;
  gap: 6px;
  padding: 12px 13px;
  border-radius: 11px;
  border: 1px solid var(--app-border, #eceef4);
  background: var(--app-surface-muted, #f8f9fc);
}
.detail-prompt-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 600;
  color: var(--app-text-muted, #848a9a);
}
.detail-prompt-card p {
  margin: 0;
  max-height: 110px;
  overflow-y: auto;
  font-size: 12px;
  line-height: 1.6;
  color: var(--app-text-secondary, #4b5162);
}

.detail-error-card {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid rgb(239 68 68 / 32%);
  background: rgb(239 68 68 / 8%);
  color: #dc2626;
  font-size: 12.5px;
  line-height: 1.6;
}
.detail-error-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.detail-error-card__title {
  display: flex;
  align-items: flex-start;
  gap: 7px;
}
.detail-error-card__title strong {
  display: block;
  font-size: 13px;
  line-height: 1.3;
  color: var(--app-text, #1f2330);
}
.detail-error-card__title small {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  font-weight: 500;
  color: var(--app-text-muted, #848a9a);
}
.detail-error-card__body {
  margin: 0;
  padding: 9px 11px;
  border-radius: 9px;
  border: 1px solid rgb(239 68 68 / 22%);
  background: color-mix(in srgb, var(--app-surface, #fff) 75%, rgb(239 68 68 / 6%));
  color: #dc2626;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 200px;
  overflow-y: auto;
}
.detail-inline-copy.is-error {
  border-color: rgb(239 68 68 / 28%);
}

.billing-modal-fade-enter-active,
.billing-modal-fade-leave-active {
  transition: opacity .2s ease;
}
.billing-modal-fade-enter-active .billing-detail-dialog,
.billing-modal-fade-leave-active .billing-detail-dialog {
  transition: transform .22s cubic-bezier(.16, 1, .3, 1), opacity .2s ease;
}
.billing-modal-fade-enter-from,
.billing-modal-fade-leave-to {
  opacity: 0;
}
.billing-modal-fade-enter-from .billing-detail-dialog,
.billing-modal-fade-leave-to .billing-detail-dialog {
  transform: translateY(10px) scale(.975);
  opacity: 0;
}

:root[data-app-theme='dark'] .detail-modality-pill { color: #b8a7ff; background: rgb(184 167 255 / 15%); }
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='video'] { color: #c4b5fd; background: rgb(167 139 250 / 16%); }
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='image'] { color: #7dd3fc; background: rgb(56 189 248 / 16%); }
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='text'] { color: #6ee7b7; background: rgb(52 211 153 / 16%); }
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='media_processing'],
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='remove_watermark'],
:root[data-app-theme='dark'] .detail-modality-pill[data-kind='remove_subtitles'] { color: #fcd34d; background: rgb(251 191 36 / 16%); }
:root[data-app-theme='dark'] .detail-status-pill.is-ok { color: #6ee7b7; background: rgb(16 185 129 / 18%); }
:root[data-app-theme='dark'] .detail-status-pill.is-run { color: #a5b4fc; background: rgb(99 102 241 / 20%); }
:root[data-app-theme='dark'] .detail-status-pill.is-err { color: #fca5a5; background: rgb(239 68 68 / 20%); }
:root[data-app-theme='dark'] .detail-error-card { color: #fca5a5; background: rgb(239 68 68 / 12%); }
:root[data-app-theme='dark'] .detail-error-card__body { color: #fca5a5; background: rgb(239 68 68 / 14%); border-color: rgb(239 68 68 / 28%); }

@media (max-width: 760px) {
  .detail-dialog-body.has-media {
    grid-template-columns: minmax(0, 1fr);
  }
  .detail-media-stage {
    border-right: 0;
    border-bottom: 1px solid var(--app-border, #e3e5ec);
  }
  .detail-video-frame, .detail-image-frame {
    min-height: 200px;
    max-height: 340px;
  }
  .detail-image-frame img, .detail-video-frame video {
    max-height: 320px;
  }
}
</style>
