<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Film, RefreshCcw } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppEmptyState from '@/components/AppEmptyState.vue'
import ErasureTaskCard from './ErasureTaskCard.vue'
import { tr } from '@/i18n'
import type { ErasureKind, ErasureTaskItem } from '@/types'
import { TaskStatusEnum } from '@/types'

const props = withDefaults(defineProps<{
  tasks: ErasureTaskItem[]
  loading?: boolean
  error?: string
  kindFilter?: 'all' | ErasureKind
  stateFilter?: 'all' | 'active' | 'completed' | 'failed'
  search?: string
  editable?: boolean
}>(), {
  loading: false,
  error: '',
  kindFilter: 'all',
  stateFilter: 'all',
  search: '',
  editable: true,
})

const emit = defineEmits<{
  update: [tasks: ErasureTaskItem[]]
  retry: []
}>()

function isActiveStatus(status: number): boolean {
  return status === TaskStatusEnum.PENDING || status === TaskStatusEnum.PROCESSING || status === TaskStatusEnum.QUEUED
}

const filtered = computed(() => {
  const keyword = props.search.trim().toLocaleLowerCase()
  return props.tasks.filter(item => {
    if (props.kindFilter !== 'all' && item.kind !== props.kindFilter) return false
    if (props.stateFilter === 'active' && !isActiveStatus(item.status)) return false
    if (props.stateFilter === 'completed' && item.status !== TaskStatusEnum.COMPLETED) return false
    if (props.stateFilter === 'failed' && item.status !== TaskStatusEnum.FAILED) return false
    if (keyword && !item.source_filename.toLocaleLowerCase().includes(keyword)) return false
    return true
  })
})

function handleRemoved(taskId: string) {
  emit('update', props.tasks.filter(item => item.id !== taskId))
}
</script>

<template>
  <section class="erasure-library" :aria-label="tr('视频编辑')">
    <div v-if="loading && !tasks.length" class="erasure-library__state" role="status">
      <RefreshCcw class="spin" :size="18" />
      <span>{{ tr('正在加载处理记录…') }}</span>
    </div>

    <AppEmptyState
      v-else-if="error"
      role="alert"
      tone="danger"
      :title="tr('处理记录加载失败')"
      :description="error"
    >
      <template #actions>
        <AppButton variant="secondary" size="sm" @click="$emit('retry')">{{ tr('重新加载') }}</AppButton>
      </template>
    </AppEmptyState>

    <AppEmptyState
      v-else-if="!filtered.length"
      :icon="Film"
      :title="tr('暂无视频编辑记录')"
      :description="tr('上传视频或选择已制作剧集后，去水印、去字幕、视频画质增强与音频增强的进度和版本都会汇总在这里。')"
    >
      <template #actions>
        <div class="erasure-library__empty-links">
          <RouterLink :to="{ path: '/create/video-edit', query: { kind: 'remove_watermark' } }">{{ tr('去去除水印') }}<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
          <RouterLink :to="{ path: '/create/video-edit', query: { kind: 'remove_subtitles' } }">{{ tr('去去除字幕') }}<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
          <RouterLink :to="{ path: '/create/video-edit', query: { kind: 'enhance_video' } }">{{ tr('去视频增强') }}<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
          <RouterLink :to="{ path: '/create/video-edit', query: { kind: 'enhance_audio' } }">{{ tr('去音频增强') }}<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
        </div>
      </template>
    </AppEmptyState>

    <div v-else class="erasure-library__grid">
      <ErasureTaskCard
        v-for="task in filtered"
        :key="task.id"
        :task="task"
        :editable="editable"
        @removed="handleRemoved"
      />
    </div>
  </section>
</template>

<style scoped>
.erasure-library { display: grid; gap: 16px; }
.erasure-library__state, .erasure-library__empty { display: grid; min-height: 220px; place-items: center; align-content: center; gap: 10px; border: 1px solid var(--app-border); border-radius: 16px; background: var(--app-surface); color: var(--app-text-secondary); text-align: center; padding: 24px; }
.erasure-library__state.is-error { color: var(--app-danger); }
.erasure-library__empty-icon { display: grid; width: 56px; height: 56px; place-items: center; border-radius: 16px; background: var(--app-surface-muted); color: var(--app-text-secondary); }
.erasure-library__empty h3 { margin: 0; color: var(--app-text); font-size: 16px; font-weight: 600; }
.erasure-library__empty p { margin: 0; font-size: 12px; max-width: 460px; line-height: 1.6; }
.erasure-library__empty-links { display: flex; gap: 16px; margin-top: 4px; }
.erasure-library__empty-links a { display: inline-flex; align-items: center; gap: 5px; color: var(--app-accent); font-size: 13px; font-weight: 600; }
.erasure-library__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; align-items: stretch; }
.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@container projects (min-width: 1380px) { .erasure-library__grid { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
@container projects (min-width: 1800px) { .erasure-library__grid { grid-template-columns: repeat(5, minmax(0, 1fr)); } }
@container projects (max-width: 880px) { .erasure-library__grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@container projects (max-width: 560px) { .erasure-library__grid { grid-template-columns: minmax(0, 1fr); } }
</style>
