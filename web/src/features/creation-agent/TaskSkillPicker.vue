<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { Download } from 'lucide-vue-next'
import SkillEditorDialog from './SkillEditorDialog.vue'
import GithubSkillImportDialog from './GithubSkillImportDialog.vue'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { skillsApi, type CreativeSkill, type TextTask } from './skillsApi'

const props = defineProps<{ task: TextTask; modelValue?: number; disabled?: boolean; capsule?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: number]; 'editing-change': [value: boolean] }>()
const id = useId()
const skills = ref<CreativeSkill[]>([])
const loading = ref(true)
const saving = ref(false)
const error = ref('')
const status = ref('')
const defaultId = ref(0)
const editor = ref(false)
const copyEditor = ref(false)
const githubModal = ref(false)
const selected = computed(() => skills.value.find(skill => skill.id === props.modelValue))
const title = computed(() => tr(props.capsule
  ? {
      story: '默认故事技能',
      screenplay: '默认剧本技能',
      assets: '默认资产技能',
      storyboard: '默认分镜技能',
      image: '默认图像技能',
      video: '默认视频技能',
    }[props.task]
  : {
      story: '故事分析技能',
      screenplay: '剧本改编技能',
      assets: '资产提取技能',
      storyboard: '分镜生成技能',
      image: '图像生成技能',
      video: '视频生成技能',
    }[props.task]))
const capsuleSavedHint = computed(() => tr({
  storyboard: '已设为默认，分镜页生成也将使用该技能',
  screenplay: '已设为默认，剧本页生成也将使用该技能',
  assets: '已设为默认，资产页提取也将使用该技能',
  story: '已设为默认，故事分析也将使用该技能',
  image: '已设为默认，图像生成与改图也将使用该技能',
  video: '已设为默认，视频生成与提示词优化也将使用该技能',
}[props.task]))
let statusTimer: ReturnType<typeof setTimeout> | undefined
const builtinCount = computed(() => skills.value.filter(skill => skill.builtin).length)
const options = computed(() => loading.value
  ? [{ value: '', label: tr('正在读取技能…') }]
  : skills.value.filter(skill => skill.is_active).map(skill => ({
    value: String(skill.id),
    label: `${skill.builtin ? (builtinCount.value > 1 ? tr(skill.name) : tr('内置技能')) : skill.name}${skill.id === defaultId.value ? ` · ${tr('默认')}` : ''}`,
  })))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const { data } = await skillsApi.list(props.task)
    skills.value = data.items
    defaultId.value = data.default_skill_id
    if (props.modelValue === undefined) emit('update:modelValue', data.default_skill_id)
  } catch (caught) { error.value = (caught as Error).message }
  finally { loading.value = false }
}
onMounted(load)
watch(() => props.task, () => {
  status.value = ''
  clearTimeout(statusTimer)
  void load()
})
onBeforeUnmount(() => {
  clearTimeout(statusTimer)
  emit('editing-change', false)
})

async function onSelect(rawValue: string) {
  const nextId = Number(rawValue)
  const previousDefault = defaultId.value
  emit('update:modelValue', nextId)
  if (props.capsule && nextId !== previousDefault && !saving.value) {
    saving.value = true
    error.value = ''
    status.value = ''
    clearTimeout(statusTimer)
    try {
      await skillsApi.setDefault(props.task, nextId)
      defaultId.value = nextId
      const hint = capsuleSavedHint.value
      status.value = hint
      notice.success(hint)
      statusTimer = setTimeout(() => { status.value = '' }, 3500)
    } catch (caught) {
      emit('update:modelValue', previousDefault)
      error.value = (caught as Error).message || tr('切换默认技能失败')
    } finally {
      saving.value = false
    }
  }
}

function edit(copy = false) {
  copyEditor.value = copy
  editor.value = true
  error.value = ''
  status.value = ''
  emit('editing-change', true)
}
function finishClose() {
  editor.value = false
  emit('editing-change', false)
}
function saved(data: CreativeSkill) {
  skills.value = [...skills.value.filter(skill => skill.id !== data.id), data]
  emit('update:modelValue', data.id)
  status.value = tr('技能已保存，下一次生成时生效')
}

function onGithubImported(payload: { skill: CreativeSkill; task: TextTask; setAsDefault: boolean }) {
  githubModal.value = false
  if (payload.task === props.task) {
    skills.value = [...skills.value.filter(skill => skill.id !== payload.skill.id), payload.skill]
    if (payload.setAsDefault) defaultId.value = payload.skill.id
    emit('update:modelValue', payload.skill.id)
  }
  const hint = tr('已从 GitHub 安装技能：{p0}', { p0: payload.skill.name })
  status.value = hint
  notice.success(hint)
}

async function setDefault() {
  if (!selected.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    await skillsApi.setDefault(props.task, selected.value.id)
    defaultId.value = selected.value.id
    status.value = tr('已设为我的默认技能')
  } catch (caught) { error.value = (caught as Error).message }
  finally { saving.value = false }
}
</script>

<template>
  <div class="task-skill-picker" :class="{ 'is-capsule': capsule, 'is-busy': loading || saving, 'is-disabled': disabled, 'is-error': Boolean(error && !editor) }">
    <div class="skill-controls">
      <span :id="`${id}-label`" class="skill-label">{{ title }}</span>
      <span v-if="capsule" class="capsule-divider" aria-hidden="true" />
      <AppSelect :model-value="modelValue === undefined ? '' : String(modelValue)" :options="options" :ariaLabel="title" density="compact" :variant="capsule ? 'ghost' : 'default'"
        :disabled="disabled || loading || saving || !!editor || !skills.length"
        @update:model-value="onSelect($event)" />
      <template v-if="!capsule">
        <AppButton type="button" variant="ghost" size="sm" aria-haspopup="dialog"
          :aria-describedby="`${id}-label`"
          :disabled="disabled || loading || saving || !selected" @click="edit()">
          {{ selected?.builtin ? tr('复制并编辑') : tr('编辑技能') }}
        </AppButton>
        <AppButton v-if="selected && !selected.builtin" type="button" variant="ghost" size="sm" aria-haspopup="dialog"
          :disabled="disabled || saving" @click="edit(true)">{{ tr('另存为新技能') }}</AppButton>
        <AppButton type="button" variant="ghost" size="sm" aria-haspopup="dialog"
          :disabled="disabled || loading || saving" @click="githubModal = true">
          <Download :size="13" aria-hidden="true" />
          {{ tr('GitHub 导入') }}
        </AppButton>
        <AppButton v-if="selected && selected.id !== defaultId" type="button" variant="ghost" size="sm"
          :disabled="disabled || saving || !!editor" @click="setDefault">{{ tr('设为默认') }}</AppButton>
      </template>
    </div>
    <SkillEditorDialog v-if="editor && !capsule" :task="task" :source="selected" :copy="copyEditor" :disabled="disabled" @close="finishClose" @saved="saved" />
    <GithubSkillImportDialog v-if="githubModal" :task="task" :default-set-as-default="true" @close="githubModal = false" @imported="onGithubImported" />
    <p v-if="error && !editor" class="skill-error" role="alert"><span>{{ error }}</span> <AppButton type="button" variant="ghost" size="xs" :disabled="loading" @click="load">{{ tr('重试') }}</AppButton></p>
    <p v-if="status" class="skill-status" role="status">{{ status }}</p>
  </div>
</template>

<style scoped>
.task-skill-picker { box-sizing: border-box; min-width: 0; width: 100%; color: var(--app-text); }
.skill-controls { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; }
.skill-label { font-size: 11px; color: var(--app-text-secondary); white-space: nowrap; }
.skill-controls > .app-select { min-inline-size: 0; max-inline-size: min(22rem, 100%); }
.task-skill-picker.is-capsule .skill-controls { flex-wrap: nowrap; gap: 4px; min-height: 26px; padding: 1px 4px 1px 10px; border-radius: 999px; background: color-mix(in srgb, var(--app-accent-soft) 36%, var(--app-surface-muted)); border: 1px solid color-mix(in srgb, var(--app-accent) 18%, var(--app-border)); width: fit-content; max-width: 100%; transition: border-color .15s ease, background-color .15s ease, opacity .15s ease; }
.task-skill-picker.is-capsule .skill-label { font-size: 11px; font-weight: 520; color: var(--app-text-muted); }
.capsule-divider { width: 1px; height: 11px; flex: none; background: color-mix(in srgb, var(--app-border-strong) 75%, transparent); margin-inline: 2px 0; }
.task-skill-picker.is-capsule:not(.is-disabled):not(.is-busy) .skill-controls:hover { border-color: color-mix(in srgb, var(--app-accent) 36%, var(--app-border-strong)); background: color-mix(in srgb, var(--app-accent-soft) 52%, var(--app-surface-hover)); }
.task-skill-picker.is-capsule .skill-controls:focus-within { border-color: var(--app-accent); }
.task-skill-picker.is-capsule.is-error .skill-controls { border-color: color-mix(in srgb, var(--creation-danger, #b33645) 55%, var(--app-border)); }
.task-skill-picker.is-capsule.is-disabled .skill-controls { opacity: .72; }
.task-skill-picker.is-capsule .skill-controls > .app-select { max-inline-size: 13.5rem; }
.capsule-github-btn { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; padding: 0; border: 0; border-radius: 999px; color: var(--app-text-muted); background: transparent; cursor: pointer; transition: color .15s ease, background-color .15s ease; }
.capsule-github-btn:hover:not(:disabled) { color: var(--app-accent); background: var(--app-accent-soft); }
.capsule-github-btn:disabled { opacity: .5; cursor: not-allowed; }
.task-skill-picker.is-capsule .skill-error { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin: 4px 2px 0; font-size: 11px; line-height: 1.4; }
.task-skill-picker.is-capsule .skill-status { margin: 3px 2px 0; font-size: 11px; line-height: 1.4; color: var(--app-accent); }
.skill-error { color: var(--creation-danger, #b33645); }
@media (pointer: coarse) { .task-skill-picker:not(.is-capsule) .skill-controls :deep(button) { min-height: 48px; font-size: 1rem; } }
</style>
