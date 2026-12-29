<script setup lang="ts">
import { modelDuration } from '@/shared/videoDuration'
import BillingPriceTag from '@/components/BillingPriceTag.vue'
import { estimateVideoCost, matchSupportedOption } from '@/shared/modelPricing'
import { tr } from '@/i18n'

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, Link2, ListChecks, Sparkles, X } from 'lucide-vue-next'
import InstantHelpTip from './InstantHelpTip.vue'
import AppButton from '@/components/AppButton.vue'
import AppScrollArea from '@/components/AppScrollArea.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppSwitch from '@/components/AppSwitch.vue'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import type { VideoGenerationModel } from '@/types'
import type { AutoAudioEnhancement, AutoEnhancement, SeedAudioModelOption, VideoDefaults } from '@/types'
import type { EnhancementModel } from '@/features/video-export/api'
import AutoEnhancementPicker from '@/components/AutoEnhancementPicker.vue'
import { currentAutoEnhancement, autoEnhancementAvailable } from '@/shared/autoEnhancement'

export interface BatchVideoSceneOption {
  id: number
  sequence: number
  disabled?: boolean
  disabledReason?: string
  mode: 'reference' | 'keyframes'
  duration: number
  hasVideoReference?: boolean
  inputVideoSeconds?: number
  inputImageCount?: number
}

export interface BatchVideoGenerationRequest {
  sceneIds: number[]
  modelConfigId: number
  resolution: string
  aspectRatio: string
  outputFormat?: string
  returnLastFrame: boolean
  autoEnhancement?: AutoEnhancement | null
  autoAudioEnhancement?: AutoAudioEnhancement | null
}

const props = withDefaults(defineProps<{
  open: boolean
  scenes: BatchVideoSceneOption[]
  models: VideoGenerationModel[]
  initialModelConfigId?: number
  initialResolution?: string
  initialAspectRatio?: string
  initialOutputFormat?: string
  initialReturnLastFrame?: boolean
  initialAutoEnhancement?: AutoEnhancement | null
  initialAutoAudioEnhancement?: AutoAudioEnhancement | null
  enhancementModels?: EnhancementModel[]
  audioEnhancementModels?: SeedAudioModelOption[]
  parametersOnly?: boolean
  saving?: boolean
  autoSave?: boolean
}>(), { autoSave: true })

const emit = defineEmits<{
  close: []
  generate: [request: BatchVideoGenerationRequest]
  applyDefaults: [settings: VideoDefaults, remember: boolean]
  'update:autoSave': [value: boolean]
}>()

const dialog = ref<HTMLElement | null>(null)
const selectedIds = ref<number[]>([])
const selectedModelId = ref('')
const selectedResolution = ref('')
const selectedAspectRatio = ref('')
const selectedOutputFormat = ref('mp4')
const returnLastFrame = ref(false)
const autoEnhancement = ref<AutoEnhancement | null>(null)
const autoAudioEnhancement = ref<AutoAudioEnhancement | null>(null)
const rememberDefaults = ref(true)
const supportedOutputFormats = computed(() => selectedModel.value?.capabilities.output_formats?.map(f => f.toLowerCase()) || ['mp4'])
const autoInvalid = computed(() => !autoEnhancementAvailable(autoEnhancement.value, props.enhancementModels || [], selectedResolution.value))
const selectedModel = computed(() => props.models.find(model => String(model.config_id) === selectedModelId.value) || null)
const modelOptions = computed(() => props.models.map(model => toGroupedSelectOption(model)))
const resolutionOptions = computed(() => selectedModel.value?.capabilities.resolutions || [])
const parameterScenes = computed(() => {
  if (props.parametersOnly) return props.scenes
  const selected = props.scenes.filter(scene => selectedIds.value.includes(scene.id) && !scene.disabled)
  return selected.length ? selected : props.scenes.filter(scene => !scene.disabled)
})
const aspectRatioOptions = computed(() => {
  const model = selectedModel.value
  if (!model) return []
  const modes = [...new Set(parameterScenes.value.map(scene => scene.mode))]
  const supportedByMode = modes.map(mode => model.capabilities.aspect_ratios_by_mode[mode] || model.capabilities.aspect_ratios)
  return supportedByMode[0]?.filter(ratio => supportedByMode.every(items => items.includes(ratio))) || model.capabilities.aspect_ratios
})
function sceneDisabledReason(scene: BatchVideoSceneOption) {
  if (scene.disabledReason) return scene.disabledReason
  if (!selectedModel.value) return tr('未选择视频模型')
  if (!selectedModel.value.capabilities.generation_modes.includes(scene.mode)) return tr('所选模型不支持该生成方式')
  return ''
}
const eligibleScenes = computed(() => props.scenes.filter(scene => !sceneDisabledReason(scene)))
const allSelected = computed(() => (
  Boolean(eligibleScenes.value.length)
  && eligibleScenes.value.every(scene => selectedIds.value.includes(scene.id))
))
const selectedGenerationScenes = computed(() => {
  const model = selectedModel.value
  if (!model) return []
  return eligibleScenes.value
    .filter(scene => selectedIds.value.includes(scene.id))
    .map(scene => ({ ...scene, duration: modelDuration(scene.duration, model.capabilities, selectedResolution.value) }))
})
const totalDuration = computed(() => selectedGenerationScenes.value.reduce((sum, scene) => sum + scene.duration, 0))
const estimatedTotal = computed(() => selectedGenerationScenes.value.reduce((sum, scene) => {
  const maxRefImages = selectedModel.value?.capabilities.max_reference_images
  const rawImageCount = scene.inputImageCount ?? 0
  const effectiveImageCount = scene.mode === 'reference' && maxRefImages != null
    ? Math.min(rawImageCount, maxRefImages)
    : rawImageCount
  return sum + estimateVideoCost(
    selectedModel.value?.pricing,
    selectedResolution.value,
    scene.duration,
    Boolean(scene.hasVideoReference),
    scene.inputVideoSeconds ?? 0,
    effectiveImageCount,
  )
}, 0))

function close() {
  emit('close')
}

function toggleScene(scene: BatchVideoSceneOption) {
  if (sceneDisabledReason(scene)) return
  selectedIds.value = selectedIds.value.includes(scene.id)
    ? selectedIds.value.filter(id => id !== scene.id)
    : [...selectedIds.value, scene.id]
}

function toggleAll() {
  selectedIds.value = allSelected.value ? [] : eligibleScenes.value.map(scene => scene.id)
}

function submit() {
  const modelConfigId = Number(selectedModelId.value)
  if ((!props.parametersOnly && !selectedIds.value.length) || !modelConfigId || !selectedResolution.value || !selectedAspectRatio.value || autoInvalid.value) return
  if (props.parametersOnly) {
    emit('applyDefaults', {
      model_config_id: modelConfigId,
      resolution: selectedResolution.value,
      aspect_ratio: selectedAspectRatio.value,
      ...(selectedOutputFormat.value && selectedOutputFormat.value !== 'mp4' ? { output_format: selectedOutputFormat.value } : {}),
      return_last_frame: returnLastFrame.value,
      auto_enhancement: currentAutoEnhancement(autoEnhancement.value, props.enhancementModels || []),
      ...(autoAudioEnhancement.value?.enabled ? { auto_audio_enhancement: autoAudioEnhancement.value } : {}),
    }, rememberDefaults.value)
    return
  }
  emit('generate', {
    sceneIds: [...selectedIds.value],
    modelConfigId,
    resolution: selectedResolution.value,
    aspectRatio: selectedAspectRatio.value,
    ...(selectedOutputFormat.value && selectedOutputFormat.value !== 'mp4' ? { outputFormat: selectedOutputFormat.value } : {}),
    returnLastFrame: returnLastFrame.value,
    ...(autoEnhancement.value ? { autoEnhancement: currentAutoEnhancement(autoEnhancement.value, props.enhancementModels || []) } : {}),
    ...(autoAudioEnhancement.value?.enabled ? { autoAudioEnhancement: autoAudioEnhancement.value } : {}),
  })
}

function normalizeParameters() {
  const model = selectedModel.value
  if (!model) return
  const matchedCurrent = matchSupportedOption(resolutionOptions.value, selectedResolution.value)
  if (matchedCurrent) {
    selectedResolution.value = matchedCurrent
  } else {
    selectedResolution.value = matchSupportedOption(resolutionOptions.value, props.initialResolution)
      ?? matchSupportedOption(resolutionOptions.value, model.capabilities.default_resolution)
      ?? model.capabilities.default_resolution
      ?? resolutionOptions.value[0]
      ?? ''
  }
  if (!aspectRatioOptions.value.includes(selectedAspectRatio.value)) {
    selectedAspectRatio.value = aspectRatioOptions.value.includes(props.initialAspectRatio || '')
      ? props.initialAspectRatio || ''
      : aspectRatioOptions.value.includes(model.capabilities.default_aspect_ratio)
        ? model.capabilities.default_aspect_ratio
        : aspectRatioOptions.value[0] || ''
  }
  if (!model.capabilities.supports_return_last_frame) returnLastFrame.value = false
  if (!supportedOutputFormats.value.includes(selectedOutputFormat.value)) {
    selectedOutputFormat.value = (model.capabilities.default_output_format || 'mp4').toLowerCase()
  }
  const eligibleIds = new Set(eligibleScenes.value.map(scene => scene.id))
  const filteredIds = selectedIds.value.filter(id => eligibleIds.has(id))
  if (filteredIds.length !== selectedIds.value.length) selectedIds.value = filteredIds
}

function handleKeydown(event: KeyboardEvent) {
  if (!props.open || event.key !== 'Escape') return
  event.preventDefault()
  close()
}

watch(() => props.open, async open => {
  if (!open) return
  selectedIds.value = []
  returnLastFrame.value = props.initialReturnLastFrame === true
  autoEnhancement.value = props.initialAutoEnhancement || null
  autoAudioEnhancement.value = props.initialAutoAudioEnhancement || null
  selectedOutputFormat.value = (props.initialOutputFormat || 'mp4').toLowerCase()
  rememberDefaults.value = true
  selectedModelId.value = String(
    props.models.some(model => model.config_id === props.initialModelConfigId)
      ? props.initialModelConfigId
      : props.models[0]?.config_id || '',
  )
  selectedResolution.value = props.initialResolution || ''
  selectedAspectRatio.value = props.initialAspectRatio || ''
  normalizeParameters()
  await nextTick()
  dialog.value?.focus()
}, { immediate: true })

watch(() => props.scenes, scenes => {
  const eligibleIds = new Set(scenes.filter(scene => !sceneDisabledReason(scene)).map(scene => scene.id))
  selectedIds.value = selectedIds.value.filter(id => eligibleIds.has(id))
})
watch([selectedModelId, selectedIds], normalizeParameters)

onMounted(() => window.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <Teleport to="body">
    <Transition name="batch-video-dialog">
      <div v-if="open" class="batch-video-dialog__backdrop" @click.self="close">
        <section
          ref="dialog"
          class="batch-video-dialog"
          :class="{ 'is-parameters': parametersOnly }"
          role="dialog"
          aria-modal="true"
          aria-labelledby="batch-video-dialog-title"
          tabindex="-1"
        >
          <header class="batch-video-dialog__header">
            <span class="batch-video-dialog__icon" aria-hidden="true"><ListChecks :size="22" /></span>
            <div>
              <h2 id="batch-video-dialog-title">{{ parametersOnly ? tr('批量修改本章参数') : tr('批量生视频') }}</h2>
            </div>
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="parametersOnly ? tr('关闭批量参数') : tr('关闭批量生视频')" @click="close"><X :size="18" /></AppButton>
          </header>

          <AppScrollArea class="batch-video-dialog__body" :aria-label="tr('生成参数与分镜选择')">
          <section class="batch-video-dialog__settings" :aria-label="tr('统一生成设置')">
            <label><span>{{ tr('统一模型') }}</span><AppSelect v-model="selectedModelId" :options="modelOptions" :ariaLabel="tr('批量视频模型')" density="compact" /></label>
            <label><span>{{ tr('统一比例') }}</span><AppSelect v-model="selectedAspectRatio" :options="aspectRatioOptions" :ariaLabel="tr('批量视频比例')" density="compact" /></label>
            <label><span>{{ tr('统一分辨率') }}</span><AppSelect v-model="selectedResolution" :options="resolutionOptions" :ariaLabel="tr('批量视频分辨率')" density="compact" /></label>
          </section>

          <div class="batch-video-toggles">
            <button
              type="button"
              class="batch-video-last-frame"
              :class="{ 'is-selected': returnLastFrame }"
              role="switch"
              :aria-checked="returnLastFrame"
              :disabled="!selectedModel?.capabilities.supports_return_last_frame"
              @click="returnLastFrame = !returnLastFrame"
            >
              <Link2 :size="16" />
              <span><strong>{{ tr('尾帧连续生成') }}</strong><small>{{ returnLastFrame ? tr('按分镜顺序逐个执行，失败或尾帧未就绪时停止') : tr('开启后无需值守，上一镜头尾帧会注入下一镜头') }}</small></span>
              <i><Check v-if="returnLastFrame" :size="13" /></i>
            </button>
            <AutoEnhancementPicker class="batch-video-auto-enhancement" v-model="autoEnhancement" :models="enhancementModels || []" :duration="scenes.filter(scene => selectedIds.includes(scene.id)).reduce((sum, scene) => sum + scene.duration, 0)" :source-resolution="selectedResolution" />
            <div class="batch-extra-row">
              <div v-if="audioEnhancementModels !== undefined" class="batch-pill-group">
                <span class="batch-pill-label">
                  {{ tr('音频增强') }}
                  <InstantHelpTip :size="12" :content="tr('调用 SeedAudio-1.5 模型增强视频音频，须额外增加 SeedAudio-1.5 费用消耗')" />
                </span>
                <div class="batch-pill-track">
                  <button
                    type="button"
                    class="batch-pill-btn"
                    :class="{ 'is-selected': Boolean(autoAudioEnhancement?.enabled) }"
                    :disabled="!audioEnhancementModels?.length"
                    @click="autoAudioEnhancement = { enabled: true, model_config_id: audioEnhancementModels?.[0]?.id ?? null, output_format: 'wav', sample_rate: 44100 }"
                  >
                    {{ tr('开启') }}
                  </button>
                  <button
                    type="button"
                    class="batch-pill-btn"
                    :class="{ 'is-selected': !autoAudioEnhancement?.enabled }"
                    @click="autoAudioEnhancement = null"
                  >
                    {{ tr('关闭') }}
                  </button>
                </div>
              </div>
              <div class="batch-pill-group">
                <span class="batch-pill-label">{{ tr('视频格式') }}</span>
                <div class="batch-pill-track">
                  <button
                    v-for="fmt in (['mp4', 'mov'] as const)"
                    :key="fmt"
                    type="button"
                    class="batch-pill-btn"
                    :class="{ 'is-selected': selectedOutputFormat === fmt }"
                    :disabled="!supportedOutputFormats.includes(fmt)"
                    @click="selectedOutputFormat = fmt"
                  >
                    {{ fmt }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <div v-if="parametersOnly" class="batch-video-remember">
            <AppSwitch :model-value="autoSave" size="sm" :label="tr('自动保存分镜修改')" @update:model-value="emit('update:autoSave', $event)" />
            <AppSwitch v-model="rememberDefaults" size="sm" :label="tr('保存为本项目后续章节的默认参数')" />
          </div>

          <AppScrollArea v-if="!parametersOnly" class="batch-video-dialog__scroller" :aria-label="tr('可选择的分镜列表')">
            <div class="batch-video-dialog__grid">
              <label
                v-for="scene in scenes"
                :key="scene.id"
                class="batch-video-scene"
                :class="{
                  'is-selected': selectedIds.includes(scene.id),
                  'is-disabled': Boolean(sceneDisabledReason(scene)),
                }"
                :title="sceneDisabledReason(scene)"
              >
                <input
                  type="checkbox"
                  :checked="selectedIds.includes(scene.id)"
                  :disabled="Boolean(sceneDisabledReason(scene))"
                  :aria-label="tr('选择分镜 {p0}{p1}', { p0: scene.sequence, p1: sceneDisabledReason(scene) ? `，${sceneDisabledReason(scene)}` : '' })"
                  @change="toggleScene(scene)"
                >
                <span class="batch-video-scene__checkbox" aria-hidden="true"><Check :size="15" /></span>
                <strong>{{ tr('分镜') }}{{ scene.sequence }}</strong>
                <span v-if="sceneDisabledReason(scene)" class="visually-hidden">{{ sceneDisabledReason(scene) }}</span>
              </label>
            </div>
          </AppScrollArea>
          </AppScrollArea>

          <footer class="batch-video-dialog__footer">
            <div v-if="!parametersOnly">
              <AppButton type="button" class="batch-video-dialog__select-all" variant="soft" :disabled="!eligibleScenes.length" @click="toggleAll">
                {{ allSelected ? tr('取消全选') : tr('全选') }}
              </AppButton>
              <span class="batch-video-dialog__duration" role="status">{{ tr('已选分镜共 {p0} 秒', { p0: totalDuration }) }}</span>
            </div>
            <div>
              <AppButton type="button" variant="soft" @click="close">{{ tr('取消') }}</AppButton>
              <AppButton
                type="button"
                class="batch-video-dialog__submit"
                variant="primary"
                :disabled="(!parametersOnly && !selectedIds.length) || Boolean(autoInvalid) || saving"
                :aria-label="parametersOnly ? tr('应用本章参数') : tr('生成所选 {p0} 条分镜视频', { p0: selectedIds.length })"
                @click="submit"
              >
                <Sparkles :size="15" />{{ parametersOnly ? tr('应用到本章') : tr('开始') }}<BillingPriceTag v-if="!parametersOnly" :cost="estimatedTotal" :pricing="selectedModel?.pricing" />
              </AppButton>
            </div>
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.batch-video-dialog__backdrop {
  position: fixed;
  inset: 0;
  z-index: 130;
  display: grid;
  place-items: center;
  padding: 22px;
  background: rgb(31 34 44 / 48%);
  backdrop-filter: blur(8px);
}
.batch-video-dialog {
  display: grid;
  width: min(720px,100%);
  max-height: min(620px,calc(100vh - 44px));
  grid-template-rows: auto minmax(0,1fr) auto;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 22px;
  outline: 0;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 36px 110px rgb(19 22 34 / 34%);
}
.batch-video-dialog__header {
  display: grid;
  grid-template-columns: 48px minmax(0,1fr) 36px;
  align-items: center;
  gap: 14px;
  min-height: 82px;
  padding: 16px 22px;
  background: linear-gradient(135deg,var(--app-accent-soft),var(--app-surface));
}
.batch-video-dialog__icon {
  display: grid;
  width: 48px;
  height: 48px;
  place-items: center;
  border-radius: 14px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  box-shadow: inset 0 0 0 1px var(--app-border),var(--app-shadow);
}
.batch-video-dialog__header h2 { margin: 0; font-size: 20px; line-height: 1.2; letter-spacing: -.025em; }
.batch-video-dialog__header > button { color: var(--app-text-secondary); }
.batch-video-dialog__settings { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 10px; padding: 14px 20px 12px; border-top: 1px solid var(--app-border); border-bottom: 1px solid var(--app-border); background: var(--app-surface); }
.batch-video-dialog__settings > label { display: grid; min-width: 0; gap: 6px; color: var(--app-text-muted); font-size: 10px; font-weight: 650; }
.batch-video-toggles { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); align-items: start; gap: 10px; padding: 12px 20px; }
.batch-video-auto-enhancement { min-width: 0; margin-top: 0; }
.batch-extra-row { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
.batch-pill-group { display: grid; gap: 6px; }
.batch-pill-label { display: inline-flex; align-items: center; gap: 4px; color: var(--app-text-secondary); font-size: 12px; font-weight: 500; }
.batch-help { display: inline-flex; align-items: center; color: var(--app-text-muted); cursor: help; }
.batch-pill-track { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; padding: 4px; border-radius: 11px; background: var(--app-surface-muted); border: 1px solid var(--app-border); }
.batch-pill-btn { min-height: 32px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--app-text-secondary); font-family: inherit; font-size: 12px; font-weight: 500; cursor: pointer; }
.batch-pill-btn.is-selected { color: var(--app-text); font-weight: 600; background: var(--app-surface); border-color: var(--app-border); box-shadow: 0 2px 6px rgb(15 23 42 / 8%); }
.batch-pill-btn:disabled { opacity: .4; cursor: not-allowed; }
.batch-video-remember{display:flex;align-items:center;gap:8px;margin:0 20px 12px;color:var(--app-text-secondary);font-size:12px}.batch-video-dialog__body{min-height:0;overflow-y:auto}.batch-video-dialog.is-parameters .batch-video-dialog__footer{justify-content:flex-end}
.batch-video-dialog__settings :deep(.app-select) { min-width: 0; }
.batch-video-last-frame { display: grid; min-height: 84px; grid-template-columns: 17px minmax(0,1fr) 34px; align-items: center; gap: 10px; padding: 12px; border: 1px solid var(--app-border); border-radius: 11px; color: var(--app-text-secondary); background: var(--app-surface-muted); text-align: left; cursor: pointer; }
.batch-video-last-frame > svg { color: var(--app-accent); }
.batch-video-last-frame > span { display: grid; gap: 3px; }
.batch-video-last-frame strong { color: var(--app-text); font-size: 12px; }
.batch-video-last-frame small { color: var(--app-text-secondary); font-size: 11px; line-height: 1.5; }
.batch-video-last-frame > i { display: flex; width: 34px; height: 21px; align-items: center; justify-content: flex-start; padding: 3px; border-radius: 999px; color: #fff; background: var(--app-border-strong); }
.batch-video-last-frame > i::before { width: 15px; height: 15px; border-radius: 50%; background: #fff; content: ''; }
.batch-video-last-frame.is-selected { border-color: color-mix(in srgb,var(--app-accent) 38%,var(--app-border)); background: var(--app-accent-soft); }
.batch-video-last-frame.is-selected > i { justify-content: flex-end; background: var(--app-accent); }
.batch-video-last-frame.is-selected > i::before { display: none; }
.batch-video-last-frame:hover:not(:disabled) { border-color: var(--app-accent); }
.batch-video-last-frame:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.batch-video-last-frame:disabled { opacity: .5; cursor: not-allowed; }
.batch-video-dialog :deep(.app-button--ghost) { color: var(--app-text-secondary); background: transparent; }
.batch-video-dialog :deep(.app-button--ghost:hover:not(:disabled)) { color: var(--app-text); background: var(--app-surface-hover); }
.batch-video-dialog__scroller { min-height: 0; margin: 0 16px; padding: 10px 4px 14px; }
.batch-video-dialog__grid { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 10px 12px; }
.batch-video-scene {
  position: relative;
  display: flex;
  min-height: 58px;
  align-items: center;
  gap: 11px;
  padding: 0 14px;
  border-radius: 11px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  box-shadow: inset 0 0 0 2px var(--app-border);
  cursor: pointer;
  transition: color .16s ease,background-color .16s ease,box-shadow .16s ease,transform .16s ease;
}
.batch-video-scene:hover:not(.is-disabled) { color: var(--app-text); background: var(--app-surface-hover); box-shadow: inset 0 0 0 2px var(--app-border-strong); transform: translateY(-1px); }
.batch-video-scene.is-selected { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 2px var(--app-accent); }
.batch-video-scene.is-disabled { color: var(--app-text-muted); background: var(--app-surface-muted); opacity: .48; cursor: not-allowed; }
.batch-video-scene input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.batch-video-scene__checkbox {
  display: grid;
  width: 19px;
  height: 19px;
  flex: 0 0 19px;
  place-items: center;
  border-radius: 5px;
  color: transparent;
  background: var(--app-surface);
  box-shadow: inset 0 0 0 2px var(--app-border-strong);
}
.batch-video-scene.is-selected .batch-video-scene__checkbox { color: #fff; background: var(--app-accent); box-shadow: none; }
.batch-video-scene:focus-within { outline: 3px solid rgb(91 92 246 / 18%); outline-offset: 2px; }
.batch-video-scene strong { font-size: 13px; font-weight: 620; }
.batch-video-dialog__footer {
  display: flex;
  min-height: 76px;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px;
  padding: 14px 20px 16px;
  background: var(--app-surface);
  box-shadow: 0 -12px 34px rgb(36 40 57 / 5%);
}
.batch-video-dialog__duration { color: var(--app-text-secondary); font-size: 12px; font-variant-numeric: tabular-nums; }
.batch-video-dialog__footer > div { display: flex; align-items: center; gap: 10px; }
.batch-video-dialog__footer :deep(.app-button) { min-width: 84px; min-height: 40px; border-radius: 10px; font-size: 12px; }
.batch-video-dialog__footer :deep(.app-button--soft) { color: var(--app-text-secondary); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); }
.batch-video-dialog__footer :deep(.app-button--soft:hover:not(:disabled)) { color: var(--app-text); background: var(--app-surface-hover); box-shadow: inset 0 0 0 1px var(--app-border-strong); }
.batch-video-dialog__select-all { justify-self: start; }
.batch-video-dialog__submit { min-width: 90px; }
.batch-video-cost { margin-left: 6px; font-size: 10px; font-weight: 600; opacity: .85; }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); clip-path: inset(50%); white-space: nowrap; }
.batch-video-dialog-enter-active,.batch-video-dialog-leave-active { transition: opacity .18s ease; }
.batch-video-dialog-enter-active .batch-video-dialog,.batch-video-dialog-leave-active .batch-video-dialog { transition: transform .18s ease,opacity .18s ease; }
.batch-video-dialog-enter-from,.batch-video-dialog-leave-to { opacity: 0; }
.batch-video-dialog-enter-from .batch-video-dialog,.batch-video-dialog-leave-to .batch-video-dialog { opacity: 0; transform: translateY(10px) scale(.985); }
@media (max-width: 680px) {
  .batch-video-dialog__backdrop { padding: 0; }
  .batch-video-dialog { width: 100%; max-height: 100vh; min-height: 100vh; border-radius: 0; }
  .batch-video-dialog__header { grid-template-columns: 44px minmax(0,1fr) 36px; min-height: 76px; gap: 11px; padding: 14px 16px; }
  .batch-video-dialog__icon { width: 44px; height: 44px; border-radius: 13px; }
  .batch-video-dialog__header h2 { font-size: 19px; }
  .batch-video-dialog__grid { grid-template-columns: 1fr; gap: 10px; }
  .batch-video-dialog__settings { grid-template-columns: 1fr; padding: 12px 14px; }
  .batch-video-toggles { grid-template-columns: 1fr; padding: 12px 14px; }
  .batch-video-remember { margin-inline: 14px; }
  .batch-video-dialog__scroller { margin: 0 10px; }
  .batch-video-scene { min-height: 56px; }
  .batch-video-dialog__footer { min-height: 72px; padding: 12px 14px 14px; }
  .batch-video-dialog__footer :deep(.app-button) { min-width: 74px; min-height: 40px; }
}
@media (prefers-reduced-motion: reduce) {
  .batch-video-dialog-enter-active,.batch-video-dialog-leave-active,.batch-video-dialog-enter-active .batch-video-dialog,.batch-video-dialog-leave-active .batch-video-dialog,.batch-video-scene { transition: none; }
}
</style>
