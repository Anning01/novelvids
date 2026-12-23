<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { Download, Link2, Sparkles, X } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { tr } from '@/i18n'
import { skillsApi, type CreativeSkill, type TextTask } from './skillsApi'

const props = withDefaults(defineProps<{
  task: TextTask
  defaultSetAsDefault?: boolean
}>(), {
  defaultSetAsDefault: true,
})

const emit = defineEmits<{
  close: []
  imported: [payload: { skill: CreativeSkill; task: TextTask; setAsDefault: boolean }]
}>()

const id = useId()
const dialog = ref<HTMLDialogElement>()
const selectedTask = ref<TextTask>(props.task)
const repoUrl = ref('')
const setAsDefault = ref(props.defaultSetAsDefault ?? true)
const submitting = ref(false)
const error = ref('')

const taskOptions = computed(() => [
  { value: 'story', label: tr('故事分析') },
  { value: 'screenplay', label: tr('剧本改编') },
  { value: 'assets', label: tr('资产提取') },
  { value: 'storyboard', label: tr('分镜生成') },
  { value: 'image', label: tr('图像生成') },
  { value: 'video', label: tr('视频生成') },
])

onMounted(async () => {
  await nextTick()
  if (typeof dialog.value?.showModal === 'function') {
    dialog.value.showModal()
  } else if (dialog.value) {
    dialog.value.setAttribute('open', '')
  }
})

onBeforeUnmount(() => {
  if (dialog.value?.open && typeof dialog.value.close === 'function') {
    dialog.value.close()
  }
})

function requestClose(event?: Event) {
  if (submitting.value) {
    event?.preventDefault()
    return
  }
  emit('close')
}

async function submit() {
  const trimmed = repoUrl.value.trim()
  if (!trimmed || submitting.value) {
    if (!trimmed) error.value = tr('请输入 GitHub 仓库或 Skill 子目录链接')
    return
  }
  submitting.value = true
  error.value = ''
  try {
    const { data } = await skillsApi.importGithub({
      task: selectedTask.value,
      url: trimmed,
      save: true,
      set_as_default: setAsDefault.value,
    })
    emit('imported', {
      skill: data,
      task: selectedTask.value,
      setAsDefault: Boolean(data.set_as_default ?? setAsDefault.value),
    })
  } catch (caught) {
    error.value = (caught as Error).message || tr('从 GitHub 下载失败，请检查链接后重试')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <dialog
      ref="dialog"
      class="github-skill-dialog"
      :aria-labelledby="`${id}-title`"
      @cancel="requestClose"
      @close="emit('close')"
    >
      <form class="github-skill-form" @submit.prevent="submit">
        <header class="dialog-header">
          <div class="dialog-title-wrap">
            <span class="dialog-icon" aria-hidden="true">
              <Sparkles :size="16" />
            </span>
            <div>
              <h2 :id="`${id}-title`">{{ tr('从 GitHub 下载安装 Skill') }}</h2>
              <p>{{ tr('粘贴公开 GitHub 仓库或子目录链接，自动解析 SKILL.md 与参考文件并挂载到对应步骤。') }}</p>
            </div>
          </div>
          <AppButton
            type="button"
            variant="ghost"
            size="xs"
            icon-only
            :aria-label="tr('关闭')"
            :disabled="submitting"
            @click="requestClose"
          >
            <X :size="16" aria-hidden="true" />
          </AppButton>
        </header>

        <div class="dialog-body">
          <div class="field-group">
            <label :for="`${id}-url`">{{ tr('GitHub 链接') }}</label>
            <div class="url-input-wrap">
              <Link2 :size="14" class="url-icon" aria-hidden="true" />
              <input
                :id="`${id}-url`"
                v-model="repoUrl"
                name="github-skill-url"
                type="text"
                autofocus
                :disabled="submitting"
                :placeholder="tr('https://github.com/owner/repo 或 .../tree/main/skills/my-skill')"
              />
            </div>
            <span class="field-hint">
              {{ tr('支持完整仓库链接、monorepo 子目录链接（/tree/分支/目录）或直接指向 SKILL.md 的链接。') }}
            </span>
          </div>

          <div class="field-row">
            <div class="field-group">
              <span :id="`${id}-task-label`" class="field-label">{{ tr('挂载到创作步骤') }}</span>
              <AppSelect
                :model-value="selectedTask"
                :options="taskOptions"
                :ariaLabel="tr('挂载到创作步骤')"
                :disabled="submitting"
                @update:model-value="selectedTask = $event as TextTask"
              />
            </div>
          </div>

          <label class="default-check">
            <input
              v-model="setAsDefault"
              type="checkbox"
              name="set-as-default"
              :disabled="submitting"
            />
            <span>{{ tr('安装后立即设为该步骤默认生效 Skill（创作助手将自动加载）') }}</span>
          </label>

          <p v-if="error" class="dialog-error" role="alert">{{ error }}</p>
        </div>

        <footer class="dialog-footer">
          <AppButton
            type="button"
            variant="ghost"
            size="sm"
            :disabled="submitting"
            @click="requestClose"
          >
            {{ tr('取消') }}
          </AppButton>
          <AppButton
            type="submit"
            variant="primary"
            size="sm"
            :loading="submitting"
            :disabled="!repoUrl.trim()"
          >
            <Download :size="14" aria-hidden="true" />
            {{ tr('下载并安装') }}
          </AppButton>
        </footer>
      </form>
    </dialog>
  </Teleport>
</template>

<style scoped>
.github-skill-dialog {
  width: min(520px, calc(100vw - 28px));
  margin: auto;
  padding: 0;
  border: 1px solid var(--app-border-strong);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 24px 64px rgb(15 23 42 / 28%);
}

.github-skill-dialog::backdrop {
  background: rgb(15 23 42 / 46%);
  backdrop-filter: blur(3px);
}

.github-skill-form {
  display: flex;
  flex-direction: column;
}

.dialog-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px 14px;
  border-bottom: 1px solid var(--app-border);
}

.dialog-title-wrap {
  display: flex;
  align-items: flex-start;
  gap: 11px;
}

.dialog-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 10px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.dialog-title-wrap h2 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  line-height: 1.35;
}

.dialog-title-wrap p {
  margin: 3px 0 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.dialog-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px 20px;
}

.field-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-group label,
.field-label {
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 600;
}

.url-input-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.url-icon {
  position: absolute;
  left: 11px;
  color: var(--app-text-muted);
  pointer-events: none;
}

.url-input-wrap input {
  width: 100%;
  height: 38px;
  padding: 0 12px 0 32px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 13px;
  transition: border-color 150ms ease, background-color 150ms ease;
}

.url-input-wrap input:focus {
  outline: none;
  border-color: var(--app-accent);
  background: var(--app-surface);
}

.field-hint {
  color: var(--app-text-muted);
  font-size: 11.5px;
  line-height: 1.45;
}

.field-row {
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
}

.default-check {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 11px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-size: 12.5px;
  cursor: pointer;
}

.default-check input {
  accent-color: var(--app-accent);
}

.dialog-error {
  margin: 0;
  padding: 8px 11px;
  border: 1px solid color-mix(in srgb, #ef4444 30%, var(--app-border));
  border-radius: 9px;
  color: #dc2626;
  background: color-mix(in srgb, #ef4444 10%, var(--app-surface));
  font-size: 12px;
  line-height: 1.45;
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 20px 16px;
  border-top: 1px solid var(--app-border);
}
</style>
