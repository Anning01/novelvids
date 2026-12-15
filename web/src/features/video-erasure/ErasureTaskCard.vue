<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Captions, Coins, Download, Eraser, Play, Sparkles, SplitSquareHorizontal, Trash2, Volume2 } from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import { api, mediaUrl, statusLabel } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import {
  erasureKindLabel,
  erasureTaskStatusLabel,
  isErasureTaskActive,
  isErasureTaskDraft,
  resolveErasureAspectMeta,
  resolveStageImageFitMode,
} from '@/features/projects/projectDisplay'
import { tr } from '@/i18n'
import { appConfirm } from '@/shared/confirmDialog'
import { fallbackImage } from '@/shared/mediaFallback'
import { notice } from '@/shared/notice'
import { projectDate } from '@/shared/projectOverview'
import { canonicalMediaIdentity, useStableMediaUrl } from '@/shared/stableMediaUrl'
import type { ErasureKind, ErasureTaskItem } from '@/types'
import { TaskStatusEnum } from '@/types'
import { describeErasureParamsSummary } from './erasureRegions'

const props = withDefaults(defineProps<{
  task: ErasureTaskItem
  editable?: boolean
}>(), {
  editable: true,
})

const emit = defineEmits<{
  removed: [taskId: string]
}>()

const previewMode = ref<'result' | 'source'>('result')
const playing = ref(false)
const posterFailed = ref(false)
const deleting = ref(false)
const downloading = ref(false)

function isActiveTask(task: Pick<ErasureTaskItem, 'status' | 'stage'>): boolean {
  return isErasureTaskActive(task)
}

function kindLabel(kind: ErasureKind): string {
  return erasureKindLabel(kind)
}

function publicModelLabel(raw: string | null | undefined, kind: ErasureKind): string {
  const cleaned = (raw || '').trim()
  if (!cleaned) return ''
  if (/wenew|https?:\/\//i.test(cleaned)) {
    return kind === 'remove_watermark' ? tr('AI 视频去水印') : tr('AI 视频去字幕')
  }
  return cleaned
}

function stageLabel(stage: string, kind: ErasureKind): string {
  const map: Record<string, string> = {
    queued: tr('排队中'),
    uploading: tr('正在上传至处理节点'),
    processing: kind === 'enhance_video'
      ? tr('AI 正在超分修复画质')
      : kind === 'enhance_audio'
        ? tr('AI 正在增强并混音音轨')
        : tr('AI 正在自动检测并消除'),
    saving: tr('正在保存成片'),
    completed: tr('处理完成'),
    failed: tr('处理失败'),
  }
  return map[stage] || stage
}

function badgeTone(task: Pick<ErasureTaskItem, 'status' | 'stage'>): 'accent' | 'success' | 'danger' | 'neutral' {
  if (isErasureTaskDraft(task)) return 'neutral'
  if (task.status === TaskStatusEnum.COMPLETED) return 'success'
  if (task.status === TaskStatusEnum.FAILED) return 'danger'
  if (isActiveTask(task)) return 'accent'
  return 'neutral'
}

const aspectMeta = computed(() => resolveErasureAspectMeta(props.task))
const fitMode = computed(() => resolveStageImageFitMode(aspectMeta.value.ratioValue))
const ratioCss = computed(() =>
  props.task.source_width > 0 && props.task.source_height > 0
    ? `${props.task.source_width} / ${props.task.source_height}`
    : '16 / 9',
)

const activePosterSources = computed(() => {
  if (previewMode.value === 'source' || !props.task.result_url) {
    const primary = props.task.source_poster_thumbnail_url || props.task.source_poster_url || props.task.poster_thumbnail_url || props.task.poster_url || null
    const fallback = props.task.source_poster_url || props.task.poster_url || null
    return { primary, fallback }
  }
  const primary = props.task.poster_thumbnail_url || props.task.poster_url || props.task.source_poster_thumbnail_url || props.task.source_poster_url || null
  const fallback = props.task.poster_url || props.task.source_poster_url || null
  return { primary, fallback }
})

watch(() => canonicalMediaIdentity(activePosterSources.value.primary), () => {
  posterFailed.value = false
})

const hasPoster = computed(() => Boolean(activePosterSources.value.primary && !posterFailed.value))
const stablePrimaryPosterUrl = useStableMediaUrl(() => (
  activePosterSources.value.primary ? mediaUrl(activePosterSources.value.primary) : ''
))
const stableFallbackPosterUrl = useStableMediaUrl(() => (
  activePosterSources.value.fallback ? mediaUrl(activePosterSources.value.fallback) : ''
))
const stablePreviewVideoUrl = useStableMediaUrl(() => {
  if (previewMode.value === 'source' || !props.task.result_url) {
    return mediaUrl(props.task.source_url)
  }
  return mediaUrl(props.task.result_url)
})

function onPosterError(event: Event) {
  const fb = activePosterSources.value.fallback
  if (fb && fb !== activePosterSources.value.primary) {
    fallbackImage(event, mediaUrl(fb))
    const img = event.currentTarget as HTMLImageElement
    if (!img.hidden) return
  }
  posterFailed.value = true
}

const specChip = computed(() => {
  const dur = `${props.task.source_duration_seconds.toFixed(1)}s`
  const res = props.task.source_width && props.task.source_height
    ? `${props.task.source_width}×${props.task.source_height}`
    : ''
  return [aspectMeta.value.standardKey, dur, res].filter(Boolean).join(' · ')
})

const modelDisplay = computed(() => publicModelLabel(props.task.model_name, props.task.kind))

async function downloadResult() {
  if (downloading.value || !props.task.result_url) return
  downloading.value = true
  try {
    const stem = props.task.source_filename.replace(/\.[^.]+$/, '') || 'video'
    let suffix = 'no-subtitles'
    if (props.task.kind === 'remove_watermark') suffix = 'no-watermark'
    else if (props.task.kind === 'enhance_video') suffix = `enhanced-${String(props.task.params?.resolution || '1080p').toLowerCase()}`
    else if (props.task.kind === 'enhance_audio') suffix = 'audio-enhanced'
    await api.downloadErasureVideo(props.task.id, `${stem}-${suffix}.mp4`)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('下载失败'))
  } finally {
    downloading.value = false
  }
}

async function removeTask() {
  if (deleting.value || isActiveTask(props.task) || !props.editable) return
  if (!await appConfirm({
    title: tr('删除处理记录「{p0}」？', { p0: props.task.source_filename }),
    get message() { return tr('删除会移除原视频与结果成片文件，账单消费记录将保留且不退费。') },
    get confirmLabel() { return tr('删除记录') },
    tone: 'danger',
  })) return
  deleting.value = true
  try {
    await api.deleteErasureTask(props.task.id)
    emit('removed', props.task.id)
    notice.success(tr('已删除任务记录'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('删除失败'))
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <article class="erasure-card" :aria-label="task.source_filename">
    <!-- Pure Image Cover Stage by Default (Zero <video> mounted until explicit click!) -->
    <div
      class="erasure-card__media"
      :class="[playing ? 'is-active-video' : (hasPoster ? `fit-${fitMode}` : 'is-editorial')]"
      :style="{ '--media-ratio': ratioCss }"
    >
      <video
        v-if="playing"
        controls
        autoplay
        preload="metadata"
        :poster="stableFallbackPosterUrl || undefined"
        :src="stablePreviewVideoUrl"
      />

      <template v-else>
        <!-- Real ~10KB WebP Poster Cover -->
        <template v-if="hasPoster">
          <div v-if="fitMode !== 'bleed'" class="erasure-frosted-backdrop" aria-hidden="true">
            <img :src="stablePrimaryPosterUrl" alt="" class="erasure-frosted-backdrop__img" />
            <span class="erasure-frosted-backdrop__veil" />
          </div>
          <div
            :class="[
              fitMode === 'bleed'
                ? 'erasure-bleed-frame'
                : fitMode === 'letterbox'
                  ? 'erasure-letterbox-frame'
                  : 'erasure-poster-frame',
            ]"
          >
            <img
              :key="canonicalMediaIdentity(activePosterSources.primary)"
              :src="stablePrimaryPosterUrl"
              alt=""
              class="erasure-card__poster"
              loading="lazy"
              decoding="async"
              @error="onPosterError"
            />
          </div>
        </template>

        <!-- Click-Only Play Trigger -->
        <button
          type="button"
          class="erasure-card__play-trigger"
          :class="{ 'is-over-poster': hasPoster }"
          :aria-label="task.result_url ? tr('点击预览处理成片') : tr('点击预览原视频')"
          @click="playing = true"
        >
          <span class="erasure-card__play-btn">
            <Play :size="17" aria-hidden="true" />
          </span>
          <small v-if="!hasPoster">{{ task.result_url ? tr('点击预览处理成片') : tr('点击预览原视频') }}</small>
        </button>

        <div v-if="specChip" class="erasure-card__ratio-chip">
          <i
            class="erasure-aspect-glyph"
            :style="{ width: `${aspectMeta.glyphWidth}px`, height: `${aspectMeta.glyphHeight}px` }"
          />
          <span>{{ specChip }}</span>
        </div>
      </template>

      <span class="erasure-card__kind" :class="`is-${task.kind}`">
        <Eraser v-if="task.kind === 'remove_watermark'" :size="12" aria-hidden="true" />
        <Captions v-else-if="task.kind === 'remove_subtitles'" :size="12" aria-hidden="true" />
        <Sparkles v-else-if="task.kind === 'enhance_video'" :size="12" aria-hidden="true" />
        <Volume2 v-else :size="12" aria-hidden="true" />
        {{ kindLabel(task.kind) }}
      </span>

      <div v-if="task.result_url" class="erasure-card__switch" role="group" :aria-label="tr('画面切换')">
        <button
          type="button"
          :class="{ 'is-active': previewMode !== 'source' }"
          @click.stop="previewMode = 'result'"
        >{{ tr('成片') }}</button>
        <button
          type="button"
          :class="{ 'is-active': previewMode === 'source' }"
          @click.stop="previewMode = 'source'"
        >{{ tr('原片') }}</button>
      </div>
    </div>

    <div class="erasure-card__body">
      <div class="erasure-card__heading">
        <div class="erasure-card__title-row">
          <h3 :title="task.source_filename">
            <RouterLink :to="`/video-edit/${task.id}`" class="erasure-card__title-link">
              {{ task.source_filename }}
            </RouterLink>
          </h3>
          <AppBadge size="sm" :tone="badgeTone(task)">{{ erasureTaskStatusLabel(task, statusLabel) }}</AppBadge>
        </div>
        <p class="erasure-card__meta" :title="describeErasureParamsSummary(task.params, tr, task.kind)">
          {{ describeErasureParamsSummary(task.params, tr, task.kind) }}
          <template v-if="modelDisplay"> · {{ modelDisplay }}</template>
        </p>
      </div>

      <div v-if="isActiveTask(task)" class="erasure-card__panel erasure-card__progress" aria-live="polite">
        <div class="erasure-card__progress-row">
          <span>{{ stageLabel(task.stage, task.kind) }}</span>
          <strong>{{ task.progress }}%</strong>
        </div>
        <span class="erasure-card__track" aria-hidden="true">
          <i :style="{ width: `${Math.min(100, Math.max(4, task.progress))}%` }" />
        </span>
      </div>

      <p v-else-if="task.status === TaskStatusEnum.FAILED" class="erasure-card__panel erasure-card__error" role="alert">
        {{ task.error_message || tr('处理失败，未扣除费用') }}
      </p>

      <div v-else class="erasure-card__panel erasure-card__summary">
        <div>
          <span>{{ tr('视频时长') }}</span>
          <strong>{{ task.source_duration_seconds.toFixed(1) }} {{ tr('秒') }}</strong>
        </div>
        <div>
          <span>{{ tr('分辨率') }}</span>
          <strong>
            {{ (task.result_width && task.result_height) ? `${task.result_width}×${task.result_height}` : `${task.source_width}×${task.source_height}` }}
          </strong>
        </div>
      </div>

      <footer class="erasure-card__footer">
        <div class="erasure-card__footer-left">
          <span class="erasure-card__cost">
            <Coins :size="12" aria-hidden="true" />
            {{ task.actual_cost != null ? `${tr('实扣')} ${money(task.actual_cost)}` : `${tr('预估')} ${money(task.estimated_cost)}` }}
          </span>
          <time class="erasure-card__time" :datetime="task.updated_at">{{ projectDate(task.updated_at) }}</time>
        </div>
        <div class="erasure-card__actions">
          <RouterLink
            :to="`/video-edit/${task.id}`"
            class="erasure-card__detail-link"
            data-test="erasure-detail-link"
          >
            <SplitSquareHorizontal :size="13" aria-hidden="true" />{{ tr('对比详情') }}
          </RouterLink>
          <AppButton
            v-if="task.result_url"
            variant="secondary"
            size="sm"
            :loading="downloading"
            @click="downloadResult"
          >
            <Download :size="13" />{{ tr('下载') }}
          </AppButton>
          <AppButton
            v-if="editable"
            variant="ghost"
            size="sm"
            icon-only
            :aria-label="tr('删除任务')"
            :disabled="isActiveTask(task) || deleting"
            :loading="deleting"
            @click="removeTask"
          >
            <Trash2 :size="14" />
          </AppButton>
        </div>
      </footer>
    </div>
  </article>
</template>

<style scoped>
.erasure-card {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  transition:
    transform 200ms cubic-bezier(0.22, 1, 0.36, 1),
    border-color 180ms ease,
    box-shadow 200ms cubic-bezier(0.22, 1, 0.36, 1);
}

.erasure-card:hover,
.erasure-card:focus-within {
  border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border-strong));
  box-shadow: 0 12px 28px rgb(15 23 42 / 8%);
  transform: translateY(-2px);
}

.erasure-card__media {
  --er-accent: #3b82f6;
  --er-bg-start: color-mix(in srgb, var(--er-accent) 9%, var(--app-surface));
  --er-bg-end: color-mix(in srgb, var(--er-accent) 17%, var(--app-surface-muted));
  --er-ink: color-mix(in srgb, var(--er-accent) 24%, var(--app-text));
  position: relative;
  isolation: isolate;
  contain: paint;
  display: grid;
  place-items: center;
  width: 100%;
  aspect-ratio: 3 / 2;
  overflow: hidden;
  border-bottom: 1px solid var(--app-border);
  background:
    radial-gradient(circle at 82% 20%, color-mix(in srgb, var(--er-accent) 20%, transparent), transparent 56%),
    linear-gradient(135deg, var(--er-bg-start) 0%, var(--er-bg-end) 100%);
}

.erasure-card__media.is-active-video {
  background: #10131e;
}

.erasure-card__media video {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.erasure-bleed-frame {
  position: absolute;
  inset: 0;
}

.erasure-card__poster {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1);
}

.erasure-card:hover .erasure-bleed-frame .erasure-card__poster {
  transform: scale(1.035);
}

.erasure-frosted-backdrop {
  position: absolute;
  inset: 0;
  overflow: hidden;
  background: var(--app-surface-muted);
}

.erasure-frosted-backdrop__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  filter: blur(26px) saturate(1.35) brightness(1.08);
  transform: scale(1.22);
  opacity: 0.72;
}

.erasure-frosted-backdrop__veil {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--app-surface) 38%, transparent) 0%,
    color-mix(in srgb, var(--app-surface) 56%, transparent) 100%
  );
}

:root[data-app-theme='dark'] .erasure-frosted-backdrop__img {
  filter: blur(26px) saturate(1.25) brightness(0.65);
  opacity: 0.8;
}

.erasure-poster-frame {
  position: relative;
  z-index: 1;
  height: calc(100% - 14px);
  aspect-ratio: var(--media-ratio, 9 / 16);
  max-width: calc(100% - 24px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow: 0 10px 24px rgb(15 23 42 / 16%), 0 0 0 1px rgb(255 255 255 / 48%);
}

.erasure-letterbox-frame {
  position: relative;
  z-index: 1;
  width: calc(100% - 18px);
  aspect-ratio: var(--media-ratio, 21 / 9);
  max-height: calc(100% - 20px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow: 0 10px 24px rgb(15 23 42 / 16%), 0 0 0 1px rgb(255 255 255 / 48%);
}

:root[data-app-theme='dark'] .erasure-poster-frame,
:root[data-app-theme='dark'] .erasure-letterbox-frame {
  box-shadow: 0 12px 26px rgb(0 0 0 / 38%), 0 0 0 1px rgb(255 255 255 / 14%);
}

.erasure-card__play-trigger {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 0;
  border: 0;
  color: var(--er-ink);
  background: transparent;
  font: inherit;
  cursor: pointer;
}

.erasure-card__play-trigger.is-over-poster {
  background: radial-gradient(circle at 50% 50%, rgb(15 18 28 / 22%), transparent 64%);
}

.erasure-card__play-btn {
  display: grid;
  width: 42px;
  height: 42px;
  place-items: center;
  padding-left: 2px;
  border-radius: 999px;
  color: #fff;
  background: rgb(25 29 45 / 72%);
  backdrop-filter: blur(8px);
  box-shadow: 0 6px 18px rgb(15 18 28 / 28%), inset 0 0 0 1px rgb(255 255 255 / 26%);
  transition: transform 180ms ease, background-color 180ms ease;
}

.erasure-card__play-trigger:hover .erasure-card__play-btn {
  transform: scale(1.08);
  background: var(--app-accent);
  color: var(--wb-on-accent, #fff);
}

.erasure-card__play-trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.erasure-card__play-trigger small {
  color: var(--er-ink);
  opacity: 0.78;
  font-size: 11.5px;
  font-weight: 560;
}

.erasure-card__ratio-chip {
  position: absolute;
  right: 12px;
  bottom: 11px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-surface) 82%, transparent);
  box-shadow: 0 2px 6px rgb(15 23 42 / 8%), inset 0 0 0 1px color-mix(in srgb, var(--app-border-strong) 70%, transparent);
  backdrop-filter: blur(8px);
  font-size: 10.5px;
  font-weight: 640;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.erasure-aspect-glyph {
  display: inline-block;
  box-sizing: border-box;
  border: 1.5px solid currentColor;
  border-radius: 2px;
  opacity: 0.8;
}

.erasure-card__kind {
  position: absolute;
  top: 10px;
  left: 10px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 23px;
  padding: 0 8.5px;
  border-radius: 999px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-surface) 84%, transparent);
  box-shadow:
    0 2px 8px rgb(15 23 42 / 8%),
    inset 0 0 0 1px color-mix(in srgb, var(--app-border-strong) 75%, transparent);
  font-size: 11px;
  font-weight: 650;
  backdrop-filter: blur(10px);
  pointer-events: none;
}

.erasure-card__kind svg {
  color: var(--app-accent);
}

.erasure-card__switch {
  position: absolute;
  top: 9px;
  right: 10px;
  z-index: 3;
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-surface) 84%, transparent);
  box-shadow:
    0 2px 8px rgb(15 23 42 / 8%),
    inset 0 0 0 1px color-mix(in srgb, var(--app-border-strong) 75%, transparent);
  backdrop-filter: blur(10px);
}

.erasure-card__switch button {
  border: 0;
  padding: 3px 8px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: transparent;
  font-size: 11px;
  font-weight: 620;
  cursor: pointer;
}

.erasure-card__switch button.is-active {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
}

.erasure-card__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 11px;
  padding: 13px 15px 13px;
  min-width: 0;
}

.erasure-card__heading {
  display: grid;
  gap: 5px;
  min-width: 0;
}

.erasure-card__title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.erasure-card__title-row h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 680;
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.erasure-card__meta {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.erasure-card__panel {
  margin: 0;
  padding: 10px 11px;
  border-radius: 11px;
  border: 1px solid color-mix(in srgb, var(--app-border) 72%, transparent);
  background: var(--app-surface-muted);
  min-height: 76px;
}

.erasure-card__summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-content: center;
}

.erasure-card__summary div {
  display: grid;
  gap: 4px;
}

.erasure-card__summary span {
  color: var(--app-text-muted);
  font-size: 11px;
}

.erasure-card__summary strong {
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.erasure-card__progress {
  display: grid;
  align-content: center;
  gap: 8px;
  font-size: 11.5px;
}

.erasure-card__progress-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--app-text-secondary);
}

.erasure-card__progress-row strong {
  color: var(--app-accent);
  font-variant-numeric: tabular-nums;
}

.erasure-card__track {
  display: block;
  width: 100%;
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 10%, transparent);
}

.erasure-card__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--app-accent);
  transition: width 240ms ease;
}

.erasure-card__error {
  display: flex;
  align-items: center;
  color: var(--creation-danger);
  font-size: 11.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.erasure-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 9px;
  border-top: 1px solid var(--app-border);
  min-height: 31px;
}

.erasure-card__footer-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.erasure-card__cost {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--app-accent);
  font-size: 12px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.erasure-card__time {
  color: var(--app-text-muted);
  font-size: 11.5px;
}

.erasure-card__title-link {
  color: inherit;
  text-decoration: none;
}
.erasure-card__title-link:hover {
  color: var(--app-accent);
}

.erasure-card__detail-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 12px;
  font-weight: 620;
  text-decoration: none;
  white-space: nowrap;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}
.erasure-card__detail-link:hover {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 45%, var(--app-border));
  background: var(--app-accent-soft);
}
.erasure-card__detail-link:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.erasure-card__actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

@media (prefers-reduced-motion: reduce) {
  .erasure-card,
  .erasure-card__poster {
    transition: none;
  }
}
</style>
