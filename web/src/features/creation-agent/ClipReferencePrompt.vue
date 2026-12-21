<script setup lang="ts">
import { computed, ref } from 'vue'
import { tr } from '@/i18n'
import ReferenceMediaStrip, { type ReferenceMediaStripItem } from '@/components/ReferenceMediaStrip.vue'
import MaterialMentionInput from '@/features/workbench/components/MaterialMentionInput.vue'
import { clipReferenceMentions } from './clipReferences'
import type { VideoReferenceMedia } from '@/types'

const props = defineProps<{
  modelValue: string
  references: VideoReferenceMedia[]
  placeholder?: string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  remove: [index: number]
  submit: []
}>()

const editor = ref<InstanceType<typeof MaterialMentionInput> | null>(null)
const mentions = computed(() => clipReferenceMentions(props.references))
const stripItems = computed<ReferenceMediaStripItem[]>(() =>
  mentions.value.map(mention => ({
    key: mention.edgeKey,
    kind: mention.mediaKind === 'video' ? 'video' : mention.mediaKind === 'audio' ? 'audio' : 'image',
    label: mention.name,
    url: mention.previewUrl,
  })),
)

function shortcut(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.isComposing) {
    event.preventDefault()
    emit('submit')
  }
}

defineExpose({ focus: () => editor.value?.focus() })
</script>

<template>
  <div class="clip-reference-prompt" @keydown.capture="shortcut">
    <MaterialMentionInput
      ref="editor"
      :model-value="modelValue"
      :materials="mentions"
      :mentions="mentions"
      :label="tr('创作想法')"
      :placeholder="placeholder ?? tr('描述画面、动作与氛围，输入 @ 引用已上传的素材…')"
      :show-hint="false"
      :show-reference-counts="false"
      @update:model-value="emit('update:modelValue', $event)"
      @add="(_material, text) => emit('update:modelValue', text)"
    />
    <p v-if="modelValue.length > 4000" class="clip-prompt-error" role="alert">{{ tr('创作描述不能超过 4000 字，请缩短后再提交。') }}</p>
    <div class="prompt-tools">
      <slot name="inspirations" />
      <div class="prompt-references">
        <ReferenceMediaStrip
          variant="chip"
          interaction="insert"
          :items="stripItems"
          @select="index => editor?.insertMaterial(mentions[index]!)"
          @remove="index => emit('remove', index)"
        />
        <slot name="upload" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.clip-reference-prompt { min-width: 0; }
.prompt-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding-block: 4px;
}
.prompt-references {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex: 1 1 240px;
  min-inline-size: 0;
  gap: 4px;
}
.clip-reference-prompt :deep(.workbench-mention-editor),
.clip-reference-prompt :deep(.workbench-mention-editor.is-focused) { border: 0; box-shadow: none; background: transparent; }
.clip-reference-prompt :deep(.workbench-mention-editor__input) { min-height: 78px; max-height: 260px; padding: 12px 2px; border-radius: 0; color: var(--app-text); background: transparent; font-size: 14px; line-height: 1.8; }
.clip-reference-prompt :deep(.workbench-inline-mention) { border: 0; color: var(--app-accent); background: var(--app-accent-soft); }
.clip-reference-prompt :deep(.workbench-mention-menu) { z-index: 2000; width: min(340px, calc(100vw - 64px)); right: auto; left: 0; border: 0; color: var(--app-text); background: var(--app-surface); box-shadow: 0 12px 36px rgb(0 0 0 / 18%); }
.clip-reference-prompt :deep(.workbench-mention-menu__header),
.clip-reference-prompt :deep(.workbench-mention-menu__copy strong) { color: var(--app-text); }
.clip-reference-prompt :deep(.workbench-mention-menu__copy small),
.clip-reference-prompt :deep(.workbench-mention-menu > p) { color: var(--app-text-secondary); }
.clip-reference-prompt :deep(.workbench-mention-menu__options > button) { border: 0; color: var(--app-text); background: transparent; }
.clip-reference-prompt :deep(.workbench-mention-menu__options > button.is-active),
.clip-reference-prompt :deep(.workbench-mention-menu__options > button:hover) { background: var(--app-surface-hover); }
.clip-reference-prompt :deep(.workbench-mention-menu__options) { max-height: min(240px, 35vh); }
.clip-reference-prompt :deep(.workbench-mention-menu__header) { border: 0; }
.clip-reference-prompt :deep(.workbench-mention-editor__input:empty::before) { color: var(--app-text-muted); }
.clip-prompt-error { color: var(--creation-danger); font-size: 12px; }
@media (max-width: 600px) {
  .prompt-tools { margin-inline: 12px; }
  .clip-reference-prompt :deep(.workbench-mention-editor__input) { min-height: 90px; font-size: 13px; }
}
</style>
