<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, CircleAlert, Expand, Image as ImageIcon, LoaderCircle, LocateFixed, Sparkles, Video } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import ImageLightbox from '@/components/ImageLightbox.vue'
import type { PreviewImage } from '@/shared/imageGallery'
import { tr } from '@/i18n'
import type { ProductionReceipt } from './types'

const props = defineProps<{
  receipt: ProductionReceipt
  hideStatusChip?: boolean
}>()

const emit = defineEmits<{
  locate: [receipt: ProductionReceipt]
}>()

const lightboxOpen = ref(false)
const lightboxSrc = ref('')
const lightboxAlt = ref('')

const isRunning = computed(() => [1, 2, 6].includes(props.receipt.status))
const isFailed = computed(() => props.receipt.status === 4)
const inputImages = computed(() => props.receipt.input_images ?? [])
const outputImages = computed(() => props.receipt.output_images ?? [])
const hasInputReference = computed(() => inputImages.value.length > 0)
const isVideo = computed(() => Boolean(props.receipt.output_video) || props.receipt.operation === 'video')

const canLocate = computed(() =>
  Boolean((props.receipt.target_kind && props.receipt.target_id) || props.receipt.scene_id || props.receipt.asset_id),
)

const cardTitle = computed(() => {
  if (props.receipt.target_label) return props.receipt.target_label
  if (props.receipt.operation === 'storyboard_sheet_edit') return tr('线稿局部改图')
  if (props.receipt.operation === 'storyboard_sheet') return tr('分镜故事版')
  if (isVideo.value) return tr('分镜视频')
  return hasInputReference.value ? tr('参考改图') : tr('画面生成')
})

const modeLabel = computed(() => {
  if (isVideo.value) return hasInputReference.value ? tr('图生视频') : tr('视频生成')
  if (props.receipt.operation === 'storyboard_sheet_edit') return tr('线稿改图')
  if (props.receipt.operation === 'storyboard_sheet') return tr('线稿生成')
  return hasInputReference.value ? tr('原图参考改图') : tr('文生图')
})

const statusChip = computed(() => {
  if (props.hideStatusChip) return ''
  if (isRunning.value) {
    const pct = typeof props.receipt.progress === 'number' && Number.isFinite(props.receipt.progress)
      ? Math.max(0, Math.min(100, Math.round(props.receipt.progress)))
      : 0
    return pct > 0 ? tr('生成中 {p0}%', { p0: pct }) : tr('生成中…')
  }
  if (isFailed.value) return tr('生成未完成')
  if (props.receipt.status === 5) return tr('已取消')
  if (props.receipt.status === 3 && props.receipt.saved === false) return tr('已出图 · 待应用')
  if (props.receipt.status === 3) return isVideo.value ? tr('视频就绪') : tr('已出图')
  return ''
})

const gallerySlides = computed<PreviewImage[]>(() => {
  const label = cardTitle.value
  const inputs = inputImages.value.map((src, index) => ({
    src,
    alt: inputImages.value.length > 1
      ? `${label} · ${tr('输入参考')} ${index + 1}`
      : `${label} · ${tr('输入参考')}`,
  }))
  const outputs = outputImages.value.map((src, index) => ({
    src,
    alt: outputImages.value.length > 1
      ? `${label} · ${tr('生成画面')} ${index + 1}`
      : `${label} · ${tr('生成画面')}`,
  }))
  return [...inputs, ...outputs]
})

function openPreview(src: string, alt: string) {
  lightboxSrc.value = src
  lightboxAlt.value = alt
  lightboxOpen.value = true
}
</script>

<template>
  <section
    class="agent-media-card"
    :class="{ 'is-running': isRunning, 'is-failed': isFailed, 'has-comparison': hasInputReference }"
    :aria-label="cardTitle"
  >
    <header class="agent-media-card__header">
      <div class="agent-media-card__meta">
        <span class="agent-media-card__icon" aria-hidden="true">
          <Video v-if="isVideo" :size="13" />
          <ImageIcon v-else :size="13" />
        </span>
        <strong class="agent-media-card__title">{{ cardTitle }}</strong>
        <span class="agent-media-card__mode">{{ modeLabel }}</span>
      </div>
      <div class="agent-media-card__actions">
        <span
          v-if="statusChip"
          class="agent-media-card__chip"
          :class="{ 'is-running': isRunning, 'is-failed': isFailed, 'is-done': receipt.status === 3 }"
        >
          <LoaderCircle v-if="isRunning" :size="11" class="is-spinning" aria-hidden="true" />
          {{ statusChip }}
        </span>
        <AppButton
          v-if="canLocate"
          type="button"
          variant="ghost"
          size="xs"
          class="agent-media-card__locate"
          :aria-label="tr('定位查看 {p0}', { p0: cardTitle })"
          @click="emit('locate', receipt)"
        >
          <LocateFixed :size="12" aria-hidden="true" />
          {{ tr('定位') }}
        </AppButton>
      </div>
    </header>

    <div class="agent-media-card__stage" :class="{ 'is-split': hasInputReference }">
      <!-- Input Reference Image Pane -->
      <div v-if="hasInputReference" class="agent-media-card__pane is-input">
        <div class="pane-badge">{{ tr('输入图片') }}</div>
        <button
          type="button"
          class="media-thumb-btn"
          :aria-label="tr('放大查看输入图片')"
          @click="openPreview(inputImages[0]!, `${cardTitle} · ${tr('输入参考')}`)"
        >
          <img :src="inputImages[0]" :alt="`${cardTitle} · ${tr('输入图片')}`" loading="lazy" />
          <span class="zoom-pill" aria-hidden="true"><Expand :size="11" /></span>
          <span v-if="inputImages.length > 1" class="extra-count">+{{ inputImages.length - 1 }}</span>
        </button>
      </div>

      <div v-if="hasInputReference" class="agent-media-card__arrow" aria-hidden="true">
        <ArrowRight :size="14" />
      </div>

      <!-- Output Generated Image / Video Pane -->
      <div class="agent-media-card__pane is-output">
        <div v-if="hasInputReference || outputImages.length || receipt.output_video" class="pane-badge is-accent">
          {{ isVideo ? tr('输出视频') : tr('输出图片') }}
        </div>

        <video
          v-if="receipt.output_video"
          class="media-video"
          :src="receipt.output_video"
          controls
          playsinline
          preload="metadata"
        />

        <div v-else-if="outputImages.length" class="output-gallery" :class="{ 'is-multi': outputImages.length > 1 }">
          <button
            v-for="(src, idx) in outputImages.slice(0, 4)"
            :key="src"
            type="button"
            class="media-thumb-btn"
            :aria-label="tr('放大查看输出图片')"
            @click="openPreview(src, `${cardTitle} · ${tr('生成画面')}`)"
          >
            <img :src="src" :alt="`${cardTitle} · ${tr('输出图片')} ${idx + 1}`" loading="lazy" />
            <span class="zoom-pill" aria-hidden="true"><Expand :size="11" /></span>
          </button>
        </div>

        <div v-else-if="isRunning" class="media-placeholder is-shimmer">
          <Sparkles :size="16" class="placeholder-icon" aria-hidden="true" />
          <span>{{ isVideo ? tr('正在渲染视频画面…') : tr('正在渲染新画面…') }}</span>
        </div>

        <div v-else-if="isFailed" class="media-placeholder is-error" role="alert">
          <CircleAlert :size="15" aria-hidden="true" />
          <span>{{ receipt.error || tr('画面生成未完成，请稍后重试') }}</span>
        </div>
      </div>
    </div>

    <p v-if="receipt.stage === 'billing_pending'" class="agent-media-card__footnote">
      {{ tr('用量正在结算') }}
    </p>
    <p v-else-if="receipt.error && (outputImages.length || !isFailed)" class="agent-media-card__footnote is-error">
      {{ receipt.error }}
    </p>

    <ImageLightbox
      :open="lightboxOpen"
      :src="lightboxSrc"
      :alt="lightboxAlt"
      :images="gallerySlides"
      @close="lightboxOpen = false"
    />
  </section>
</template>

<style scoped>
.agent-media-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 6px 0;
  padding: 10px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: color-mix(in srgb, var(--app-surface-muted) 46%, var(--app-surface));
  transition: border-color 160ms ease, box-shadow 160ms ease;
}

.agent-media-card:hover {
  border-color: var(--app-border-strong);
}

.agent-media-card.is-running {
  border-color: color-mix(in srgb, var(--app-accent) 36%, var(--app-border));
}

.agent-media-card.is-failed {
  border-color: color-mix(in srgb, #ef4444 38%, var(--app-border));
}

.agent-media-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.agent-media-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.agent-media-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 7px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.agent-media-card__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text);
  font-size: 12px;
  font-weight: 650;
}

.agent-media-card__mode {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-muted);
  background: var(--app-surface);
  font-size: 10.5px;
}

.agent-media-card__actions {
  display: flex;
  align-items: center;
  flex: none;
  gap: 6px;
}

.agent-media-card__chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  font-size: 10.5px;
  font-weight: 600;
}

.agent-media-card__chip.is-running {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border));
  background: var(--app-accent-soft);
}

.agent-media-card__chip.is-done {
  color: #16a34a;
  border-color: color-mix(in srgb, #22c55e 30%, var(--app-border));
  background: color-mix(in srgb, #22c55e 12%, var(--app-surface));
}

.agent-media-card__chip.is-failed {
  color: #dc2626;
  border-color: color-mix(in srgb, #ef4444 32%, var(--app-border));
  background: color-mix(in srgb, #ef4444 10%, var(--app-surface));
}

.agent-media-card__stage {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: stretch;
  gap: 8px;
}

.agent-media-card__stage.is-split {
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
}

.agent-media-card__arrow {
  display: flex;
  align-items: center;
  justify-content: center;
  align-self: center;
  width: 22px;
  height: 22px;
  border-radius: 999px;
  color: var(--app-text-muted);
  background: var(--app-surface);
  border: 1px solid var(--app-border);
}

.agent-media-card__pane {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  border-radius: 9px;
  overflow: hidden;
  border: 1px solid var(--app-border);
  background: var(--app-surface);
}

.pane-badge {
  position: absolute;
  top: 6px;
  left: 6px;
  z-index: 2;
  padding: 2px 6px;
  border-radius: 6px;
  color: #fff;
  background: rgb(15 23 42 / 66%);
  backdrop-filter: blur(4px);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.3;
  pointer-events: none;
}

.pane-badge.is-accent {
  background: color-mix(in srgb, var(--app-accent) 82%, #0f172a);
}

.media-thumb-btn {
  position: relative;
  display: block;
  width: 100%;
  aspect-ratio: 16 / 10;
  padding: 0;
  border: 0;
  background: var(--app-surface-muted);
  cursor: zoom-in;
  overflow: hidden;
}

.agent-media-card__stage:not(.is-split) .media-thumb-btn {
  max-height: 210px;
}

.media-thumb-btn img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  transition: transform 200ms ease;
}

.media-thumb-btn:hover img {
  transform: scale(1.03);
}

.media-thumb-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.zoom-pill {
  position: absolute;
  right: 6px;
  bottom: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #fff;
  background: rgb(15 23 42 / 62%);
  opacity: 0;
  transition: opacity 150ms ease;
}

.media-thumb-btn:hover .zoom-pill,
.media-thumb-btn:focus-visible .zoom-pill {
  opacity: 1;
}

.extra-count {
  position: absolute;
  left: 6px;
  bottom: 6px;
  padding: 1px 6px;
  border-radius: 999px;
  color: #fff;
  background: rgb(15 23 42 / 68%);
  font-size: 10px;
  font-weight: 650;
}

.output-gallery.is-multi {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px;
}

.media-video {
  width: 100%;
  max-height: 210px;
  display: block;
  background: #0f172a;
}

.media-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 112px;
  padding: 24px 10px 14px;
  text-align: center;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.45;
}

.media-placeholder.is-shimmer {
  background: linear-gradient(
    110deg,
    var(--app-surface-muted) 25%,
    color-mix(in srgb, var(--app-accent-soft) 55%, var(--app-surface)) 50%,
    var(--app-surface-muted) 75%
  );
  background-size: 220% 100%;
  animation: media-card-shimmer 1.8s ease-in-out infinite;
}

.placeholder-icon {
  color: var(--app-accent);
}

.media-placeholder.is-error {
  color: #dc2626;
  background: color-mix(in srgb, #ef4444 7%, var(--app-surface));
}

.agent-media-card__footnote {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 11px;
}

.agent-media-card__footnote.is-error {
  color: #dc2626;
}

.is-spinning {
  animation: media-spin 1s linear infinite;
}

@keyframes media-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes media-card-shimmer {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .media-placeholder.is-shimmer,
  .is-spinning {
    animation: none;
  }
}
</style>
