<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Coins, Download, FileAudio, FileText, Languages, Play, SplitSquareHorizontal, Trash2 } from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import { api, mediaUrl, statusLabel } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import { resolveErasureAspectMeta, resolveStageImageFitMode } from '@/features/projects/projectDisplay'
import { tr } from '@/i18n'
import { appConfirm } from '@/shared/confirmDialog'
import { fallbackImage } from '@/shared/mediaFallback'
import { notice } from '@/shared/notice'
import { projectDate } from '@/shared/projectOverview'
import { canonicalMediaIdentity, useStableMediaUrl } from '@/shared/stableMediaUrl'
import type { DubbingTaskItem } from '@/types'
import { TaskStatusEnum } from '@/types'

const props = withDefaults(defineProps<{
  task: DubbingTaskItem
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
const downloadingKey = ref('')

function isActiveStatus(status: number): boolean {
  return status === TaskStatusEnum.PENDING || status === TaskStatusEnum.PROCESSING || status === TaskStatusEnum.QUEUED
}

function stageLabel(stage: string): string {
  const map: Record<string, string> = {
    queued: tr('排队等待中'),
    uploading: tr('正在上传源视频'),
    submitting: tr('正在提交模型'),
    processing: tr('AI 多语种翻译与声纹配音中'),
    saving: tr('正在封装成片与字幕'),
    completed: tr('译制完成'),
    failed: tr('译制失败'),
  }
  return map[stage] || stage || tr('处理中')
}

function badgeTone(status: number): 'accent' | 'success' | 'danger' | 'neutral' {
  if (status === TaskStatusEnum.COMPLETED) return 'success'
  if (status === TaskStatusEnum.FAILED || status === TaskStatusEnum.CANCELLED) return 'danger'
  if (isActiveStatus(status)) return 'accent'
  return 'neutral'
}

const displayTitle = computed(() => {
  if (props.task.novel_name) {
    const ep = props.task.episode_number ? tr('第 {p0} 集', { p0: props.task.episode_number }) : ''
    const sub = props.task.episode_title || props.task.source_filename
    return [props.task.novel_name, ep, sub].filter(Boolean).join(' · ')
  }
  return props.task.source_filename
})

const subtitleSummary = computed(() => {
  const modeText = props.task.mode === 'custom_subtitle' ? tr('外部 SRT 字幕配音') : tr('AI 自动翻译与声纹克隆')
  const audioSpec = `${props.task.output_format.toUpperCase()} · ${Math.round(props.task.sample_rate / 100) / 10}kHz`
  return [props.task.target_language_label, modeText, audioSpec].filter(Boolean).join(' · ')
})

const aspectMeta = computed(() => resolveErasureAspectMeta(props.task))
const fitMode = computed(() => resolveStageImageFitMode(aspectMeta.value.ratioValue))
const ratioCss = computed(() =>
  props.task.source_width > 0 && props.task.source_height > 0
    ? `${props.task.source_width} / ${props.task.source_height}`
    : '16 / 9',
)

const activePosterSources = computed(() => {
  const primary = props.task.poster_thumbnail_url || props.task.poster_url || null
  const fallback = props.task.poster_url || props.task.poster_thumbnail_url || null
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
  if (previewMode.value === 'source' || !props.task.result_video_url) {
    return mediaUrl(props.task.source_url)
  }
  return mediaUrl(props.task.result_video_url)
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

const costLabel = computed(() => {
  if (props.task.actual_cost != null) {
    return `${tr('实扣')} ${money(Number(props.task.actual_cost))}`
  }
  return `${tr('预估')} ${money(Number(props.task.estimated_cost || 0))}`
})

async function downloadArtifact(artifact: 'video' | 'audio' | 'subtitle' | 'source_subtitle') {
  if (downloadingKey.value) return
  downloadingKey.value = artifact
  const stem = props.task.source_filename.replace(/\.[^.]+$/, '') || 'episode'
  const extMap = {
    video: '.mp4',
    audio: props.task.output_format === 'mp3' ? '.mp3' : props.task.output_format === 'ogg_opus' ? '.ogg' : '.wav',
    subtitle: `.${props.task.target_language}.srt`,
    source_subtitle: '.source.srt',
  }
  const suffix = artifact === 'video' ? `-${props.task.target_language}${extMap.video}`
    : artifact === 'audio' ? `-${props.task.target_language}-audio${extMap.audio}`
      : extMap[artifact]
  try {
    await api.downloadDubbingArtifact(props.task.id, artifact, `${stem}${suffix}`)
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('下载文件失败'))
  } finally {
    downloadingKey.value = ''
  }
}

async function removeTask() {
  if (deleting.value || isActiveStatus(props.task.status) || !props.editable) return
  if (!await appConfirm({
    title: tr('删除该出海译制记录？'),
    message: tr('将移除「{p0}」的 {p1} 译制记录及生成产物。', {
      p0: props.task.source_filename,
      p1: props.task.target_language_label,
    }),
    confirmLabel: tr('确认删除'),
    tone: 'danger',
  })) return
  deleting.value = true
  try {
    await api.deleteDubbingTask(props.task.id)
    emit('removed', props.task.id)
    notice.success(tr('译制记录已删除'))
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('删除失败'))
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <article class="dubbing-card" :aria-label="displayTitle" :data-dubbing-task="task.id">
    <!-- Pure Image Cover Stage by Default (Zero <video> mounted until explicit click!) -->
    <div
      class="dubbing-card__media"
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
        <template v-if="hasPoster">
          <div v-if="fitMode !== 'bleed'" class="dubbing-frosted-backdrop" aria-hidden="true">
            <img :src="stablePrimaryPosterUrl" alt="" class="dubbing-frosted-backdrop__img" />
            <span class="dubbing-frosted-backdrop__veil" />
          </div>
          <div
            :class="[
              fitMode === 'bleed'
                ? 'dubbing-bleed-frame'
                : fitMode === 'letterbox'
                  ? 'dubbing-letterbox-frame'
                  : 'dubbing-poster-frame',
            ]"
          >
            <img
              :key="canonicalMediaIdentity(activePosterSources.primary)"
              :src="stablePrimaryPosterUrl"
              alt=""
              class="dubbing-card__poster"
              loading="lazy"
              decoding="async"
              @error="onPosterError"
            />
          </div>
        </template>

        <button
          type="button"
          class="dubbing-card__play-trigger"
          :class="{ 'is-over-poster': hasPoster }"
          :aria-label="task.result_video_url ? tr('点击预览译制成片') : tr('点击预览原视频')"
          @click="playing = true"
        >
          <span class="dubbing-card__play-btn">
            <Play :size="17" aria-hidden="true" />
          </span>
          <small v-if="!hasPoster">{{ task.result_video_url ? tr('点击预览译制成片') : tr('点击预览原视频') }}</small>
        </button>

        <div v-if="specChip" class="dubbing-card__ratio-chip">
          <i
            class="dubbing-aspect-glyph"
            :style="{ width: `${aspectMeta.glyphWidth}px`, height: `${aspectMeta.glyphHeight}px` }"
          />
          <span>{{ specChip }}</span>
        </div>
      </template>

      <span class="dubbing-card__kind">
        <Languages :size="12" aria-hidden="true" />
        {{ task.target_language_label }}
      </span>

      <div v-if="task.result_video_url" class="dubbing-card__switch" role="group" :aria-label="tr('画面切换')">
        <button
          type="button"
          :class="{ 'is-active': previewMode !== 'source' }"
          @click.stop="previewMode = 'result'"
        >{{ tr('译制后') }}</button>
        <button
          type="button"
          :class="{ 'is-active': previewMode === 'source' }"
          @click.stop="previewMode = 'source'"
        >{{ tr('原片') }}</button>
      </div>
    </div>

    <div class="dubbing-card__body">
      <div class="dubbing-card__heading">
        <div class="dubbing-card__title-row">
          <h3 :title="displayTitle">
            <RouterLink :to="`/drama-translation/${task.id}`" class="dubbing-card__title-link">
              {{ displayTitle }}
            </RouterLink>
          </h3>
          <AppBadge size="sm" :tone="badgeTone(task.status)">{{ statusLabel(task.status) }}</AppBadge>
        </div>
        <p class="dubbing-card__meta" :title="subtitleSummary">
          {{ subtitleSummary }}
        </p>
      </div>

      <div v-if="isActiveStatus(task.status)" class="dubbing-card__panel dubbing-card__progress" aria-live="polite">
        <div class="dubbing-card__progress-row">
          <span>{{ stageLabel(task.stage) }}</span>
          <strong>{{ task.progress }}%</strong>
        </div>
        <span class="dubbing-card__track" aria-hidden="true">
          <i :style="{ width: `${Math.min(100, Math.max(4, task.progress))}%` }" />
        </span>
      </div>

      <p
        v-else-if="task.status === TaskStatusEnum.FAILED || task.status === TaskStatusEnum.CANCELLED"
        class="dubbing-card__panel dubbing-card__error"
        role="alert"
      >
        {{ task.error_message || tr('处理失败，未扣除费用') }}
      </p>

      <div v-else class="dubbing-card__panel dubbing-card__summary">
        <div>
          <span>{{ tr('视频时长') }}</span>
          <strong>{{ task.source_duration_seconds.toFixed(1) }} {{ tr('秒') }}</strong>
        </div>
        <div>
          <span>{{ tr('可下载产物') }}</span>
          <div class="dubbing-card__artifact-pills">
            <button
              v-if="task.result_audio_url"
              type="button"
              class="artifact-chip"
              :disabled="Boolean(downloadingKey)"
              :title="tr('下载配音音轨')"
              @click="downloadArtifact('audio')"
            >
              <FileAudio :size="11" />{{ tr('音轨') }}
            </button>
            <button
              v-if="task.result_subtitle_url"
              type="button"
              class="artifact-chip"
              :disabled="Boolean(downloadingKey)"
              :title="tr('下载译文字幕 (.srt)')"
              @click="downloadArtifact('subtitle')"
            >
              <FileText :size="11" />{{ tr('译文字幕') }}
            </button>
            <button
              v-if="task.result_source_subtitle_url"
              type="button"
              class="artifact-chip"
              :disabled="Boolean(downloadingKey)"
              :title="tr('下载源语言字幕 (.srt)')"
              @click="downloadArtifact('source_subtitle')"
            >
              <FileText :size="11" />{{ tr('原文字幕') }}
            </button>
          </div>
        </div>
      </div>

      <footer class="dubbing-card__footer">
        <div class="dubbing-card__footer-left">
          <span class="dubbing-card__cost">
            <Coins :size="12" aria-hidden="true" />
            {{ costLabel }}
          </span>
          <time class="dubbing-card__time" :datetime="task.updated_at">{{ projectDate(task.updated_at) }}</time>
        </div>
        <div class="dubbing-card__actions">
          <RouterLink
            :to="`/drama-translation/${task.id}`"
            class="dubbing-card__detail-link"
            data-test="dubbing-detail-link"
          >
            <SplitSquareHorizontal :size="13" aria-hidden="true" />{{ tr('对比详情') }}
          </RouterLink>
          <AppButton
            v-if="task.result_video_url"
            variant="secondary"
            size="sm"
            :loading="downloadingKey === 'video'"
            @click="downloadArtifact('video')"
          >
            <Download :size="13" />{{ tr('译制视频') }}
          </AppButton>
          <AppButton
            v-if="editable"
            variant="ghost"
            size="sm"
            icon-only
            :aria-label="tr('删除译制记录')"
            :disabled="isActiveStatus(task.status) || deleting"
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
.dubbing-card {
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

.dubbing-card:hover,
.dubbing-card:focus-within {
  border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border-strong));
  box-shadow: 0 12px 28px rgb(15 23 42 / 8%);
  transform: translateY(-2px);
}

.dubbing-card__media {
  --db-accent: #2563eb;
  --db-bg-start: color-mix(in srgb, var(--db-accent) 9%, var(--app-surface));
  --db-bg-end: color-mix(in srgb, var(--db-accent) 17%, var(--app-surface-muted));
  --db-ink: color-mix(in srgb, var(--db-accent) 24%, var(--app-text));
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
    radial-gradient(circle at 82% 20%, color-mix(in srgb, var(--db-accent) 20%, transparent), transparent 56%),
    linear-gradient(135deg, var(--db-bg-start) 0%, var(--db-bg-end) 100%);
}

.dubbing-card__media.is-active-video {
  background: #10131e;
}

.dubbing-card__media video {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.dubbing-bleed-frame {
  position: absolute;
  inset: 0;
}

.dubbing-card__poster {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1);
}

.dubbing-card:hover .dubbing-bleed-frame .dubbing-card__poster {
  transform: scale(1.035);
}

.dubbing-frosted-backdrop {
  position: absolute;
  inset: 0;
  overflow: hidden;
  background: var(--app-surface-muted);
}

.dubbing-frosted-backdrop__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  filter: blur(26px) saturate(1.35) brightness(1.08);
  transform: scale(1.22);
  opacity: 0.72;
}

.dubbing-frosted-backdrop__veil {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--app-surface) 38%, transparent) 0%,
    color-mix(in srgb, var(--app-surface) 56%, transparent) 100%
  );
}

:root[data-app-theme='dark'] .dubbing-frosted-backdrop__img {
  filter: blur(26px) saturate(1.25) brightness(0.65);
  opacity: 0.8;
}

.dubbing-poster-frame {
  position: relative;
  z-index: 1;
  height: calc(100% - 14px);
  aspect-ratio: var(--media-ratio, 9 / 16);
  max-width: calc(100% - 24px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow: 0 10px 24px rgb(15 23 42 / 16%), 0 0 0 1px rgb(255 255 255 / 48%);
}

.dubbing-letterbox-frame {
  position: relative;
  z-index: 1;
  width: calc(100% - 18px);
  aspect-ratio: var(--media-ratio, 21 / 9);
  max-height: calc(100% - 20px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow: 0 10px 24px rgb(15 23 42 / 16%), 0 0 0 1px rgb(255 255 255 / 48%);
}

:root[data-app-theme='dark'] .dubbing-poster-frame,
:root[data-app-theme='dark'] .dubbing-letterbox-frame {
  box-shadow: 0 12px 26px rgb(0 0 0 / 38%), 0 0 0 1px rgb(255 255 255 / 14%);
}

.dubbing-card__play-trigger {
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
  color: var(--db-ink);
  background: transparent;
  font: inherit;
  cursor: pointer;
}

.dubbing-card__play-trigger.is-over-poster {
  background: radial-gradient(circle at 50% 50%, rgb(15 18 28 / 22%), transparent 64%);
}

.dubbing-card__play-btn {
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

.dubbing-card__play-trigger:hover .dubbing-card__play-btn {
  transform: scale(1.08);
  background: var(--app-accent);
  color: var(--wb-on-accent, #fff);
}

.dubbing-card__play-trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.dubbing-card__play-trigger small {
  color: var(--db-ink);
  opacity: 0.78;
  font-size: 11.5px;
  font-weight: 560;
}

.dubbing-card__ratio-chip {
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

.dubbing-aspect-glyph {
  display: inline-block;
  box-sizing: border-box;
  border: 1.5px solid currentColor;
  border-radius: 2px;
  opacity: 0.8;
}

.dubbing-card__kind {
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

.dubbing-card__kind svg {
  color: var(--app-accent);
}

.dubbing-card__switch {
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

.dubbing-card__switch button {
  border: 0;
  padding: 3px 8px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: transparent;
  font-size: 11px;
  font-weight: 620;
  cursor: pointer;
}

.dubbing-card__switch button.is-active {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
}

.dubbing-card__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 11px;
  padding: 13px 15px 13px;
  min-width: 0;
}

.dubbing-card__heading {
  display: grid;
  gap: 5px;
  min-width: 0;
}

.dubbing-card__title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.dubbing-card__title-row h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 680;
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dubbing-card__meta {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.dubbing-card__panel {
  margin: 0;
  padding: 10px 11px;
  border-radius: 11px;
  border: 1px solid color-mix(in srgb, var(--app-border) 72%, transparent);
  background: var(--app-surface-muted);
  min-height: 76px;
}

.dubbing-card__summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 12px;
  align-content: center;
}

.dubbing-card__summary > div {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.dubbing-card__summary span {
  color: var(--app-text-muted);
  font-size: 11px;
}

.dubbing-card__summary strong {
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.dubbing-card__artifact-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.artifact-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 22px;
  padding: 0 7px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  font: inherit;
  font-size: 10.5px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 140ms ease, color 140ms ease;
}

.artifact-chip:hover:not(:disabled) {
  border-color: var(--app-accent);
  color: var(--app-accent);
}

.artifact-chip:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.dubbing-card__progress {
  display: grid;
  align-content: center;
  gap: 8px;
  font-size: 11.5px;
}

.dubbing-card__progress-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--app-text-secondary);
}

.dubbing-card__progress-row strong {
  color: var(--app-accent);
  font-variant-numeric: tabular-nums;
}

.dubbing-card__track {
  display: block;
  width: 100%;
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 10%, transparent);
}

.dubbing-card__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--app-accent);
  transition: width 240ms ease;
}

.dubbing-card__error {
  display: flex;
  align-items: center;
  color: var(--creation-danger);
  font-size: 11.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.dubbing-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 9px;
  border-top: 1px solid var(--app-border);
  min-height: 31px;
}

.dubbing-card__footer-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  min-width: 0;
}

.dubbing-card__cost {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  color: var(--app-accent);
  font-size: 12px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.dubbing-card__time {
  white-space: nowrap;
  color: var(--app-text-muted);
  font-size: 11.5px;
}

.dubbing-card__title-link {
  color: inherit;
  text-decoration: none;
}

.dubbing-card__title-link:hover {
  color: var(--app-accent);
}

.dubbing-card__detail-link {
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

.dubbing-card__detail-link:hover {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 45%, var(--app-border));
  background: var(--app-accent-soft);
}

.dubbing-card__detail-link:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.dubbing-card__actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

@media (prefers-reduced-motion: reduce) {
  .dubbing-card,
  .dubbing-card__poster {
    transition: none;
  }
}
</style>
