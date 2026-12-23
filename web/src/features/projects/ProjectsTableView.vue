<script setup lang="ts">
import { ref } from 'vue'
import {
  ArrowUpDown,
  Captions,
  Clapperboard,
  Download,
  Eraser,
  FileText,
  Film,
  Languages,
  Play,
  Sparkles,
  SplitSquareHorizontal,
  Trash2,
  Volume2,
  X,
} from 'lucide-vue-next'
import { api, mediaUrl, statusLabel } from '@/api'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import ProjectCover from '@/components/ProjectCover.vue'
import { money } from '@/features/billing/recordDisplay'
import {
  erasureKindLabel,
  erasureTaskStatusLabel,
  isDubbingTaskActive,
  isErasureTaskActive,
  isErasureTaskDraft,
  resolveErasureAspectMeta,
  resolveProjectAspectMeta,
  resolveProjectCoverSources,
  resolveProjectStateLabel,
  resolveProjectSubtitle,
  resolveTableProgressSummary,
  type UnifiedWorkItem,
} from '@/features/projects/projectDisplay'
import { describeErasureParamsSummary } from '@/features/video-erasure/erasureRegions'
import { tr } from '@/i18n'
import { appConfirm } from '@/shared/confirmDialog'
import { fallbackImage } from '@/shared/mediaFallback'
import { notice } from '@/shared/notice'
import { projectDate, projectSourceLabel } from '@/shared/projectOverview'
import { projectEntryRoute, projectSource } from '@/shared/shortDramaProject'
import { TaskStatusEnum, type DubbingTaskItem, type ErasureTaskItem, type ProjectOverviewItem } from '@/types'

const props = withDefaults(defineProps<{
  entries: UnifiedWorkItem[]
  editable: boolean
  exportOnly?: boolean
  showBilling?: boolean
  costs: Map<number, number>
  pendingCosts: Map<number, number>
  costState: 'loading' | 'ready' | 'error'
  deletingIds: Set<number>
  exportingIds: Map<number, AbortController>
  sort?: string
  allowSort?: boolean
  activeProjectId?: number | null
}>(), {
  exportOnly: false,
  showBilling: false,
  sort: 'updated',
  allowSort: true,
  activeProjectId: null,
})

const emit = defineEmits<{
  selectProject: [project: ProjectOverviewItem, tab: 'shots' | 'finished']
  download: [project: ProjectOverviewItem]
  cancelDownload: [projectId: number]
  remove: [project: ProjectOverviewItem]
  erasureRemoved: [taskId: string]
  dubbingRemoved: [taskId: string]
  changeSort: [value: string]
}>()

const failedThumbs = ref<Set<string>>(new Set())
const portraitLoadedThumbs = ref<Set<string>>(new Set())
const downloadingErasureIds = ref<Set<string>>(new Set())
const deletingErasureIds = ref<Set<string>>(new Set())
const downloadingDubbingKeys = ref<Set<string>>(new Set())
const deletingDubbingIds = ref<Set<string>>(new Set())
const previewTask = ref<ErasureTaskItem | null>(null)
const previewDubbingTask = ref<DubbingTaskItem | null>(null)
const previewMode = ref<'result' | 'source'>('result')

function isProjectPortraitThumb(key: string, project: ProjectOverviewItem): boolean {
  if (portraitLoadedThumbs.value.has(key)) return true
  return resolveProjectAspectMeta(project).orientation !== 'landscape'
}

function onThumbLoad(event: Event, key: string) {
  const img = event.currentTarget as HTMLImageElement
  if (img.naturalWidth > 0 && img.naturalHeight > 0 && img.naturalWidth / img.naturalHeight <= 1.08) {
    portraitLoadedThumbs.value = new Set([...portraitLoadedThumbs.value, key])
  }
}

function markThumbFailed(key: string) {
  failedThumbs.value = new Set([...failedThumbs.value, key])
}

function onThumbError(event: Event, key: string, fallback: string | null) {
  if (fallback) {
    fallbackImage(event, mediaUrl(fallback))
    const img = event.currentTarget as HTMLImageElement
    if (!img.hidden) return
  }
  markThumbFailed(key)
}

function toggleColumnSort(column: 'name' | 'cost' | 'updated') {
  if (!props.allowSort) return
  if (column === 'name') {
    emit('changeSort', props.sort === 'name' ? 'updated' : 'name')
    return
  }
  if (column === 'cost') {
    emit('changeSort', props.sort === 'cost_desc' ? 'cost_asc' : 'cost_desc')
    return
  }
  emit('changeSort', props.sort === 'updated' ? 'created' : 'updated')
}

function sourceTone(project: ProjectOverviewItem): 'accent' | 'warning' | 'success' {
  const src = projectSource(project)
  if (src === 'remake') return 'warning'
  if (src === 'clip') return 'success'
  return 'accent'
}

function projectStatusTone(project: ProjectOverviewItem): 'success' | 'accent' | 'neutral' {
  if (project.production.state === 'ready') return 'success'
  if (project.production.state === 'in_progress') return 'accent'
  return 'neutral'
}

function erasureStatusTone(status: number): 'success' | 'danger' | 'accent' | 'neutral' {
  if (status === TaskStatusEnum.COMPLETED) return 'success'
  if (status === TaskStatusEnum.FAILED) return 'danger'
  if (isErasureTaskActive({ status })) return 'accent'
  return 'neutral'
}

function formatProjectCost(projectId: number): { text: string; pending: boolean } {
  const hasPending = props.pendingCosts.has(projectId)
  const val = props.costs.get(projectId) ?? 0
  if (props.costState === 'loading') return { text: tr('正在读取…'), pending: true }
  if (props.costState === 'error') return { text: tr('读取失败'), pending: true }
  if (hasPending && val <= 0) return { text: tr('待结算'), pending: true }
  return { text: money(val), pending: false }
}

function onTableProjectClick(event: MouseEvent, project: ProjectOverviewItem) {
  if (props.exportOnly || projectSource(project) === 'clip') return
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
  event.preventDefault()
  emit('selectProject', project, 'shots')
}

function openErasurePreview(task: ErasureTaskItem) {
  previewDubbingTask.value = null
  previewTask.value = task
  previewMode.value = task.result_url ? 'result' : 'source'
}

function openDubbingPreview(task: DubbingTaskItem) {
  previewTask.value = null
  previewDubbingTask.value = task
  previewMode.value = task.result_video_url ? 'result' : 'source'
}

function dubbingDisplayTitle(task: DubbingTaskItem): string {
  if (task.novel_name) {
    const ep = task.episode_number ? tr('第 {p0} 集', { p0: task.episode_number }) : ''
    const sub = task.episode_title || task.source_filename
    return [task.novel_name, ep, sub].filter(Boolean).join(' · ')
  }
  return task.source_filename
}

async function downloadDubbing(task: DubbingTaskItem, artifact: 'video' | 'subtitle') {
  const key = `${task.id}:${artifact}`
  if (downloadingDubbingKeys.value.has(key)) return
  downloadingDubbingKeys.value = new Set([...downloadingDubbingKeys.value, key])
  try {
    const stem = task.source_filename.replace(/\.[^.]+$/, '') || 'episode'
    const filename = artifact === 'video'
      ? `${stem}-${task.target_language}.mp4`
      : `${stem}.${task.target_language}.srt`
    await api.downloadDubbingArtifact(task.id, artifact, filename)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('下载文件失败'))
  } finally {
    downloadingDubbingKeys.value = new Set([...downloadingDubbingKeys.value].filter(item => item !== key))
  }
}

async function deleteDubbing(task: DubbingTaskItem) {
  if (deletingDubbingIds.value.has(task.id) || isDubbingTaskActive(task) || !props.editable) return
  if (!await appConfirm({
    title: tr('删除该出海译制记录？'),
    message: tr('将移除「{p0}」的 {p1} 译制记录及生成产物。', {
      p0: task.source_filename,
      p1: task.target_language_label,
    }),
    confirmLabel: tr('确认删除'),
    tone: 'danger',
  })) return
  deletingDubbingIds.value = new Set([...deletingDubbingIds.value, task.id])
  try {
    await api.deleteDubbingTask(task.id)
    emit('dubbingRemoved', task.id)
    notice.success(tr('译制记录已删除'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('删除失败'))
  } finally {
    deletingDubbingIds.value = new Set([...deletingDubbingIds.value].filter(id => id !== task.id))
  }
}

async function downloadErasure(task: ErasureTaskItem) {
  if (downloadingErasureIds.value.has(task.id) || !task.result_url) return
  downloadingErasureIds.value = new Set([...downloadingErasureIds.value, task.id])
  try {
    const stem = task.source_filename.replace(/\.[^.]+$/, '') || 'video'
    let suffix = 'no-subtitles'
    if (task.kind === 'remove_watermark') suffix = 'no-watermark'
    else if (task.kind === 'enhance_video') suffix = `enhanced-${String(task.params?.resolution || '1080p').toLowerCase()}`
    else if (task.kind === 'enhance_audio') suffix = 'audio-enhanced'
    await api.downloadErasureVideo(task.id, `${stem}-${suffix}.mp4`)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('下载失败'))
  } finally {
    downloadingErasureIds.value = new Set([...downloadingErasureIds.value].filter(id => id !== task.id))
  }
}

async function deleteErasure(task: ErasureTaskItem) {
  if (deletingErasureIds.value.has(task.id) || isErasureTaskActive(task) || !props.editable) return
  if (!await appConfirm({
    title: tr('删除处理记录「{p0}」？', { p0: task.source_filename }),
    get message() { return tr('删除会移除原视频与结果成片文件，账单消费记录将保留且不退费。') },
    get confirmLabel() { return tr('删除记录') },
    tone: 'danger',
  })) return
  deletingErasureIds.value = new Set([...deletingErasureIds.value, task.id])
  try {
    await api.deleteErasureTask(task.id)
    emit('erasureRemoved', task.id)
    notice.success(tr('已删除任务记录'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('删除失败'))
  } finally {
    deletingErasureIds.value = new Set([...deletingErasureIds.value].filter(id => id !== task.id))
  }
}
</script>

<template>
  <div class="projects-table-shell">
    <div class="projects-table-scroll">
      <table class="projects-table" :aria-label="tr('创作列表表格')">
        <thead>
          <tr>
            <th scope="col" class="col-work">
              <button v-if="allowSort" type="button" class="th-sort-btn" @click="toggleColumnSort('name')">
                <span>{{ tr('作品 / 名称') }}</span>
                <ArrowUpDown :size="12" aria-hidden="true" />
              </button>
              <span v-else>{{ tr('作品 / 名称') }}</span>
            </th>
            <th scope="col" class="col-source">{{ tr('创作来源') }}</th>
            <th scope="col" class="col-state">{{ tr('状态') }}</th>
            <th scope="col" class="col-progress">{{ tr('制作进度与规模') }}</th>
            <th v-if="showBilling" scope="col" class="col-cost">
              <button v-if="allowSort" type="button" class="th-sort-btn is-right" @click="toggleColumnSort('cost')">
                <span>{{ tr('已花费') }}</span>
                <ArrowUpDown :size="12" aria-hidden="true" />
              </button>
              <span v-else>{{ tr('已花费') }}</span>
            </th>
            <th scope="col" class="col-updated">
              <button v-if="allowSort" type="button" class="th-sort-btn" @click="toggleColumnSort('updated')">
                <span>{{ tr('最近更新') }}</span>
                <ArrowUpDown :size="12" aria-hidden="true" />
              </button>
              <span v-else>{{ tr('最近更新') }}</span>
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="entry in entries" :key="entry.key">
            <!-- Project Row (Series / Remake / Clip) -->
            <tr
              v-if="entry.kind === 'project'"
              class="projects-table__row"
              :class="{
                'is-deleting': deletingIds.has(entry.project.id),
                'is-active': activeProjectId === entry.project.id,
              }"
              data-test="projects-table-row"
            >
              <td class="col-work">
                <component
                  :is="exportOnly ? 'div' : projectSource(entry.project) === 'clip' ? 'RouterLink' : 'a'"
                  :to="!exportOnly && projectSource(entry.project) === 'clip' ? projectEntryRoute(entry.project) : undefined"
                  :href="!exportOnly && projectSource(entry.project) !== 'clip' ? `#/projects?project=${entry.project.id}` : undefined"
                  class="work-cell"
                  @click="onTableProjectClick($event, entry.project)"
                >
                  <div class="work-cell__thumb" :class="{ 'is-portrait': isProjectPortraitThumb(entry.key, entry.project) }">
                    <img
                      v-if="resolveProjectCoverSources(entry.project).primary && !failedThumbs.has(entry.key)"
                      :src="mediaUrl(resolveProjectCoverSources(entry.project).primary!)"
                      alt=""
                      loading="lazy"
                      decoding="async"
                      @load="onThumbLoad($event, entry.key)"
                      @error="onThumbError($event, entry.key, resolveProjectCoverSources(entry.project).fallback)"
                    />
                    <span
                      v-else-if="projectSource(entry.project) === 'remake'"
                      class="work-cell__icon is-remake"
                      aria-hidden="true"
                    ><Film :size="15" /></span>
                    <span
                      v-else-if="projectSource(entry.project) === 'clip'"
                      class="work-cell__icon is-clip"
                      aria-hidden="true"
                    ><Sparkles :size="15" /></span>
                    <ProjectCover
                      v-else
                      class="work-cell__cover"
                      :max-width="isProjectPortraitThumb(entry.key, entry.project) ? 28 : 64"
                      :max-height="38"
                      :aspect-ratio="isProjectPortraitThumb(entry.key, entry.project) ? '9:16' : '16:9'"
                      :title="entry.project.name"
                      :seed="entry.project.id ?? entry.project.name"
                      :alt="entry.project.name"
                    />
                  </div>
                  <div class="work-cell__copy">
                    <div class="work-cell__title-line">
                      <strong class="work-cell__title" :title="entry.project.name">{{ entry.project.name }}</strong>
                    </div>
                    <div class="work-cell__sub-line">
                      <span class="work-cell__sub" :title="resolveProjectSubtitle(entry.project)">
                        {{ resolveProjectSubtitle(entry.project) }}
                      </span>
                      <span
                        v-for="tag in (entry.project.tags ?? []).filter(Boolean).slice(0, 2)"
                        :key="tag"
                        class="work-cell__tag"
                      >{{ tag }}</span>
                    </div>
                  </div>
                </component>
              </td>

              <td class="col-source">
                <AppBadge size="sm" :tone="sourceTone(entry.project)">
                  <Clapperboard v-if="projectSource(entry.project) === 'series'" :size="11" aria-hidden="true" />
                  <Film v-else-if="projectSource(entry.project) === 'remake'" :size="11" aria-hidden="true" />
                  <Sparkles v-else :size="11" aria-hidden="true" />
                  {{ projectSourceLabel(projectSource(entry.project)) }}
                </AppBadge>
              </td>

              <td class="col-state">
                <AppBadge size="sm" :tone="projectStatusTone(entry.project)">
                  {{ resolveProjectStateLabel(entry.project) }}
                </AppBadge>
              </td>

              <td class="col-progress">
                <div class="progress-cell">
                  <span class="progress-cell__head">{{ resolveTableProgressSummary(entry.project).headline }}</span>
                  <span
                    v-if="resolveTableProgressSummary(entry.project).ratio !== null"
                    class="progress-cell__bar"
                    aria-hidden="true"
                  >
                    <i :style="{ width: `${Math.round((resolveTableProgressSummary(entry.project).ratio ?? 0) * 100)}%` }" />
                  </span>
                  <small class="progress-cell__sub">{{ resolveTableProgressSummary(entry.project).subline }}</small>
                </div>
              </td>

              <td v-if="showBilling" class="col-cost">
                <span
                  class="cost-cell"
                  :class="{ 'is-pending': formatProjectCost(entry.project.id).pending }"
                >{{ formatProjectCost(entry.project.id).text }}</span>
              </td>

              <td class="col-updated">
                <time
                  class="date-cell"
                  :datetime="entry.project.production.latest_activity_at"
                  :title="entry.project.production.latest_activity_at"
                >{{ projectDate(entry.project.production.latest_activity_at) }}</time>
              </td>

              <td class="col-actions">
                <div class="row-actions">
                  <RouterLink
                    v-if="!exportOnly && projectSource(entry.project) === 'clip'"
                    :to="projectEntryRoute(entry.project)"
                    class="row-action-link is-primary"
                  >
                    {{ tr('详情') }}
                  </RouterLink>
                  <a
                    v-else-if="!exportOnly"
                    :href="`#/projects?project=${entry.project.id}`"
                    class="row-action-link is-primary"
                    @click="onTableProjectClick($event, entry.project)"
                  >
                    {{ tr('详情') }}
                  </a>
                  <button
                    v-if="!exportOnly && entry.project.production.completed_episode_count"
                    type="button"
                    class="row-action-link is-success"
                    :title="tr('查看成片')"
                    @click="emit('selectProject', entry.project, 'finished')"
                  >
                    <span>{{ tr('成片') }}</span>
                    <Play :size="11" aria-hidden="true" />
                  </button>
                  <AppButton
                    v-if="editable"
                    variant="ghost"
                    size="sm"
                    :icon-only="!exportOnly && !exportingIds.has(entry.project.id)"
                    :aria-label="exportingIds.has(entry.project.id) ? tr('取消导出') : tr('导出作品')"
                    :title="exportingIds.has(entry.project.id) ? tr('取消导出') : tr('导出作品')"
                    @click="exportingIds.has(entry.project.id) ? emit('cancelDownload', entry.project.id) : emit('download', entry.project)"
                  >
                    <Download v-if="!exportingIds.has(entry.project.id)" :size="14" aria-hidden="true" />
                    <span v-if="exportOnly || exportingIds.has(entry.project.id)">
                      {{ exportingIds.has(entry.project.id) ? tr('取消导出') : tr('导出作品') }}
                    </span>
                  </AppButton>
                  <AppButton
                    v-if="editable && !exportOnly"
                    variant="ghost"
                    size="sm"
                    icon-only
                    class="row-delete-btn"
                    :disabled="exportingIds.has(entry.project.id) || deletingIds.has(entry.project.id)"
                    :aria-label="tr('删除项目：{p0}', { p0: entry.project.name })"
                    :title="tr('删除项目')"
                    @click="emit('remove', entry.project)"
                  >
                    <Trash2 :size="14" aria-hidden="true" />
                  </AppButton>
                </div>
              </td>
            </tr>

            <!-- Erasure Task Row (Watermark / Subtitle Removal) -->
            <tr
              v-else-if="entry.kind === 'erasure'"
              class="projects-table__row"
              data-test="projects-table-row"
            >
              <td class="col-work">
                <div class="work-cell is-clickable" @click="openErasurePreview(entry.task)">
                  <div class="work-cell__thumb" :class="{ 'is-portrait': resolveErasureAspectMeta(entry.task).orientation === 'portrait' }">
                    <img
                      v-if="(entry.task.poster_thumbnail_url || entry.task.poster_url) && !failedThumbs.has(entry.key)"
                      :src="mediaUrl((entry.task.poster_thumbnail_url || entry.task.poster_url)!)"
                      alt=""
                      loading="lazy"
                      decoding="async"
                      @load="onThumbLoad($event, entry.key)"
                      @error="onThumbError($event, entry.key, entry.task.poster_url || null)"
                    />
                    <span v-else class="work-cell__icon is-erasure" aria-hidden="true">
                      <Eraser v-if="entry.task.kind === 'remove_watermark'" :size="15" />
                      <Captions v-else-if="entry.task.kind === 'remove_subtitles'" :size="15" />
                      <Sparkles v-else-if="entry.task.kind === 'enhance_video'" :size="15" />
                      <Volume2 v-else :size="15" />
                    </span>
                  </div>
                  <div class="work-cell__copy">
                    <div class="work-cell__title-line">
                      <strong class="work-cell__title" :title="entry.task.source_filename">{{ entry.task.source_filename }}</strong>
                    </div>
                    <span class="work-cell__sub">
                      {{ describeErasureParamsSummary(entry.task.params, tr, entry.task.kind) }}
                    </span>
                  </div>
                </div>
              </td>

              <td class="col-source">
                <AppBadge size="sm" tone="neutral">
                  <Eraser v-if="entry.task.kind === 'remove_watermark'" :size="11" aria-hidden="true" />
                  <Captions v-else-if="entry.task.kind === 'remove_subtitles'" :size="11" aria-hidden="true" />
                  <Sparkles v-else-if="entry.task.kind === 'enhance_video'" :size="11" aria-hidden="true" />
                  <Volume2 v-else :size="11" aria-hidden="true" />
                  {{ erasureKindLabel(entry.task.kind) }}
                </AppBadge>
              </td>

              <td class="col-state">
                <AppBadge size="sm" :tone="isErasureTaskDraft(entry.task) ? 'neutral' : erasureStatusTone(entry.task.status)">
                  {{ erasureTaskStatusLabel(entry.task, statusLabel) }}
                </AppBadge>
              </td>

              <td class="col-progress">
                <div class="progress-cell">
                  <span class="progress-cell__head">
                    {{ isErasureTaskActive(entry.task) ? `${tr('处理进度')} ${entry.task.progress}%` : `${entry.task.source_duration_seconds.toFixed(1)}s · ${entry.task.source_width}×${entry.task.source_height}` }}
                  </span>
                  <span v-if="isErasureTaskActive(entry.task)" class="progress-cell__bar" aria-hidden="true">
                    <i :style="{ width: `${entry.task.progress}%` }" />
                  </span>
                  <small v-if="entry.task.error_message" class="progress-cell__sub is-danger">{{ entry.task.error_message }}</small>
                  <small v-else-if="isErasureTaskDraft(entry.task)" class="progress-cell__sub">{{ tr('草稿待确认提示词，尚未扣费') }}</small>
                  <small v-else class="progress-cell__sub">{{ entry.task.result_url ? tr('成片已生成，支持原片对比') : tr('视频智能消除') }}</small>
                </div>
              </td>

              <td v-if="showBilling" class="col-cost">
                <span class="cost-cell">
                  {{ money(entry.task.actual_cost ?? entry.task.estimated_cost ?? 0) }}
                </span>
              </td>

              <td class="col-updated">
                <time class="date-cell" :datetime="entry.task.updated_at" :title="entry.task.updated_at">
                  {{ projectDate(entry.task.updated_at) }}
                </time>
              </td>

              <td class="col-actions">
                <div class="row-actions">
                  <RouterLink
                    :to="`/video-edit/${entry.task.id}`"
                    class="row-detail-link"
                    :title="tr('前后效果对比详情')"
                  >
                    <SplitSquareHorizontal :size="13" aria-hidden="true" />{{ tr('对比') }}
                  </RouterLink>
                  <AppButton
                    variant="ghost"
                    size="sm"
                    :aria-label="tr('预览视频')"
                    @click="openErasurePreview(entry.task)"
                  >
                    <Play :size="13" aria-hidden="true" />{{ tr('预览') }}
                  </AppButton>
                  <AppButton
                    v-if="entry.task.result_url"
                    variant="ghost"
                    size="sm"
                    icon-only
                    :loading="downloadingErasureIds.has(entry.task.id)"
                    :aria-label="tr('下载')"
                    :title="tr('下载')"
                    @click="downloadErasure(entry.task)"
                  >
                    <Download :size="14" aria-hidden="true" />
                  </AppButton>
                  <AppButton
                    v-if="editable"
                    variant="ghost"
                    size="sm"
                    icon-only
                    class="row-delete-btn"
                    :disabled="isErasureTaskActive(entry.task) || deletingErasureIds.has(entry.task.id)"
                    :loading="deletingErasureIds.has(entry.task.id)"
                    :aria-label="tr('删除任务')"
                    :title="tr('删除任务')"
                    @click="deleteErasure(entry.task)"
                  >
                    <Trash2 :size="14" aria-hidden="true" />
                  </AppButton>
                </div>
              </td>
            </tr>

            <!-- Drama Dubbing Task Row (短剧出海) -->
            <tr
              v-else
              class="projects-table__row"
              data-test="projects-table-row"
            >
              <td class="col-work">
                <div class="work-cell is-clickable" @click="openDubbingPreview(entry.task)">
                  <div class="work-cell__thumb" :class="{ 'is-portrait': resolveErasureAspectMeta(entry.task).orientation === 'portrait' }">
                    <img
                      v-if="(entry.task.poster_thumbnail_url || entry.task.poster_url) && !failedThumbs.has(entry.key)"
                      :src="mediaUrl((entry.task.poster_thumbnail_url || entry.task.poster_url)!)"
                      alt=""
                      loading="lazy"
                      decoding="async"
                      @load="onThumbLoad($event, entry.key)"
                      @error="onThumbError($event, entry.key, entry.task.poster_url || null)"
                    />
                    <span v-else class="work-cell__icon is-erasure" aria-hidden="true">
                      <Languages :size="15" />
                    </span>
                  </div>
                  <div class="work-cell__copy">
                    <div class="work-cell__title-line">
                      <strong class="work-cell__title" :title="dubbingDisplayTitle(entry.task)">
                        {{ dubbingDisplayTitle(entry.task) }}
                      </strong>
                    </div>
                    <span class="work-cell__sub">
                      {{ entry.task.target_language_label }} · {{ entry.task.mode === 'custom_subtitle' ? tr('外部 SRT 字幕配音') : tr('AI 自动翻译与声纹克隆') }}
                    </span>
                  </div>
                </div>
              </td>

              <td class="col-source">
                <AppBadge size="sm" tone="accent">
                  <Languages :size="11" aria-hidden="true" />
                  {{ tr('短剧出海') }}
                </AppBadge>
              </td>

              <td class="col-state">
                <AppBadge size="sm" :tone="isErasureTaskDraft(entry.task) ? 'neutral' : erasureStatusTone(entry.task.status)">
                  {{ erasureTaskStatusLabel(entry.task, statusLabel) }}
                </AppBadge>
              </td>

              <td class="col-progress">
                <div class="progress-cell">
                  <span class="progress-cell__head">
                    {{ isDubbingTaskActive(entry.task) ? `${tr('处理进度')} ${entry.task.progress}%` : `${entry.task.source_duration_seconds.toFixed(1)}s · ${entry.task.source_width}×${entry.task.source_height}` }}
                  </span>
                  <span v-if="isDubbingTaskActive(entry.task)" class="progress-cell__bar" aria-hidden="true">
                    <i :style="{ width: `${entry.task.progress}%` }" />
                  </span>
                  <small v-if="entry.task.error_message" class="progress-cell__sub is-danger">{{ entry.task.error_message }}</small>
                  <small v-else class="progress-cell__sub">{{ entry.task.result_video_url ? tr('译制成片已就绪，支持原片对比与字幕下载') : tr('多语种声纹翻配') }}</small>
                </div>
              </td>

              <td v-if="showBilling" class="col-cost">
                <span class="cost-cell">
                  {{ money(Number(entry.task.actual_cost ?? entry.task.estimated_cost ?? 0)) }}
                </span>
              </td>

              <td class="col-updated">
                <time class="date-cell" :datetime="entry.task.updated_at" :title="entry.task.updated_at">
                  {{ projectDate(entry.task.updated_at) }}
                </time>
              </td>

              <td class="col-actions">
                <div class="row-actions">
                  <RouterLink
                    :to="`/drama-translation/${entry.task.id}`"
                    class="row-detail-link"
                    :title="tr('短剧出海译制前后对比详情')"
                  >
                    <SplitSquareHorizontal :size="13" aria-hidden="true" />{{ tr('对比') }}
                  </RouterLink>
                  <AppButton
                    variant="ghost"
                    size="sm"
                    :aria-label="tr('预览视频')"
                    @click="openDubbingPreview(entry.task)"
                  >
                    <Play :size="13" aria-hidden="true" />{{ tr('预览') }}
                  </AppButton>
                  <AppButton
                    v-if="entry.task.result_subtitle_url"
                    variant="ghost"
                    size="sm"
                    icon-only
                    :loading="downloadingDubbingKeys.has(`${entry.task.id}:subtitle`)"
                    :aria-label="tr('下载译文字幕 (.srt)')"
                    :title="tr('下载译文字幕 (.srt)')"
                    @click="downloadDubbing(entry.task, 'subtitle')"
                  >
                    <FileText :size="14" aria-hidden="true" />
                  </AppButton>
                  <AppButton
                    v-if="entry.task.result_video_url"
                    variant="ghost"
                    size="sm"
                    icon-only
                    :loading="downloadingDubbingKeys.has(`${entry.task.id}:video`)"
                    :aria-label="tr('下载')"
                    :title="tr('下载')"
                    @click="downloadDubbing(entry.task, 'video')"
                  >
                    <Download :size="14" aria-hidden="true" />
                  </AppButton>
                  <AppButton
                    v-if="editable"
                    variant="ghost"
                    size="sm"
                    icon-only
                    class="row-delete-btn"
                    :disabled="isDubbingTaskActive(entry.task) || deletingDubbingIds.has(entry.task.id)"
                    :loading="deletingDubbingIds.has(entry.task.id)"
                    :aria-label="tr('删除译制记录')"
                    :title="tr('删除译制记录')"
                    @click="deleteDubbing(entry.task)"
                  >
                    <Trash2 :size="14" aria-hidden="true" />
                  </AppButton>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <!-- Lightweight Inline Preview Modal for Erasure Video in Table Mode -->
    <Teleport to="body">
      <div
        v-if="previewTask"
        class="table-erasure-modal"
        role="dialog"
        aria-modal="true"
        :aria-label="previewTask.source_filename"
        @click.self="previewTask = null"
      >
        <div class="table-erasure-modal__card">
          <header class="table-erasure-modal__head">
            <div class="table-erasure-modal__title">
              <AppBadge size="sm" tone="accent">{{ erasureKindLabel(previewTask.kind) }}</AppBadge>
              <strong>{{ previewTask.source_filename }}</strong>
            </div>
            <div class="table-erasure-modal__head-right">
              <div v-if="previewTask.result_url" class="table-erasure-modal__switch">
                <button type="button" :class="{ 'is-active': previewMode === 'result' }" @click="previewMode = 'result'">{{ tr('成片') }}</button>
                <button type="button" :class="{ 'is-active': previewMode === 'source' }" @click="previewMode = 'source'">{{ tr('原片') }}</button>
              </div>
              <button type="button" class="table-erasure-modal__close" :aria-label="tr('关闭')" @click="previewTask = null">
                <X :size="16" />
              </button>
            </div>
          </header>
          <div class="table-erasure-modal__stage">
            <video
              controls
              autoplay
              preload="metadata"
              :poster="mediaUrl((previewMode === 'source' ? previewTask.source_poster_url : previewTask.poster_url) || previewTask.poster_thumbnail_url || '') || undefined"
              :src="mediaUrl(previewMode === 'source' || !previewTask.result_url ? previewTask.source_url : previewTask.result_url)"
            />
          </div>
        </div>
      </div>
      <div
        v-if="previewDubbingTask"
        class="table-erasure-modal"
        role="dialog"
        aria-modal="true"
        :aria-label="dubbingDisplayTitle(previewDubbingTask)"
        @click.self="previewDubbingTask = null"
      >
        <div class="table-erasure-modal__card">
          <header class="table-erasure-modal__head">
            <div class="table-erasure-modal__title">
              <AppBadge size="sm" tone="accent">{{ previewDubbingTask.target_language_label }}</AppBadge>
              <strong>{{ dubbingDisplayTitle(previewDubbingTask) }}</strong>
            </div>
            <div class="table-erasure-modal__head-right">
              <div v-if="previewDubbingTask.result_video_url" class="table-erasure-modal__switch">
                <button type="button" :class="{ 'is-active': previewMode === 'result' }" @click="previewMode = 'result'">{{ tr('译制后') }}</button>
                <button type="button" :class="{ 'is-active': previewMode === 'source' }" @click="previewMode = 'source'">{{ tr('原片') }}</button>
              </div>
              <button type="button" class="table-erasure-modal__close" :aria-label="tr('关闭')" @click="previewDubbingTask = null">
                <X :size="16" />
              </button>
            </div>
          </header>
          <div class="table-erasure-modal__stage">
            <video
              controls
              autoplay
              preload="metadata"
              :poster="mediaUrl(previewDubbingTask.poster_url || previewDubbingTask.poster_thumbnail_url || '') || undefined"
              :src="mediaUrl(previewMode === 'source' || !previewDubbingTask.result_video_url ? previewDubbingTask.source_url : previewDubbingTask.result_video_url)"
            />
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.projects-table-shell {
  border: 1px solid var(--app-border);
  border-radius: 16px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  overflow: hidden;
}

.projects-table-scroll {
  overflow-x: auto;
}

.projects-table {
  width: 100%;
  min-width: 720px;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12.5px;
}

.projects-table th {
  height: 40px;
  padding: 0 11px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 640;
  text-align: left;
  white-space: nowrap;
}

.projects-table th.col-cost {
  text-align: right;
}

.projects-table th.col-actions {
  position: sticky;
  right: 0;
  z-index: 2;
  text-align: right;
  background: var(--app-surface-muted);
  box-shadow: -1px 0 0 var(--app-border);
}

.th-sort-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0;
  border: 0;
  color: inherit;
  background: transparent;
  font: inherit;
  cursor: pointer;
  transition: color 140ms ease;
}

.th-sort-btn.is-right {
  margin-left: auto;
}

.th-sort-btn:hover {
  color: var(--app-accent);
}

.projects-table td {
  padding: 10px 11px;
  border-bottom: 1px solid var(--app-border);
  vertical-align: middle;
  background: var(--app-surface);
  transition: background-color 140ms ease;
}

.projects-table tbody tr:last-child td {
  border-bottom: 0;
}

.projects-table__row:hover td {
  background: var(--app-surface-hover);
}

.projects-table__row.is-deleting {
  opacity: 0.55;
  pointer-events: none;
}

.projects-table td.col-actions {
  position: sticky;
  right: 0;
  z-index: 1;
  text-align: right;
  background: var(--app-surface);
  box-shadow: -1px 0 0 var(--app-border);
}

.projects-table__row:hover td.col-actions {
  background: var(--app-surface-hover);
}

/* Work Cell */
.col-work {
  min-width: 210px;
  max-width: 310px;
}

.work-cell {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
  color: inherit;
  text-decoration: none;
}

.work-cell.is-clickable {
  cursor: pointer;
}

.work-cell__thumb {
  position: relative;
  display: grid;
  place-items: center;
  width: 64px;
  height: 38px;
  flex: 0 0 auto;
  overflow: hidden;
  border-radius: 8px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-muted);
}

.work-cell__thumb img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.work-cell__thumb.is-portrait img {
  width: auto;
  max-width: 100%;
  height: 100%;
  object-fit: contain;
  border-radius: 3px;
}

.work-cell__cover {
  width: 100% !important;
  height: 100% !important;
  border-radius: 0 !important;
}

.work-cell__thumb.is-portrait .work-cell__cover {
  width: 24px !important;
  height: 36px !important;
  border-radius: 4px !important;
}

.work-cell__thumb.is-portrait .work-cell__icon {
  width: 24px;
  height: 34px;
  border-radius: 5px;
  box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 24%, transparent);
}

.work-cell__icon {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.work-cell__icon.is-remake {
  color: var(--creation-warning);
  background: color-mix(in srgb, var(--creation-warning) 14%, var(--app-surface));
}

.work-cell__icon.is-clip {
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 14%, var(--app-surface));
}

.work-cell__icon.is-erasure {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.work-cell__copy {
  display: grid;
  gap: 2px;
  min-width: 0;
  flex: 1 1 auto;
}

.work-cell__title-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.work-cell__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 660;
  transition: color 140ms ease;
}

.work-cell:hover .work-cell__title {
  color: var(--app-accent);
}

.work-cell__tag {
  flex: 0 0 auto;
  max-width: 64px;
  padding: 1px 5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-radius: 4px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 10px;
  font-weight: 600;
}

.work-cell__sub-line {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.work-cell__sub {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text-muted);
  font-size: 11.5px;
}

/* Progress Cell */
.col-progress {
  min-width: 170px;
}

.progress-cell {
  display: grid;
  gap: 4px;
  max-width: 240px;
}

.progress-cell__head {
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.progress-cell__bar {
  display: block;
  width: 100%;
  height: 4px;
  overflow: hidden;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 9%, transparent);
}

.progress-cell__bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--app-accent);
}

.progress-cell__sub {
  color: var(--app-text-muted);
  font-size: 11px;
}

.progress-cell__sub.is-danger {
  color: var(--creation-danger);
}

/* Cost & Date */
.col-cost {
  text-align: right;
  white-space: nowrap;
}

.cost-cell {
  color: var(--app-accent);
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.cost-cell.is-pending {
  color: var(--app-text-muted);
  font-size: 12px;
  font-weight: 550;
}

.col-updated {
  white-space: nowrap;
}

.date-cell {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

/* Row Actions */
.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
}

.row-detail-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 7px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 12px;
  font-weight: 620;
  text-decoration: none;
  white-space: nowrap;
}
.row-detail-link:hover {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 42%, var(--app-border));
  background: var(--app-accent-soft);
}

.row-action-link {
  display: inline-flex;
  height: 28px;
  align-items: center;
  gap: 3px;
  padding: 0 9px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 620;
  text-decoration: none;
  white-space: nowrap;
  transition: background-color 140ms ease, color 140ms ease;
}

.row-action-link.is-primary {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.row-action-link.is-primary:hover {
  background: color-mix(in srgb, var(--app-accent) 22%, var(--app-surface));
}

.row-action-link.is-success {
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
}

.row-action-link.is-success:hover {
  background: color-mix(in srgb, var(--creation-success) 20%, var(--app-surface));
}

.row-delete-btn:hover:not(:disabled) {
  color: var(--creation-danger) !important;
}

/* Inline Erasure Modal */
.table-erasure-modal {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(10 12 20 / 56%);
  backdrop-filter: blur(4px);
}

.table-erasure-modal__card {
  width: min(760px, 100%);
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  background: var(--app-surface);
  box-shadow: var(--app-shadow);
}

.table-erasure-modal__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--app-border);
}

.table-erasure-modal__title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.table-erasure-modal__title strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14px;
}

.table-erasure-modal__head-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.table-erasure-modal__switch {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
}

.table-erasure-modal__switch button {
  border: 0;
  padding: 3px 10px;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.table-erasure-modal__switch button.is-active {
  color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
}

.table-erasure-modal__close {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
}

.table-erasure-modal__close:hover {
  background: var(--app-surface-hover);
  color: var(--app-text);
}

.table-erasure-modal__stage {
  padding: 14px;
  background: var(--app-canvas);
}

.table-erasure-modal__stage video {
  display: block;
  width: 100%;
  max-height: 68vh;
  border-radius: 10px;
  background: #0f1320;
}
</style>
