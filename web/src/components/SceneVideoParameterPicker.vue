<script setup lang="ts">
import { maxVideoDuration, modelDuration } from '@/shared/videoDuration'
import { matchSupportedOption } from '@/shared/modelPricing'
import { tr } from '@/i18n'
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { ChevronDown, ChevronUp, Clock, Volume2 } from 'lucide-vue-next'
import type { AutoAudioEnhancement, AutoEnhancement, SeedAudioModelOption, VideoGenerationModel } from '@/types'
import { claimExclusivePopover } from '@/shared/exclusivePopover'
import AutoEnhancementPicker from '@/components/AutoEnhancementPicker.vue'
import InstantHelpTip from '@/components/InstantHelpTip.vue'
import { audioEnhancementEstimate } from '@/shared/autoEnhancement'
import { money } from '@/features/billing/recordDisplay'
import type { EnhancementModel } from '@/features/video-export/api'

const STANDARD_ASPECT_RATIOS = ['16:9', '4:3', '1:1', '3:4', '9:16', '21:9'] as const
const STANDARD_OUTPUT_FORMATS = ['mp4', 'mov'] as const

const props = withDefaults(defineProps<{
  model: VideoGenerationModel | null
  mode: 'reference' | 'keyframes'
  duration: number
  aspectRatio: string
  resolution: string
  outputFormat?: string
  returnLastFrame: boolean
  showReturnLastFrame?: boolean
  autoEnhancement?: AutoEnhancement | null
  enhancementModels?: EnhancementModel[]
  autoAudioEnhancement?: AutoAudioEnhancement | null
  audioEnhancementModels?: SeedAudioModelOption[]
  showAudioEnhancement?: boolean
}>(), {
  outputFormat: 'mp4',
  showReturnLastFrame: true,
  autoEnhancement: null,
  autoAudioEnhancement: null,
  showAudioEnhancement: true,
})

const emit = defineEmits<{
  'update:duration': [value: number]
  'update:aspectRatio': [value: string]
  'update:resolution': [value: string]
  'update:outputFormat': [value: string]
  'update:returnLastFrame': [value: boolean]
  'update:autoEnhancement': [value: AutoEnhancement | null]
  'update:autoAudioEnhancement': [value: AutoAudioEnhancement | null]
}>()

const trigger = ref<HTMLElement | null>(null)
const panel = ref<HTMLElement | null>(null)
const open = ref(false)
const panelStyle = ref<Record<string, string>>({})
const panelThemeStyle = ref<Record<string, string>>({})
const exclusiveSource = Symbol('video-parameter-picker')
let releaseExclusive: (() => void) | null = null

const capabilities = computed(() => props.model?.capabilities)
const supportedRatios = computed(() => capabilities.value?.aspect_ratios_by_mode[props.mode]
  || capabilities.value?.aspect_ratios
  || [])

const displayRatios = computed(() => {
  const ordered: string[] = [...STANDARD_ASPECT_RATIOS]
  for (const r of supportedRatios.value) {
    if (!ordered.includes(r)) ordered.push(r)
  }
  return ordered
})

const selectedRatio = computed(() => supportedRatios.value.includes(props.aspectRatio)
  ? props.aspectRatio
  : supportedRatios.value.includes(capabilities.value?.default_aspect_ratio || '')
    ? capabilities.value?.default_aspect_ratio || supportedRatios.value[0] || 'adaptive'
    : supportedRatios.value[0] || 'adaptive')

const selectedResolution = computed(() => matchSupportedOption(capabilities.value?.resolutions, props.resolution)
  ?? matchSupportedOption(capabilities.value?.resolutions, capabilities.value?.default_resolution)
  ?? capabilities.value?.default_resolution
  ?? capabilities.value?.resolutions[0]
  ?? '720p')

const supportedFormats = computed(() => capabilities.value?.output_formats?.length
  ? capabilities.value.output_formats.map(f => f.toLowerCase())
  : ['mp4'])

const selectedOutputFormat = computed(() => {
  const candidate = (props.outputFormat || '').toLowerCase()
  if (supportedFormats.value.includes(candidate)) return candidate
  const def = (capabilities.value?.default_output_format || 'mp4').toLowerCase()
  return supportedFormats.value.includes(def) ? def : (supportedFormats.value[0] || 'mp4')
})

const maxDuration = computed(() => capabilities.value
  ? maxVideoDuration(capabilities.value, selectedResolution.value)
  : 30)

const selectedDuration = computed(() => {
  const caps = capabilities.value
  const seconds = Math.round(props.duration || caps?.duration_min || 4)
  return caps ? modelDuration(seconds, caps, selectedResolution.value) : Math.max(4, Math.min(30, seconds))
})

const durationSliderPercent = computed(() => {
  const min = capabilities.value?.duration_min || 4
  const max = maxDuration.value
  if (max <= min) return 100
  return Math.max(0, Math.min(100, ((selectedDuration.value - min) / (max - min)) * 100))
})

const isAudioEnhanceOn = computed(() => Boolean(props.autoAudioEnhancement?.enabled))
const audioEnhanceAvailable = computed(() => Boolean(props.audioEnhancementModels?.length))
const audioFeeEstimate = computed(() => {
  if (!isAudioEnhanceOn.value || !props.audioEnhancementModels?.length) return 0
  return audioEnhancementEstimate(
    props.audioEnhancementModels,
    selectedDuration.value,
    props.autoAudioEnhancement?.model_config_id,
  )
})

const summaryRatioText = computed(() => selectedRatio.value === 'adaptive' ? tr('自适应') : selectedRatio.value)
const summaryResolutionText = computed(() => props.autoEnhancement
  ? `${selectedResolution.value} → ${props.autoEnhancement.resolution.toUpperCase()}`
  : selectedResolution.value)
const summary = computed(() => (
  tr('{p0}秒 · {p1} · {p2}', {
    p0: selectedDuration.value,
    p1: summaryRatioText.value,
    p2: summaryResolutionText.value,
  }) + (selectedOutputFormat.value !== 'mp4' ? ` · ${selectedOutputFormat.value}` : '')
))

const summaryIconStyle = computed(() => {
  if (selectedRatio.value === 'adaptive') return { width: '20px', height: '12px' }
  const [rawWidth, rawHeight] = selectedRatio.value.split(':').map(Number)
  if (!rawWidth || !rawHeight) return { width: '20px', height: '12px' }
  const ratio = rawWidth / rawHeight
  return ratio >= 1
    ? { width: `${Math.min(21, 12 * ratio)}px`, height: '12px' }
    : { width: '12px', height: `${Math.min(18, 12 / ratio)}px` }
})

function ratioShape(value: string) {
  const [rawWidth, rawHeight] = value.split(':').map(Number)
  if (!rawWidth || !rawHeight) return { width: '22px', height: '15px' }
  const ratio = rawWidth / rawHeight
  if (ratio >= 1) return { width: `${Math.min(26, Math.round(14 * ratio))}px`, height: '14px' }
  return { width: '14px', height: `${Math.min(24, Math.round(14 / ratio))}px` }
}

function isRatioSupported(ratio: string): boolean {
  return supportedRatios.value.includes(ratio)
}

function selectRatio(ratio: string) {
  if (!isRatioSupported(ratio)) return
  emit('update:aspectRatio', ratio)
}

function selectOutputFormat(fmt: string) {
  if (!supportedFormats.value.includes(fmt)) return
  emit('update:outputFormat', fmt)
}

function setReturnLastFrame(value: boolean) {
  if (value && !capabilities.value?.supports_return_last_frame) return
  emit('update:returnLastFrame', value)
}

function setAudioEnhancement(enabled: boolean) {
  if (enabled) {
    if (!props.audioEnhancementModels?.length) return
    emit('update:autoAudioEnhancement', {
      enabled: true,
      model_config_id: props.audioEnhancementModels[0]?.id ?? null,
      output_format: 'wav',
      sample_rate: 44100,
    })
  } else {
    emit('update:autoAudioEnhancement', null)
  }
}

function positionPanel() {
  const anchor = trigger.value?.getBoundingClientRect()
  const element = panel.value
  if (!anchor || !element) return
  const margin = 10
  const gap = 8
  const width = Math.min(420, window.innerWidth - margin * 2)
  const height = element.getBoundingClientRect().height
  const left = Math.min(
    window.innerWidth - width - margin,
    Math.max(margin, anchor.left),
  )
  const above = anchor.top - height - gap
  const top = above >= margin
    ? above
    : Math.min(window.innerHeight - height - margin, anchor.bottom + gap)
  panelStyle.value = {
    ...panelThemeStyle.value,
    top: `${Math.max(margin, top)}px`,
    left: `${left}px`,
    width: `${width}px`,
  }
}

function captureTriggerTheme() {
  const element = trigger.value
  if (!element) return
  const style = getComputedStyle(element)
  const themeValue = (workflowVariable: string, appVariable: string, fallback: string) => (
    style.getPropertyValue(workflowVariable).trim()
    || style.getPropertyValue(appVariable).trim()
    || fallback
  )
  panelThemeStyle.value = {
    '--app-surface': themeValue('--vf-bg-elevated', '--app-surface', '#fff'),
    '--app-surface-raised': themeValue('--vf-bg-elevated', '--app-surface-raised', '#fff'),
    '--app-surface-muted': themeValue('--vf-bg-muted', '--app-surface-muted', '#f3f4f8'),
    '--app-border': themeValue('--vf-border-subtle', '--app-border', '#e3e5ec'),
    '--app-border-strong': themeValue('--vf-border-strong', '--app-border-strong', '#d3d6e0'),
    '--app-text': themeValue('--vf-text-primary', '--app-text', '#303442'),
    '--app-text-secondary': themeValue('--vf-text-secondary', '--app-text-secondary', '#656b7b'),
    '--app-text-muted': themeValue('--vf-text-tertiary', '--app-text-muted', '#9398a8'),
    '--app-accent': themeValue('--vf-accent', '--app-accent', '#5b5cf6'),
    '--app-accent-soft': themeValue('--vf-bg-tint', '--app-accent-soft', '#eeefff'),
    'color-scheme': style.colorScheme.trim().startsWith('dark') ? 'dark' : 'light',
  }
}

async function toggle() {
  if (!props.model) return
  if (open.value) {
    close()
    return
  }
  captureTriggerTheme()
  releaseExclusive?.()
  releaseExclusive = claimExclusivePopover(exclusiveSource, close)
  open.value = true
  await nextTick()
  positionPanel()
  window.addEventListener('resize', positionPanel)
  window.addEventListener('scroll', positionPanel, true)
  window.addEventListener('pointerdown', closeFromOutside, true)
  window.addEventListener('keydown', closeFromEscape)
}

function close() {
  open.value = false
  releaseExclusive?.()
  releaseExclusive = null
  window.removeEventListener('resize', positionPanel)
  window.removeEventListener('scroll', positionPanel, true)
  window.removeEventListener('pointerdown', closeFromOutside, true)
  window.removeEventListener('keydown', closeFromEscape)
}

function closeFromOutside(event: PointerEvent) {
  const target = event.target
  if (target instanceof Element && target.closest('.video-parameter-child-menu')) return
  if (!(target instanceof Node)) return
  if (trigger.value?.contains(target) || panel.value?.contains(target)) return
  close()
}

function closeFromEscape(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}

function updateDuration(event: Event) {
  const raw = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(raw)) return
  const min = capabilities.value?.duration_min || 4
  const max = maxDuration.value
  emit('update:duration', Math.max(min, Math.min(max, Math.round(raw))))
}

function selectResolution(resolution: string) {
  emit('update:resolution', resolution)
  const caps = capabilities.value
  if (!caps) return
  const clamped = modelDuration(selectedDuration.value, caps, resolution)
  if (clamped !== selectedDuration.value) emit('update:duration', clamped)
}

onBeforeUnmount(close)
</script>

<template>
  <button
    ref="trigger"
    type="button"
    class="video-parameter-trigger"
    :disabled="!model"
    :aria-expanded="open"
    aria-haspopup="dialog"
    :aria-label="showReturnLastFrame ? tr('设置视频时长、比例、分辨率和尾帧衔接') : tr('设置视频时长、比例和分辨率')"
    @click="toggle"
  >
    <Clock :size="12" class="trigger-clock" aria-hidden="true" />
    <span
      class="summary-icon"
      :class="{ 'is-adaptive': selectedRatio === 'adaptive' }"
      :style="summaryIconStyle"
      aria-hidden="true"
    />
    <span>{{ summary }}</span>
    <span v-if="isAudioEnhanceOn" class="audio-enhance-chip" :title="tr('已开启 SeedAudio-1.5 音频增强')">
      <Volume2 :size="11" />
    </span>
    <ChevronUp v-if="open" :size="13" />
    <ChevronDown v-else :size="13" />
  </button>

  <Teleport to="body">
    <Transition name="parameter-panel">
      <section
        v-if="open"
        ref="panel"
        class="video-parameter-panel"
        :style="panelStyle"
        role="dialog"
        :aria-label="tr('视频生成参数')"
      >
        <!-- 视频时长 -->
        <div class="parameter-section is-first">
          <div class="section-header">
            <h3>{{ tr('视频时长') }}</h3>
            <span class="duration-range-hint">
              {{ capabilities?.duration_min || 4 }}s – {{ maxDuration }}s
            </span>
          </div>

          <div
            v-if="capabilities?.duration_choices?.length"
            class="pill-track"
            :style="{ gridTemplateColumns: `repeat(${capabilities.duration_choices.length}, minmax(0, 1fr))` }"
            role="radiogroup"
            :aria-label="tr('视频时长')"
          >
            <button
              v-for="seconds in capabilities.duration_choices"
              :key="seconds"
              type="button"
              class="pill-option"
              :class="{ 'is-selected': selectedDuration === seconds }"
              role="radio"
              :aria-checked="selectedDuration === seconds"
              @click="emit('update:duration', seconds)"
            >
              {{ seconds }} {{ tr('秒') }}
            </button>
          </div>

          <div v-else class="duration-slider-row">
            <input
              class="duration-slider"
              type="range"
              :min="capabilities?.duration_min || 4"
              :max="maxDuration"
              :value="selectedDuration"
              :style="{ '--slider-pct': `${durationSliderPercent}%` }"
              :aria-label="tr('视频时长 {p0} 秒', { p0: selectedDuration })"
              @input="updateDuration"
            />
            <label class="duration-box">
              <input
                type="number"
                class="duration-number-input"
                :min="capabilities?.duration_min || 4"
                :max="maxDuration"
                :value="selectedDuration"
                :aria-label="tr('输入视频时长秒数')"
                @change="updateDuration"
              />
              <span>s</span>
            </label>
          </div>
        </div>

        <!-- 视频清晰度 -->
        <div class="parameter-section">
          <h3>{{ tr('视频清晰度') }}</h3>
          <div
            class="pill-track"
            :style="{ gridTemplateColumns: `repeat(${Math.max(1, (capabilities?.resolutions || []).length)}, minmax(0, 1fr))` }"
            role="radiogroup"
            :aria-label="tr('视频清晰度')"
          >
            <button
              v-for="resolution in capabilities?.resolutions || []"
              :key="resolution"
              type="button"
              class="pill-option"
              :class="{ 'is-selected': selectedResolution === resolution }"
              role="radio"
              :aria-checked="selectedResolution === resolution"
              @click="selectResolution(resolution)"
            >
              {{ resolution }}
            </button>
          </div>
        </div>

        <!-- 画面比例 -->
        <div class="parameter-section">
          <h3>{{ tr('画面比例') }}</h3>
          <div
            class="pill-track ratio-grid"
            :style="{ gridTemplateColumns: `repeat(${Math.min(7, displayRatios.length)}, minmax(0, 1fr))` }"
            role="radiogroup"
            :aria-label="tr('画面比例')"
          >
            <button
              v-for="ratio in displayRatios"
              :key="ratio"
              type="button"
              class="pill-option ratio-option"
              :class="{ 'is-selected': selectedRatio === ratio }"
              role="radio"
              :aria-checked="selectedRatio === ratio"
              :disabled="!isRatioSupported(ratio)"
              :title="!isRatioSupported(ratio) ? tr('当前模型不支持该比例') : undefined"
              @click="selectRatio(ratio)"
            >
              <span v-if="ratio === 'adaptive'" class="adaptive-ratio">AUTO</span>
              <i v-else class="ratio-wireframe" :style="ratioShape(ratio)" />
              <span>{{ ratio === 'adaptive' ? tr('自适应') : ratio }}</span>
            </button>
          </div>
        </div>

        <!-- 视频增强 (1080p / 2K / 4K / 不选) -->
        <AutoEnhancementPicker
          v-if="enhancementModels"
          :model-value="autoEnhancement"
          :models="enhancementModels"
          :duration="selectedDuration"
          :source-resolution="selectedResolution"
          @update:model-value="emit('update:autoEnhancement', $event)"
        />

        <!-- 返回尾帧 -->
        <div v-if="showReturnLastFrame" class="parameter-section">
          <div class="section-header">
            <div class="section-title-with-tip">
              <h3>{{ tr('返回尾帧') }}</h3>
              <InstantHelpTip
                :size="13"
                :content="tr('完成后自动作为下一镜头的参考图，章节末尾会衔接下一章')"
              />
            </div>
          </div>
          <div
            class="pill-track two-col"
            role="switch"
            :aria-checked="returnLastFrame && Boolean(capabilities?.supports_return_last_frame)"
            :aria-label="tr('返回尾帧')"
            @click="capabilities?.supports_return_last_frame && setReturnLastFrame(!returnLastFrame)"
          >
            <button
              type="button"
              class="pill-option"
              :class="{ 'is-selected': returnLastFrame && Boolean(capabilities?.supports_return_last_frame) }"
              :disabled="!capabilities?.supports_return_last_frame"
              :title="!capabilities?.supports_return_last_frame ? tr('当前模型不支持返回尾帧') : undefined"
              @click.stop="setReturnLastFrame(true)"
            >
              {{ tr('开启') }}
            </button>
            <button
              type="button"
              class="pill-option"
              :class="{ 'is-selected': !returnLastFrame || !capabilities?.supports_return_last_frame }"
              @click.stop="setReturnLastFrame(false)"
            >
              {{ tr('关闭') }}
            </button>
          </div>
        </div>

        <!-- 音频增强 (SeedAudio-1.5) -->
        <div v-if="showAudioEnhancement && audioEnhancementModels !== undefined" class="parameter-section">
          <div class="section-header">
            <div class="section-title-with-tip">
              <h3>{{ tr('音频增强') }}</h3>
              <InstantHelpTip
                :size="13"
                :content="tr('调用 SeedAudio-1.5 模型增强视频音频，修复瑕疵音轨并补充材质与环境音效，须额外增加 SeedAudio-1.5 费用消耗')"
              />
            </div>
            <span v-if="isAudioEnhanceOn && audioFeeEstimate > 0" class="extra-fee-hint">
              +{{ money(audioFeeEstimate) }}
            </span>
          </div>
          <div class="pill-track two-col" role="radiogroup" :aria-label="tr('音频增强')">
            <button
              type="button"
              class="pill-option"
              :class="{ 'is-selected': isAudioEnhanceOn }"
              role="radio"
              :aria-checked="isAudioEnhanceOn"
              :disabled="!audioEnhanceAvailable"
              :title="!audioEnhanceAvailable ? tr('暂无可用 SeedAudio-1.5 音频增强模型，请先同步或启用配置') : undefined"
              data-audio-enhance="on"
              @click="setAudioEnhancement(true)"
            >
              {{ tr('开启') }}
            </button>
            <button
              type="button"
              class="pill-option"
              :class="{ 'is-selected': !isAudioEnhanceOn }"
              role="radio"
              :aria-checked="!isAudioEnhanceOn"
              data-audio-enhance="off"
              @click="setAudioEnhancement(false)"
            >
              {{ tr('关闭') }}
            </button>
          </div>
        </div>

        <!-- 视频格式 (mp4 / mov) -->
        <div class="parameter-section">
          <h3>{{ tr('视频格式') }}</h3>
          <div class="pill-track two-col" role="radiogroup" :aria-label="tr('视频格式')">
            <button
              v-for="fmt in STANDARD_OUTPUT_FORMATS"
              :key="fmt"
              type="button"
              class="pill-option"
              :class="{ 'is-selected': selectedOutputFormat === fmt }"
              role="radio"
              :aria-checked="selectedOutputFormat === fmt"
              :disabled="!supportedFormats.includes(fmt)"
              :title="!supportedFormats.includes(fmt) ? tr('当前模型仅支持 {p0} 格式', { p0: supportedFormats.join('/') }) : undefined"
              :data-output-format="fmt"
              @click="selectOutputFormat(fmt)"
            >
              {{ fmt }}
            </button>
          </div>
        </div>
      </section>
    </Transition>
  </Teleport>
</template>

<style scoped>
.video-parameter-trigger {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  border: 0;
  border-radius: 9px;
  color: var(--vf-text-secondary, var(--app-text-secondary, #656b7b));
  background: var(--vf-bg-elevated, var(--app-surface, #fff));
  box-shadow: inset 0 0 0 1px var(--vf-border-subtle, var(--app-border, #e3e5ec));
  font-family: inherit;
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.16s ease, box-shadow 0.16s ease;
}

.video-parameter-trigger:hover:not(:disabled),
.video-parameter-trigger[aria-expanded='true'] {
  color: var(--vf-accent, var(--app-accent, #5b5cf6));
  box-shadow: inset 0 0 0 1px var(--vf-accent, var(--app-accent, #5b5cf6)), 0 3px 12px rgb(55 57 112 / 10%);
}

.video-parameter-trigger:focus-visible {
  outline: 2px solid var(--vf-accent, var(--app-accent, #5b5cf6));
  outline-offset: 2px;
}

.video-parameter-trigger:disabled {
  color: var(--vf-text-tertiary, var(--app-text-muted, #9398a8));
  cursor: not-allowed;
}

.trigger-clock {
  opacity: 0.78;
}

.summary-icon {
  display: inline-block;
  box-sizing: border-box;
  flex: 0 0 auto;
  border: 1.5px solid currentColor;
  border-radius: 2px;
  transition: width 0.16s ease, height 0.16s ease;
}

.summary-icon.is-adaptive {
  border-style: dashed;
}

.audio-enhance-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 999px;
  color: var(--vf-accent, var(--app-accent, #5b5cf6));
  background: var(--vf-bg-tint, var(--app-accent-soft, #eeefff));
}

.video-parameter-panel {
  position: fixed;
  z-index: 1400;
  box-sizing: border-box;
  max-height: calc(100vh - 20px);
  overflow-y: auto;
  padding: 18px;
  border: 1px solid var(--app-border, #e3e5ec);
  border-radius: 18px;
  color: var(--app-text, #303442);
  background: var(--app-surface-raised, #fff);
  box-shadow: 0 18px 48px rgb(15 23 42 / 18%);
  scrollbar-width: thin;
  transform-origin: bottom left;
}

.parameter-section {
  margin-top: 14px;
}

.parameter-section.is-first {
  margin-top: 0;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.section-title-with-tip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.parameter-section h3 {
  margin: 0 0 8px;
  color: var(--app-text-secondary, #656b7b);
  font-size: 12px;
  font-weight: 500;
}

.section-header h3 {
  margin: 0;
}

.duration-range-hint {
  color: var(--app-text-muted, #9398a8);
  font-size: 11px;
}

.extra-fee-hint {
  color: var(--app-accent, #5b5cf6);
  font-size: 11px;
  font-weight: 600;
}

.help-tip {
  display: inline-flex;
  align-items: center;
  color: var(--app-text-muted, #9398a8);
  cursor: help;
}

.help-tip:hover,
.help-tip:focus-visible {
  color: var(--app-accent, #5b5cf6);
  outline: none;
}

.duration-slider-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.duration-slider {
  flex: 1;
  height: 4px;
  margin: 0;
  border-radius: 999px;
  accent-color: var(--app-text, #1f2330);
  cursor: pointer;
}

.duration-box {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  min-width: 62px;
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--app-border, #e3e5ec);
  border-radius: 11px;
  background: var(--app-surface, #fff);
  color: var(--app-text, #303442);
  font-size: 13px;
  font-weight: 600;
}

.duration-box:focus-within {
  border-color: var(--app-accent, #5b5cf6);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent, #5b5cf6) 18%, transparent);
}

.duration-number-input {
  width: 28px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: right;
  appearance: textfield;
}

.duration-number-input::-webkit-outer-spin-button,
.duration-number-input::-webkit-inner-spin-button {
  appearance: none;
  margin: 0;
}

.duration-number-input:focus {
  outline: none;
}

.pill-track {
  display: grid;
  gap: 4px;
  padding: 4px;
  border-radius: 12px;
  background: var(--app-surface-muted, #f3f4f8);
  border: 1px solid var(--app-border, #e5e7ef);
}

.pill-track.two-col {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.pill-option {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: var(--app-text-secondary, #656b7b);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.16s ease, color 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease;
}

.pill-option:hover:not(:disabled):not(.is-selected) {
  color: var(--app-text, #303442);
  background: color-mix(in srgb, var(--app-surface, #fff) 55%, transparent);
}

.pill-option:focus-visible {
  outline: 2px solid var(--app-accent, #5b5cf6);
  outline-offset: 1px;
}

.pill-option.is-selected {
  color: var(--app-text, #1f2330);
  font-weight: 600;
  background: var(--app-surface, #fff);
  border-color: var(--app-border, #e3e5ec);
  box-shadow: 0 2px 6px rgb(15 23 42 / 8%);
}

.pill-option:disabled {
  opacity: 0.38;
  cursor: not-allowed;
}

.ratio-option {
  flex-direction: column;
  gap: 6px;
  min-height: 58px;
  padding: 7px 4px;
  font-size: 11px;
}

.ratio-wireframe {
  display: block;
  box-sizing: border-box;
  border: 1.75px solid currentColor;
  border-radius: 2.5px;
}

.adaptive-ratio {
  display: grid;
  width: 28px;
  height: 15px;
  place-items: center;
  border: 1.25px dashed currentColor;
  border-radius: 3px;
  font-size: 8px;
  font-weight: 700;
}

.parameter-panel-enter-active,
.parameter-panel-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.parameter-panel-enter-from,
.parameter-panel-leave-to {
  opacity: 0;
  transform: translateY(6px) scale(0.985);
}

@media (max-width: 520px) {
  .video-parameter-panel {
    padding: 15px;
    border-radius: 16px;
  }
  .ratio-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
  }
}

@media (prefers-reduced-motion: reduce) {
  .parameter-panel-enter-active,
  .parameter-panel-leave-active,
  .pill-option {
    transition-duration: 0.01ms;
  }
}
</style>
