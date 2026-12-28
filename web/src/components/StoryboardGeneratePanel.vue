<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertCircle, ArrowLeft, ChevronDown, Compass, Info, Layers, Sparkles, WandSparkles } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppSwitch from '@/components/AppSwitch.vue'
import ImageModelSelect from '@/components/ImageModelSelect.vue'
import SkillEditorDialog from '@/features/creation-agent/SkillEditorDialog.vue'
import { skillsApi, type CreativeSkill } from '@/features/creation-agent/skillsApi'
import { tr } from '@/i18n'
import { episodeDisplayLabel } from '@/shared/chapterTitle'
import { toGroupedSelectOption, type GroupedOptionMeta } from '@/shared/groupedModelOptions'
import type { Chapter, VideoGenerationModel } from '@/types'

export interface StoryboardGenerateConfirmPayload {
  skillId: number
  assistantModelConfigId: number
  videoModelConfigId?: number
  shotDurationMax: number
  autoOptimizeVideoPrompts: boolean
  generateBlockingMaps: boolean
  storyboardEnabled: boolean
  sheetModelConfigId?: number
  replaceExisting: boolean
}

const DURATION_PRESETS = [10, 15, 20, 30, 45] as const
const MAX_GLOBAL_DURATION = 45

const props = withDefaults(defineProps<{
  projectId: number
  chapter: Chapter | null
  videoModels: VideoGenerationModel[]
  initialSkillId?: number
  initialAssistantModelId?: string
  initialVideoModelId?: string
  initialShotDurationMax?: number
  initialAutoOptimize?: boolean
  initialBlockingMaps?: boolean
  initialStoryboardEnabled?: boolean
  initialSheetModelId?: string
  replaceExisting?: boolean
  existingSceneCount?: number
  errorMessage?: string
  submitting?: boolean
}>(), {
  initialSkillId: undefined,
  initialAssistantModelId: '',
  initialVideoModelId: '',
  initialShotDurationMax: 15,
  initialAutoOptimize: false,
  initialBlockingMaps: false,
  initialStoryboardEnabled: false,
  initialSheetModelId: '',
  replaceExisting: false,
  existingSceneCount: 0,
  errorMessage: '',
  submitting: false,
})

const emit = defineEmits<{
  cancel: []
  'inspect-chapter': []
  'return-script': []
  confirm: [payload: StoryboardGenerateConfirmPayload]
}>()

const skills = ref<CreativeSkill[]>([])
const defaultSkillId = ref(-1)
const selectedSkillId = ref<number>(-1)
const loadingSkills = ref(true)
const skillsError = ref('')
const skillMenuOpen = ref(false)
const skillPickerRoot = ref<HTMLElement | null>(null)
const skillEditorOpen = ref(false)
const skillEditorCopy = ref(false)

const assistantOptions = ref<GroupedOptionMeta[]>([])
const selectedAssistantId = ref('')
const loadingAssistantModels = ref(true)
const assistantError = ref('')

const selectedVideoId = ref('')
const autoOptimize = ref(false)
const shotDurationMax = ref(15)
const customDurationActive = ref(false)
const blockingMaps = ref(false)
const storyboardEnabled = ref(false)
const sheetModelId = ref('')

const preferenceKey = () => `novelvids:model:${props.projectId}:storyboard`

const activeSkills = computed(() => skills.value.filter(item => item.is_active))
const selectedSkill = computed(() =>
  activeSkills.value.find(item => item.id === selectedSkillId.value)
  || activeSkills.value[0]
  || null,
)

const videoModelOptions = computed(() => props.videoModels.map(item => toGroupedSelectOption(item)))
const selectedVideoModel = computed(() =>
  props.videoModels.find(item => String(item.config_id) === selectedVideoId.value) || null,
)
const matchedOptimizerSkill = computed(() => selectedVideoModel.value?.optimizer_skill || null)

const minDuration = computed(() => Math.max(1, selectedVideoModel.value?.capabilities.duration_min ?? 1))
const maxDuration = computed(() => Math.min(
  MAX_GLOBAL_DURATION,
  Math.max(minDuration.value, selectedVideoModel.value?.capabilities.duration_max ?? MAX_GLOBAL_DURATION),
))

const canSubmit = computed(() =>
  Boolean(props.chapter)
  && !props.submitting
  && Boolean(selectedAssistantId.value)
  && (!storyboardEnabled.value || Boolean(sheetModelId.value))
  && shotDurationMax.value >= minDuration.value
  && shotDurationMax.value <= maxDuration.value,
)

function versionBadgeText(skill: CreativeSkill): string {
  if (skill.version_label) return skill.version_label
  if (skill.builtin) return '1.0'
  return `v${skill.version || 1}`
}

function versionToneClass(skill: CreativeSkill): string {
  if (!skill.builtin) return 'is-custom'
  return versionBadgeText(skill) === '1.5' ? 'is-v15' : 'is-v10'
}

function clampDuration(raw: number): number {
  const rounded = Math.round(Number(raw) || 15)
  return Math.min(maxDuration.value, Math.max(minDuration.value, rounded))
}

function applyDurationValue(raw: number) {
  const clamped = clampDuration(raw)
  shotDurationMax.value = clamped
  customDurationActive.value = !DURATION_PRESETS.includes(clamped as typeof DURATION_PRESETS[number])
}

function selectPresetDuration(seconds: number) {
  if (seconds < minDuration.value || seconds > maxDuration.value) return
  customDurationActive.value = false
  shotDurationMax.value = seconds
}

function enableCustomDuration() {
  customDurationActive.value = true
  shotDurationMax.value = clampDuration(shotDurationMax.value)
}

function onCustomDurationInput(event: Event) {
  if (!(event.target instanceof HTMLInputElement)) return
  const parsed = Number(event.target.value)
  if (Number.isFinite(parsed)) {
    shotDurationMax.value = clampDuration(parsed)
  }
}

async function loadSkills() {
  loadingSkills.value = true
  skillsError.value = ''
  try {
    const { data } = await skillsApi.list('storyboard')
    skills.value = data.items
    defaultSkillId.value = data.default_skill_id
    const candidates = data.items.filter(item => item.is_active)
    if (props.initialSkillId !== undefined && candidates.some(item => item.id === props.initialSkillId)) {
      selectedSkillId.value = props.initialSkillId
    } else if (candidates.some(item => item.id === data.default_skill_id)) {
      selectedSkillId.value = data.default_skill_id
    } else if (candidates[0]) {
      selectedSkillId.value = candidates[0].id
    }
  } catch (error) {
    skillsError.value = (error as Error).message
  } finally {
    loadingSkills.value = false
  }
}

async function loadAssistantModels() {
  loadingAssistantModels.value = true
  assistantError.value = ''
  try {
    const { data } = await skillsApi.models()
    assistantOptions.value = data.map(model => toGroupedSelectOption(model))
    const saved = props.initialAssistantModelId || sessionStorage.getItem(preferenceKey()) || ''
    const matched = assistantOptions.value.find(option => option.value === saved)?.value
    if (matched) {
      selectedAssistantId.value = matched
    } else {
      const preferred = data.find(model => model.is_default) ?? data[0]
      selectedAssistantId.value = preferred ? String(preferred.id) : ''
      if (selectedAssistantId.value) sessionStorage.setItem(preferenceKey(), selectedAssistantId.value)
    }
  } catch (error) {
    assistantError.value = (error as Error).message
  } finally {
    loadingAssistantModels.value = false
  }
}

function chooseAssistantModel(value: string) {
  selectedAssistantId.value = value
  if (value) sessionStorage.setItem(preferenceKey(), value)
}

function chooseSkill(skill: CreativeSkill) {
  selectedSkillId.value = skill.id
  skillMenuOpen.value = false
}

function openSkillEditor(copy: boolean) {
  if (!selectedSkill.value) return
  skillMenuOpen.value = false
  skillEditorCopy.value = copy
  skillEditorOpen.value = true
}

function handleSkillSaved(saved: CreativeSkill) {
  skills.value = [...skills.value.filter(item => item.id !== saved.id), saved]
  selectedSkillId.value = saved.id
  skillEditorOpen.value = false
}

function resolveDefaultVideoModelId(): string {
  if (props.initialVideoModelId && props.videoModels.some(item => String(item.config_id) === props.initialVideoModelId)) {
    return props.initialVideoModelId
  }
  const preferred = props.videoModels.find(item => item.is_default) ?? props.videoModels[0]
  return preferred ? String(preferred.config_id) : ''
}

function syncInitialForm() {
  skillMenuOpen.value = false
  selectedVideoId.value = resolveDefaultVideoModelId()
  autoOptimize.value = props.initialAutoOptimize
  blockingMaps.value = props.initialBlockingMaps
  storyboardEnabled.value = props.initialStoryboardEnabled
  sheetModelId.value = props.initialSheetModelId || ''
  applyDurationValue(props.initialShotDurationMax || 15)
}

function submit() {
  if (!canSubmit.value) return
  emit('confirm', {
    skillId: selectedSkill.value?.id ?? -1,
    assistantModelConfigId: Number(selectedAssistantId.value),
    videoModelConfigId: selectedVideoId.value ? Number(selectedVideoId.value) : undefined,
    shotDurationMax: clampDuration(shotDurationMax.value),
    autoOptimizeVideoPrompts: Boolean(matchedOptimizerSkill.value) && autoOptimize.value,
    generateBlockingMaps: blockingMaps.value,
    storyboardEnabled: storyboardEnabled.value,
    sheetModelConfigId: storyboardEnabled.value && sheetModelId.value ? Number(sheetModelId.value) : undefined,
    replaceExisting: props.replaceExisting,
  })
}

function onDocumentPointerDown(event: PointerEvent) {
  if (!skillMenuOpen.value) return
  const target = event.target as Node | null
  if (target && !skillPickerRoot.value?.contains(target)) {
    skillMenuOpen.value = false
  }
}

function onWindowKeydown(event: KeyboardEvent) {
  if (skillEditorOpen.value) return
  if (event.key === 'Escape') {
    if (skillMenuOpen.value) {
      skillMenuOpen.value = false
      return
    }
    if (props.replaceExisting) {
      emit('cancel')
    }
  }
}

watch(() => props.videoModels, () => {
  if (!selectedVideoId.value || !props.videoModels.some(item => String(item.config_id) === selectedVideoId.value)) {
    selectedVideoId.value = resolveDefaultVideoModelId()
  }
  applyDurationValue(shotDurationMax.value)
})

watch(() => props.initialVideoModelId, value => {
  if (value && props.videoModels.some(item => String(item.config_id) === value)) {
    selectedVideoId.value = value
  }
})

watch(() => props.initialShotDurationMax, value => {
  if (typeof value === 'number' && value > 0) {
    applyDurationValue(value)
  }
})

watch(() => props.initialSkillId, value => {
  if (value !== undefined && activeSkills.value.some(item => item.id === value)) {
    selectedSkillId.value = value
  }
})

watch(() => props.initialStoryboardEnabled, enabled => {
  storyboardEnabled.value = enabled
})

watch(() => props.initialAutoOptimize, enabled => {
  autoOptimize.value = enabled
})

watch(() => props.initialSheetModelId, value => {
  if (value) sheetModelId.value = value
})

watch(() => [props.chapter?.id, props.replaceExisting], () => {
  skillMenuOpen.value = false
})

watch(selectedVideoModel, () => {
  const clamped = clampDuration(shotDurationMax.value)
  if (clamped !== shotDurationMax.value) {
    applyDurationValue(clamped)
  }
})

onMounted(() => {
  syncInitialForm()
  void loadSkills()
  void loadAssistantModels()
  window.addEventListener('pointerdown', onDocumentPointerDown, true)
  window.addEventListener('keydown', onWindowKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onDocumentPointerDown, true)
  window.removeEventListener('keydown', onWindowKeydown)
})
</script>

<template>
  <div class="sb-gen-stage" data-test="storyboard-generate-panel">
    <section class="sb-gen-panel" :aria-label="replaceExisting ? tr('重新解析分镜') : tr('解析分镜')">
      <header class="sb-gen-header">
        <div>
          <h2>{{ replaceExisting ? tr('重新解析分镜') : tr('解析分镜') }}</h2>
          <p>{{ tr('分镜解析设置') }}</p>
        </div>
        <AppButton
          v-if="replaceExisting"
          type="button"
          variant="ghost"
          size="sm"
          :disabled="submitting"
          @click="emit('cancel')"
        >
          <ArrowLeft :size="15" />
          {{ tr('返回分镜列表') }}
        </AppButton>
      </header>

      <div class="sb-gen-body">
        <div v-if="errorMessage" class="sb-gen-error-banner" role="alert">
          <AlertCircle :size="16" class="sb-gen-error-banner__icon" aria-hidden="true" />
          <div class="sb-gen-error-banner__copy">
            <strong>{{ tr('暂时无法生成分镜') }}</strong>
            <span>{{ errorMessage }}</span>
          </div>
          <AppButton type="button" variant="ghost" size="xs" @click="emit('return-script')">
            {{ tr('返回剧本') }}
          </AppButton>
        </div>

        <div v-if="chapter" class="sb-gen-scope-banner">
          <Info :size="15" class="sb-gen-scope-banner__icon" aria-hidden="true" />
          <span>
            {{ tr('已选择解析剧本范围：{p0}', { p0: episodeDisplayLabel(chapter) }) }}
          </span>
          <button type="button" class="sb-gen-link" @click="emit('inspect-chapter')">{{ tr('重新调整') }}</button>
        </div>

        <div v-if="replaceExisting && existingSceneCount > 0" class="sb-gen-replace-banner" role="status">
          {{ tr('新分镜校验成功后将替换本集现有 {p0} 个分镜；失败时保留原内容。', { p0: existingSceneCount }) }}
        </div>

        <div ref="skillPickerRoot" class="sb-gen-field">
          <div class="sb-gen-field__label-row">
            <span class="sb-gen-field__label">{{ tr('分镜解析版本') }}</span>
            <div v-if="selectedSkill" class="sb-gen-field__actions">
              <button type="button" class="sb-gen-link" @click="openSkillEditor(selectedSkill.builtin)">
                {{ selectedSkill.builtin ? tr('复制并微调技能') : tr('编辑此技能') }}
              </button>
            </div>
          </div>

          <div v-if="skillsError" class="sb-gen-inline-error" role="alert">
            <span>{{ skillsError }}</span>
            <AppButton type="button" variant="ghost" size="xs" @click="loadSkills">{{ tr('重试') }}</AppButton>
          </div>

          <div class="sb-skill-select">
            <button
              type="button"
              class="sb-skill-trigger"
              :class="{ 'is-open': skillMenuOpen }"
              :disabled="loadingSkills || !activeSkills.length"
              aria-haspopup="listbox"
              :aria-expanded="skillMenuOpen"
              :aria-label="tr('选择分镜解析版本')"
              data-test="sb-skill-trigger"
              @click="skillMenuOpen = !skillMenuOpen"
            >
              <template v-if="selectedSkill">
                <span class="sb-skill-badge" :class="versionToneClass(selectedSkill)">{{ versionBadgeText(selectedSkill) }}</span>
                <span class="sb-skill-copy">
                  <strong>
                    {{ selectedSkill.builtin ? tr(selectedSkill.name) : selectedSkill.name }}
                    <em v-if="selectedSkill.id === defaultSkillId">{{ tr('默认') }}</em>
                  </strong>
                  <small>{{ (selectedSkill.builtin && selectedSkill.description ? tr(selectedSkill.description) : selectedSkill.description) || tr('按所选分镜创作规范拆解剧本镜头与时间轴') }}</small>
                </span>
              </template>
              <span v-else class="sb-skill-placeholder">{{ loadingSkills ? tr('正在读取分镜版本…') : tr('暂无可用分镜技能') }}</span>
              <ChevronDown :size="16" class="sb-skill-chevron" aria-hidden="true" />
            </button>

            <div v-if="skillMenuOpen && activeSkills.length" class="sb-skill-menu" role="listbox" :aria-label="tr('分镜解析版本列表')" data-test="sb-skill-menu">
              <button
                v-for="skill in activeSkills"
                :key="skill.id"
                type="button"
                role="option"
                class="sb-skill-option"
                :class="{ 'is-selected': selectedSkill?.id === skill.id }"
                :aria-selected="selectedSkill?.id === skill.id"
                :data-test="`sb-skill-option-${skill.id}`"
                @click="chooseSkill(skill)"
              >
                <span class="sb-skill-badge" :class="versionToneClass(skill)">{{ versionBadgeText(skill) }}</span>
                <span class="sb-skill-copy">
                  <strong>
                    {{ skill.builtin ? tr(skill.name) : skill.name }}
                    <em v-if="skill.id === defaultSkillId">{{ tr('默认') }}</em>
                    <em v-else-if="!skill.builtin">{{ tr('自定义') }}</em>
                  </strong>
                  <small>{{ (skill.builtin && skill.description ? tr(skill.description) : skill.description) || tr('自定义分镜创作技能') }}</small>
                </span>
              </button>
            </div>
          </div>
        </div>

        <div class="sb-model-section">
          <div class="sb-model-grid">
            <div class="sb-gen-field">
              <div class="sb-gen-field__label-row">
                <span class="sb-gen-field__label">{{ tr('目标视频模型') }}</span>
                <small v-if="selectedVideoModel" class="sb-gen-field__hint">
                  {{ tr('单镜支持 {p0}s–{p1}s', { p0: minDuration, p1: maxDuration }) }}
                </small>
              </div>
              <AppSelect
                v-if="videoModelOptions.length"
                v-model="selectedVideoId"
                :options="videoModelOptions"
                :ariaLabel="tr('选择目标视频模型')"
              />
              <p v-else class="sb-gen-empty-note">{{ tr('当前暂未启用视频模型，将按通用标准视频分镜拆解。') }}</p>
            </div>

            <div class="sb-gen-field">
              <div class="sb-gen-field__label-row">
                <span class="sb-gen-field__label">{{ tr('分镜推理模型') }}</span>
                <small class="sb-gen-field__hint">{{ tr('剧本拆解与提示词生成') }}</small>
              </div>
              <AppSelect
                :model-value="selectedAssistantId"
                :ariaLabel="tr('选择分镜模型')"
                :options="[
                  { value: '', label: loadingAssistantModels ? tr('正在读取模型…') : assistantOptions.length ? tr('选择分镜模型') : tr('暂无 JSON Schema 输出模型') },
                  ...assistantOptions,
                ]"
                :disabled="loadingAssistantModels || !assistantOptions.length"
                @update:model-value="chooseAssistantModel"
              />
              <div v-if="assistantError" class="sb-gen-inline-error" role="alert">
                <span>{{ assistantError }}</span>
                <AppButton type="button" variant="ghost" size="xs" @click="loadAssistantModels">{{ tr('重试') }}</AppButton>
              </div>
            </div>
          </div>

          <div v-if="selectedVideoModel && matchedOptimizerSkill" class="sb-optimizer-bar" data-test="sb-optimizer-bar">
            <div class="sb-optimizer-bar__info">
              <WandSparkles :size="14" aria-hidden="true" />
              <span>{{ tr('已匹配专项优化 Skill：{p0}（一次融合直出目标模型提示词）', { p0: matchedOptimizerSkill }) }}</span>
            </div>
            <AppSwitch v-model="autoOptimize" size="sm" :label="tr('直出优化')" />
          </div>
        </div>

        <div class="sb-gen-field">
          <div class="sb-gen-field__label-row">
            <span class="sb-gen-field__label">{{ tr('单分镜最长时长') }}</span>
            <small class="sb-gen-field__hint">{{ tr('与项目设定同步') }}</small>
          </div>
          <div class="sb-duration-group" role="radiogroup" :aria-label="tr('单分镜最长时长')">
            <button
              v-for="preset in DURATION_PRESETS"
              :key="preset"
              type="button"
              role="radio"
              class="sb-duration-radio"
              :class="{
                'is-selected': !customDurationActive && shotDurationMax === preset,
                'is-disabled': preset < minDuration || preset > maxDuration,
              }"
              :aria-checked="!customDurationActive && shotDurationMax === preset"
              :disabled="preset < minDuration || preset > maxDuration"
              :title="preset > maxDuration ? tr('当前模型单镜最高支持 {p0}s', { p0: maxDuration }) : undefined"
              :data-test="`sb-duration-${preset}`"
              @click="selectPresetDuration(preset)"
            >
              <span class="sb-duration-radio__dot" aria-hidden="true" />
              <span>{{ preset }}s</span>
            </button>

            <div class="sb-duration-custom" :class="{ 'is-selected': customDurationActive }">
              <button
                type="button"
                role="radio"
                class="sb-duration-radio"
                :class="{ 'is-selected': customDurationActive }"
                :aria-checked="customDurationActive"
                data-test="sb-duration-custom"
                @click="enableCustomDuration"
              >
                <span class="sb-duration-radio__dot" aria-hidden="true" />
                <span>{{ tr('自定义') }}</span>
              </button>
              <input
                v-if="customDurationActive"
                type="number"
                class="sb-duration-custom__input"
                :min="minDuration"
                :max="maxDuration"
                :value="shotDurationMax"
                :aria-label="tr('自定义分镜最大秒数')"
                data-test="sb-duration-custom-input"
                @change="onCustomDurationInput"
              />
            </div>
          </div>
        </div>

        <div class="sb-gen-field">
          <div class="sb-gen-field__label-row">
            <span class="sb-gen-field__label">{{ tr('画面辅助生成') }}</span>
          </div>
          <div class="sb-aux-grid">
            <div
              class="sb-aux-card"
              :class="{ 'is-active': blockingMaps }"
              @click="blockingMaps = !blockingMaps"
            >
              <span class="sb-aux-card__icon" aria-hidden="true">
                <Compass :size="16" />
              </span>
              <div class="sb-aux-card__copy">
                <strong>{{ tr('生成空间定位图') }}</strong>
                <small>{{ tr('自动附带机位与人物站位方位参考图') }}</small>
              </div>
              <div @click.stop>
                <AppSwitch v-model="blockingMaps" size="sm" :aria-label="tr('生成空间定位图')" />
              </div>
            </div>

            <div
              class="sb-aux-card"
              :class="{ 'is-active': storyboardEnabled }"
              @click="storyboardEnabled = !storyboardEnabled"
            >
              <span class="sb-aux-card__icon" aria-hidden="true">
                <Layers :size="16" />
              </span>
              <div class="sb-aux-card__copy">
                <strong>{{ tr('同时生成故事版') }}</strong>
                <small>{{ tr('同步生成逐镜黑白构图线稿参考图') }}</small>
              </div>
              <div @click.stop>
                <AppSwitch v-model="storyboardEnabled" size="sm" :aria-label="tr('同时生成故事版')" />
              </div>
            </div>
          </div>

          <div v-if="storyboardEnabled" class="sb-sheet-bar">
            <div class="sb-sheet-bar__copy">
              <strong>{{ tr('线稿生图模型') }}</strong>
              <small>{{ tr('用于绘制本集逐镜故事版线稿') }}</small>
            </div>
            <div class="sb-sheet-bar__control">
              <ImageModelSelect
                v-model="sheetModelId"
                :label="tr('线稿生图模型')"
                :empty-label="tr('选择故事版生图模型')"
                :disabled="submitting"
              />
            </div>
          </div>
        </div>
      </div>

      <footer class="sb-gen-footer">
        <AppButton v-if="replaceExisting" type="button" variant="secondary" :disabled="submitting" @click="emit('cancel')">
          {{ tr('取消') }}
        </AppButton>
        <AppButton
          type="button"
          variant="primary"
          :disabled="!canSubmit"
          :loading="submitting"
          data-test="sb-confirm-generate"
          @click="submit"
        >
          <Sparkles v-if="!submitting" :size="15" />
          {{ tr('开始解析') }}
        </AppButton>
      </footer>
    </section>

    <SkillEditorDialog
      v-if="skillEditorOpen && selectedSkill"
      task="storyboard"
      :source="selectedSkill"
      :copy="skillEditorCopy"
      @close="skillEditorOpen = false"
      @saved="handleSkillSaved"
    />
  </div>
</template>

<style scoped>
.sb-gen-stage {
  display: grid;
  width: 100%;
  flex: 1 1 auto;
  min-height: calc(100vh - 210px);
  overflow-y: auto;
  box-sizing: border-box;
  place-items: center;
  align-content: center;
  padding: 20px 16px 36px;
}

.sb-gen-panel {
  display: grid;
  width: min(700px, 100%);
  border: 1px solid var(--app-border);
  border-radius: 22px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 18px 48px rgb(15 18 30 / 8%);
}

.sb-gen-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 22px 26px 12px;
}

.sb-gen-header h2 {
  margin: 0;
  color: var(--app-text);
  font-size: 20px;
  font-weight: 700;
}

.sb-gen-header p {
  margin: 4px 0 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
}

.sb-gen-body {
  display: grid;
  gap: 18px;
  padding: 6px 26px 22px;
}

.sb-gen-error-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  border: 1px solid color-mix(in srgb, var(--creation-danger, #d93848) 32%, var(--app-border));
  border-radius: 12px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--creation-danger, #d93848) 8%, var(--app-surface-muted));
  font-size: 12px;
}

.sb-gen-error-banner__icon {
  flex: 0 0 auto;
  margin-top: 1px;
  color: var(--creation-danger, #d93848);
}

.sb-gen-error-banner__copy {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 2px;
}

.sb-gen-error-banner__copy strong {
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 650;
}

.sb-gen-error-banner__copy span {
  color: var(--app-text-secondary);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.sb-gen-scope-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 11px;
  color: var(--app-text);
  background: var(--app-accent-soft);
  font-size: 12px;
}

.sb-gen-scope-banner__icon {
  flex: 0 0 auto;
  color: var(--app-accent);
}

.sb-gen-scope-banner > span {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sb-gen-replace-banner {
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 24%, var(--app-border));
  border-radius: 10px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 12px;
  line-height: 1.5;
}

.sb-gen-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--app-accent);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
  white-space: nowrap;
}

.sb-gen-link:hover {
  opacity: .85;
}

.sb-gen-link:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
  border-radius: 4px;
}

.sb-gen-field {
  display: grid;
  min-width: 0;
  align-content: start;
  gap: 8px;
}

.sb-gen-field__label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sb-gen-field__label {
  color: var(--app-text);
  font-size: 13px;
  font-weight: 650;
}

.sb-gen-field__hint {
  color: var(--app-text-muted);
  font-size: 11px;
  white-space: nowrap;
}

.sb-gen-empty-note {
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 12px;
}

.sb-gen-inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  color: var(--creation-danger, #d93848);
  background: var(--app-surface-muted);
  font-size: 12px;
}

.sb-skill-select {
  position: relative;
}

.sb-skill-trigger {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 11px 13px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease;
}

.sb-skill-trigger:hover:not(:disabled) {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}

.sb-skill-trigger.is-open {
  border-color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 12%, transparent);
}

.sb-skill-trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.sb-skill-trigger:disabled {
  opacity: .6;
  cursor: not-allowed;
}

.sb-skill-badge {
  display: grid;
  width: 44px;
  height: 44px;
  flex: 0 0 44px;
  place-items: center;
  border-radius: 11px;
  color: #fff;
  font-size: 13px;
  font-weight: 750;
  letter-spacing: -.01em;
  box-shadow: 0 6px 14px rgb(37 64 145 / 18%);
}

.sb-skill-badge.is-v10 {
  background: linear-gradient(135deg, #6ba6ff, #4a7dff);
}

.sb-skill-badge.is-v15 {
  background: linear-gradient(135deg, #3ea8a6, #3867d6);
}

.sb-skill-badge.is-custom {
  background: linear-gradient(135deg, #7c5cff, #5338c8);
}

.sb-skill-copy {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 3px;
}

.sb-skill-copy strong {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--app-text);
  font-size: 13px;
  font-weight: 700;
}

.sb-skill-copy strong em {
  padding: 1px 6px;
  border-radius: 5px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-style: normal;
  font-size: 10px;
  font-weight: 650;
}

.sb-skill-copy small {
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.sb-skill-placeholder {
  flex: 1;
  color: var(--app-text-muted);
  font-size: 12px;
}

.sb-skill-chevron {
  flex: 0 0 auto;
  color: var(--app-text-muted);
  transition: transform .16s ease;
}

.sb-skill-trigger.is-open .sb-skill-chevron {
  transform: rotate(180deg);
}

.sb-skill-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  left: 0;
  z-index: 30;
  display: grid;
  gap: 4px;
  max-height: 256px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 18px 48px rgb(15 18 30 / 22%);
}

.sb-skill-option {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  color: var(--app-text);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease;
}

.sb-skill-option:hover {
  background: var(--app-surface-hover);
}

.sb-skill-option.is-selected {
  border-color: color-mix(in srgb, var(--app-accent) 32%, transparent);
  background: var(--app-accent-soft);
}

.sb-skill-option:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.sb-model-section {
  display: grid;
  gap: 10px;
}

.sb-model-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.sb-optimizer-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 22%, var(--app-border));
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.sb-optimizer-bar__info {
  display: inline-flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
  color: var(--app-accent);
  font-size: 11.5px;
  font-weight: 600;
}

.sb-duration-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.sb-duration-radio {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 13px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color .14s ease, background-color .14s ease;
}

.sb-duration-radio:hover:not(:disabled) {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}

.sb-duration-radio.is-selected {
  border-color: color-mix(in srgb, var(--app-accent) 48%, var(--app-border));
  background: var(--app-accent-soft);
}

.sb-duration-radio__dot {
  position: relative;
  width: 14px;
  height: 14px;
  box-sizing: border-box;
  border: 1.5px solid var(--app-border-strong);
  border-radius: 50%;
  background: var(--app-surface);
  transition: border-color .14s ease, background-color .14s ease;
}

.sb-duration-radio:hover:not(:disabled) .sb-duration-radio__dot {
  border-color: var(--app-accent);
}

.sb-duration-radio.is-selected .sb-duration-radio__dot {
  border-width: 4.5px;
  border-color: var(--app-accent);
}

.sb-duration-radio:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.sb-duration-radio:disabled,
.sb-duration-radio.is-disabled {
  color: var(--app-text-muted);
  opacity: .45;
  cursor: not-allowed;
}

.sb-duration-custom {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.sb-duration-custom__input {
  width: 66px;
  height: 34px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 12.5px;
}

.sb-duration-custom__input:focus,
.sb-duration-custom__input:focus-visible {
  outline: 0;
  border-color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 16%, transparent);
}

.sb-aux-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.sb-aux-card {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 11px;
  padding: 12px 13px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  background: var(--app-surface-muted);
  cursor: pointer;
  user-select: none;
  transition: border-color .15s ease, background-color .15s ease;
}

.sb-aux-card:hover {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}

.sb-aux-card:focus-within {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.sb-aux-card.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 38%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent-soft) 55%, var(--app-surface));
}

.sb-aux-card__icon {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  place-items: center;
  border-radius: 9px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  box-shadow: inset 0 0 0 1px var(--app-border);
}

.sb-aux-card.is-active .sb-aux-card__icon {
  color: var(--app-accent);
  background: var(--app-accent-soft);
  box-shadow: none;
}

.sb-aux-card__copy {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 2px;
}

.sb-aux-card__copy strong {
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 650;
}

.sb-aux-card__copy small {
  color: var(--app-text-secondary);
  font-size: 11px;
  line-height: 1.4;
}

.sb-sheet-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 14px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.sb-sheet-bar__copy {
  display: grid;
  gap: 2px;
}

.sb-sheet-bar__copy strong {
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 650;
}

.sb-sheet-bar__copy small {
  color: var(--app-text-secondary);
  font-size: 11px;
}

.sb-sheet-bar__control {
  min-width: min(260px, 100%);
  flex: 1 1 240px;
  max-width: 320px;
}

.sb-gen-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 26px 18px;
  border-top: 1px solid var(--app-border);
  border-radius: 0 0 22px 22px;
  background: var(--app-surface-muted);
}

@media (max-width: 600px) {
  .sb-model-grid,
  .sb-aux-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
