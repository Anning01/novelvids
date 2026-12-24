<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, ref } from 'vue'
import { CornerUpLeft, LocateFixed } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AgentDisclosure from './AgentDisclosure.vue'
import type { AgentChange, AgentChangeItem } from './types'

const props = defineProps<{ change: AgentChange; canUndo: boolean }>()
const emit = defineEmits<{ undo: [id: number]; locate: [target: AgentChangeItem] }>()
const expanded = ref(false)
const operations = { get create() { return tr('已新增') }, get update() { return tr('已修改') }, get delete() { return tr('已移除') } }
const summary = computed(() => props.change.reverted_at ? tr('已撤销') : [...new Set(props.change.changes.map(item => item.operation ? operations[item.operation] : tr('已保存')))].join('、'))
const removed = (target: AgentChangeItem) => props.change.reverted_at ? target.operation === 'create' : target.operation === 'delete'
const labels: Record<string, string> = { get canonical_name() { return tr('名称') }, get name() { return tr('名称') }, get aliases() { return tr('别名') }, get description() { return tr('描述') },
  get content() { return tr('剧本正文') }, get screenplay() { return tr('导演剧本') }, get story_outline() { return tr('故事大纲') }, get project_setting() { return tr('项目设定') }, get audiovisual_guidance() { return tr('视听约定') },
  get aspect_ratio() { return tr('画面比例') }, get resolution() { return tr('分辨率') }, get style_key() { return tr('视觉风格') }, get custom_style_prompt() { return tr('视觉风格') }, get shot_duration_max() { return tr('单分镜最长时长') }, get storyboard_enabled() { return tr('故事版') },
  get base_traits() { return tr('图片提示词') }, prompt: '分镜提示词', get duration() { return tr('时长') }, get source_chapters() { return tr('适用章节') }, get chapter_numbers() { return tr('适用章节') },
  get is_global() { return tr('全书共用') }, get asset_ids() { return tr('出镜设定') }, get variant_bindings() { return tr('形态绑定') } }
function text(value: Record<string, unknown>) {
  return Object.entries(value).filter(([key]) => key in labels).map(([key, content]) => {
    const displayed = key === 'asset_ids' && Array.isArray(content) ? tr('{p0} 个设定', { p0: content.length })
      : key === 'variant_bindings' && content && typeof content === 'object' ? tr('{p0} 个指定形态', { p0: Object.keys(content).length })
        : typeof content === 'boolean' ? content ? tr('是') : tr('否') : Array.isArray(content) ? content.join('、') : String(content ?? tr('空'))
    return `${labels[key]}：${displayed}`
  }).join('\n\n')
}
function changedFields(target: AgentChangeItem): string[] {
  const keys = new Set([...Object.keys(target.before || {}), ...Object.keys(target.after || {})])
  return [...keys].filter(key => key in labels).map(key => labels[key]!)
}
</script>

<template>
  <section class="prompt-change-card" :aria-label="tr('修改记录 {p0}', { p0: props.change.id })">
    <AgentDisclosure v-model:open="expanded" :title="tr('{p0} · {p1} 项操作', { p0: summary, p1: change.changes.length })" :summary="tr('查看差异')">
      <template #actions><AppButton v-if="!change.reverted_at && canUndo" size="xs" icon-only :aria-label="tr('撤销这次修改')" :title="tr('撤销这次修改')" @click="emit('undo', change.id)"><CornerUpLeft :size="13" /></AppButton></template>
    <div class="prompt-change-card__details">
      <div v-for="(target, index) in change.changes" :key="`${target.kind}-${target.target_id}-${index}`" class="prompt-change-card__item">
        <div class="prompt-change-card__item-header">
          <strong v-if="removed(target)">{{ target.target_label || tr('已移除对象') }}</strong>
          <AppButton v-else size="xs" @click="emit('locate', target)"><LocateFixed :size="13" />{{ target.target_label || (target.kind === 'scene' ? tr('查看分镜') : target.kind === 'chapter' ? tr('查看本集剧本') : target.kind === 'project' ? tr('查看项目设定') : tr('查看图片设定')) }}</AppButton>
          <div v-if="changedFields(target).length" class="prompt-change-card__badges">
            <span v-for="badge in changedFields(target)" :key="badge" class="field-chip">{{ badge }}</span>
          </div>
        </div>
        <template v-if="target.operation !== 'create'"><label class="diff-label is-before">{{ target.operation === 'delete' ? tr('移除前的内容') : tr('修改前') }}</label><pre class="diff-pre is-before">{{ text(target.before) || tr('空内容') }}</pre></template>
        <template v-if="target.operation !== 'delete'"><label class="diff-label is-after">{{ target.operation === 'create' ? tr('新增内容') : tr('修改后') }}</label><pre class="diff-pre is-after">{{ text(target.after) }}</pre></template>
        <p v-if="target.recovery?.order_before">{{ tr('已同步调整本章分镜顺序。') }}</p>
        <p v-if="target.operation === 'delete' && !change.reverted_at">{{ tr('原有媒体保留，可撤销恢复。') }}</p>
      </div>
    </div>
    </AgentDisclosure>
  </section>
</template>

<style scoped>
.prompt-change-card {
  margin-top: 6px;
  padding: 2px 9px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
  font-size: 12px;
  transition: border-color 150ms ease;
}
.prompt-change-card:hover {
  border-color: var(--app-border-strong);
}
.prompt-change-card__details {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 4px 0 6px;
}
.prompt-change-card__item + .prompt-change-card__item {
  padding-top: 10px;
  border-top: 1px dashed var(--app-border);
}
.prompt-change-card__item-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}
.prompt-change-card__badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.field-chip {
  padding: 1px 6px;
  border-radius: 999px;
  border: 1px solid var(--app-border);
  color: var(--app-text-muted);
  background: var(--app-surface-muted);
  font-size: 10.5px;
}
.diff-label {
  display: block;
  margin: 8px 0 4px;
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 600;
}
.diff-pre {
  max-height: 240px;
  overflow: auto;
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--app-surface-muted);
  border-left: 3px solid var(--app-border-strong);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font: inherit;
  line-height: 1.6;
}
.diff-pre.is-before {
  background: color-mix(in srgb, #ef4444 6%, var(--app-surface-muted));
  border-left-color: color-mix(in srgb, #ef4444 55%, var(--app-border));
}
.diff-pre.is-after {
  background: color-mix(in srgb, #22c55e 7%, var(--app-surface-muted));
  border-left-color: color-mix(in srgb, #22c55e 60%, var(--app-border));
}
</style>
