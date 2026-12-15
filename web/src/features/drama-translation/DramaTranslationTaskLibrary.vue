<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Languages, RefreshCcw } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppEmptyState from '@/components/AppEmptyState.vue'
import DramaTranslationTaskCard from './DramaTranslationTaskCard.vue'
import { isDubbingTaskActive } from '@/features/projects/projectDisplay'
import { tr } from '@/i18n'
import type { DubbingTaskItem } from '@/types'
import { TaskStatusEnum } from '@/types'

const props = withDefaults(defineProps<{
  tasks: DubbingTaskItem[]
  loading?: boolean
  error?: string
  langFilter?: string
  stateFilter?: 'all' | 'active' | 'completed' | 'failed'
  search?: string
  editable?: boolean
}>(), {
  loading: false,
  error: '',
  langFilter: 'all',
  stateFilter: 'all',
  search: '',
  editable: true,
})

const emit = defineEmits<{
  update: [tasks: DubbingTaskItem[]]
  retry: []
}>()

const filtered = computed(() => {
  const keyword = props.search.trim().toLocaleLowerCase()
  return props.tasks.filter(item => {
    if (props.langFilter !== 'all' && item.target_language !== props.langFilter) return false
    if (props.stateFilter === 'active' && !isDubbingTaskActive(item)) return false
    if (props.stateFilter === 'completed' && item.status !== TaskStatusEnum.COMPLETED) return false
    if (props.stateFilter === 'failed' && item.status !== TaskStatusEnum.FAILED && item.status !== TaskStatusEnum.CANCELLED) return false
    if (keyword) {
      const hay = `${item.source_filename} ${item.novel_name || ''} ${item.episode_title || ''} ${item.target_language_label}`.toLocaleLowerCase()
      if (!hay.includes(keyword)) return false
    }
    return true
  })
})

function handleRemoved(taskId: string) {
  emit('update', props.tasks.filter(item => item.id !== taskId))
}
</script>

<template>
  <section class="dubbing-library" :aria-label="tr('短剧出海译制记录')">
    <div v-if="loading && !tasks.length" class="dubbing-library__state" role="status">
      <RefreshCcw class="spin" :size="18" />
      <span>{{ tr('正在加载短剧出海译制记录…') }}</span>
    </div>

    <AppEmptyState
      v-else-if="error"
      role="alert"
      tone="danger"
      :title="tr('译制记录加载失败')"
      :description="error"
    >
      <template #actions>
        <AppButton variant="secondary" size="sm" @click="emit('retry')">{{ tr('重新加载') }}</AppButton>
      </template>
    </AppEmptyState>

    <AppEmptyState
      v-else-if="!filtered.length"
      :icon="Languages"
      :title="tr('暂无短剧出海译制记录')"
      :description="tr('上传单集或多集短剧视频，或勾选已有项目的剧集并选择目标出海语种，所有译制进度、成片、音轨与双语字幕都会汇总在这里。')"
    >
      <template #actions>
        <div class="dubbing-library__empty-links">
          <RouterLink to="/create/drama-translation">{{ tr('前往短剧出海') }}<ArrowRight :size="14" aria-hidden="true" /></RouterLink>
        </div>
      </template>
    </AppEmptyState>

    <div v-else class="dubbing-library__grid">
      <DramaTranslationTaskCard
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
.dubbing-library { display: grid; gap: 16px; }
.dubbing-library__state { display: grid; min-height: 220px; place-items: center; align-content: center; gap: 10px; border: 1px solid var(--app-border); border-radius: 16px; background: var(--app-surface); color: var(--app-text-secondary); text-align: center; padding: 24px; }
.dubbing-library__empty-links { display: flex; gap: 16px; margin-top: 4px; }
.dubbing-library__empty-links a { display: inline-flex; align-items: center; gap: 5px; color: var(--app-accent); font-size: 13px; font-weight: 600; }
.dubbing-library__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; align-items: stretch; }
.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@container projects (min-width: 1380px) { .dubbing-library__grid { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
@container projects (min-width: 1800px) { .dubbing-library__grid { grid-template-columns: repeat(5, minmax(0, 1fr)); } }
@container projects (max-width: 880px) { .dubbing-library__grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@container projects (max-width: 560px) { .dubbing-library__grid { grid-template-columns: minmax(0, 1fr); } }
</style>
