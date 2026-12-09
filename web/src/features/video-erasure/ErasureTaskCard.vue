<script setup lang="ts">
import { ref } from 'vue'
import { Captions, Coins, Download, Eraser, Trash2 } from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import { api, mediaUrl, statusLabel } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import { tr } from '@/i18n'
import { appConfirm } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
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
const deleting = ref(false)
const downloading = ref(false)

function isActiveStatus(status: number): boolean {
  return status === TaskStatusEnum.PENDING || status === TaskStatusEnum.PROCESSING || status === TaskStatusEnum.QUEUED
}

function kindLabel(kind: ErasureKind): string {
  return kind === 'remove_watermark' ? tr('AI去水印') : tr('AI去字幕')
}

function stageLabel(stage: string): string {
  const map: Record<string, string> = {
    queued: tr('排队中'),
    uploading: tr('正在上传至处理节点'),
    processing: tr('AI 正在自动检测并消除'),
    saving: tr('正在保存成片'),
    completed: tr('处理完成'),
    failed: tr('处理失败'),
  }
  return map[stage] || stage
}

function badgeTone(status: number): 'accent' | 'success' | 'danger' | 'neutral' {
  if (status === TaskStatusEnum.COMPLETED) return 'success'
  if (status === TaskStatusEnum.FAILED) return 'danger'
  if (isActiveStatus(status)) return 'accent'
  return 'neutral'
}

function activePreviewUrl(): string {
  if (previewMode.value === 'source' || !props.task.result_url) {
    return mediaUrl(props.task.source_url)
  }
  return mediaUrl(props.task.result_url)
}

async function downloadResult() {
  if (downloading.value || !props.task.result_url) return
  downloading.value = true
  try {
    const stem = props.task.source_filename.replace(/\.[^.]+$/, '') || 'video'
    const suffix = props.task.kind === 'remove_watermark' ? 'no-watermark' : 'no-subtitles'
    await api.downloadErasureVideo(props.task.id, `${stem}-${suffix}.mp4`)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('下载失败'))
  } finally {
    downloading.value = false
  }
}

async function removeTask() {
  if (deleting.value || isActiveStatus(props.task.status) || !props.editable) return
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
    <div class="erasure-card__media">
      <video controls preload="metadata" :src="activePreviewUrl()" />
      <span class="erasure-card__kind" :class="`is-${task.kind}`">
        <Eraser v-if="task.kind === 'remove_watermark'" :size="12" aria-hidden="true" />
        <Captions v-else :size="12" aria-hidden="true" />
        {{ kindLabel(task.kind) }}
      </span>
      <div v-if="task.result_url" class="erasure-card__switch" role="group" :aria-label="tr('画面切换')">
        <button
          type="button"
          :class="{ 'is-active': previewMode !== 'source' }"
          @click="previewMode = 'result'"
        >{{ tr('成片') }}</button>
        <button
          type="button"
          :class="{ 'is-active': previewMode === 'source' }"
          @click="previewMode = 'source'"
        >{{ tr('原片') }}</button>
      </div>
    </div>

    <div class="erasure-card__body">
      <div class="erasure-card__title-row">
        <h3 :title="task.source_filename">{{ task.source_filename }}</h3>
        <AppBadge :tone="badgeTone(task.status)">{{ statusLabel(task.status) }}</AppBadge>
      </div>
      <p class="erasure-card__meta">
        {{ task.source_duration_seconds.toFixed(2) }} {{ tr('秒') }}
        · {{ task.source_width }}×{{ task.source_height }}
        <template v-if="task.model_name"> · {{ task.model_name }}</template>
        · {{ describeErasureParamsSummary(task.params, tr) }}
      </p>

      <div v-if="isActiveStatus(task.status)" class="erasure-card__progress" aria-live="polite">
        <div>
          <span>{{ stageLabel(task.stage) }}</span>
          <span>{{ task.progress }}%</span>
        </div>
        <progress :value="task.progress" max="100" />
      </div>

      <p v-else-if="task.status === TaskStatusEnum.FAILED" class="erasure-card__error" role="alert">
        {{ task.error_message || tr('处理失败，未扣除费用') }}
      </p>

      <footer class="erasure-card__footer">
        <span class="erasure-card__cost">
          <Coins :size="13" aria-hidden="true" />
          {{ task.actual_cost != null ? `${tr('实扣')} ${money(task.actual_cost)}` : `${tr('预估')} ${money(task.estimated_cost)}` }}
        </span>
        <div class="erasure-card__actions">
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
.erasure-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 3px 14px rgb(35 39 55 / 3%);
  transition: border-color 160ms ease, box-shadow 160ms ease;
}

.erasure-card:hover,
.erasure-card:focus-within {
  border-color: var(--app-border-strong);
  box-shadow: 0 8px 24px rgb(35 39 55 / 7%);
}

.erasure-card__media {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #000;
}

.erasure-card__media video {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.erasure-card__kind {
  position: absolute;
  top: 10px;
  left: 10px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  color: #fff;
  background: rgb(16 18 24 / 72%);
  font-size: 11px;
  font-weight: 600;
  backdrop-filter: blur(6px);
}

.erasure-card__switch {
  position: absolute;
  top: 10px;
  right: 10px;
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border-radius: 999px;
  background: rgb(16 18 24 / 72%);
  backdrop-filter: blur(6px);
}

.erasure-card__switch button {
  border: 0;
  padding: 2px 8px;
  border-radius: 999px;
  color: rgb(255 255 255 / 78%);
  background: transparent;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.erasure-card__switch button.is-active {
  color: #fff;
  background: var(--app-accent);
}

.erasure-card__body {
  display: grid;
  flex: 1;
  align-content: start;
  gap: 8px;
  padding: 15px 16px;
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
  font-weight: 650;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.erasure-card__meta {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.erasure-card__progress {
  display: grid;
  gap: 5px;
  color: var(--app-text-secondary);
  font-size: 11px;
}

.erasure-card__progress > div {
  display: flex;
  justify-content: space-between;
}

.erasure-card__progress progress {
  width: 100%;
  height: 6px;
  accent-color: var(--app-accent);
}

.erasure-card__error {
  margin: 0;
  color: var(--app-danger);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.erasure-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--app-border);
}

.erasure-card__cost {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.erasure-card__actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
</style>
