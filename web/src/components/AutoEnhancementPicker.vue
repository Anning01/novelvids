<script setup lang="ts">
import { computed } from 'vue'
import InstantHelpTip from '@/components/InstantHelpTip.vue'
import { tr } from '@/i18n'
import { money } from '@/features/billing/recordDisplay'
import { enhancementEstimate, resolutionShortSide } from '@/shared/autoEnhancement'
import type { AutoEnhancement } from '@/types'
import type { EnhancementModel } from '@/features/video-export/api'

const props = withDefaults(defineProps<{
  modelValue: AutoEnhancement | null
  models: EnhancementModel[]
  duration?: number
  sourceResolution?: string
  disabled?: boolean
}>(), {
  duration: 0,
  sourceResolution: '',
})

const emit = defineEmits<{
  'update:modelValue': [value: AutoEnhancement | null]
}>()

interface TierChoice {
  value: '1080p' | '2k' | '4k'
  label: string
  shortSide: number
}

const TIERS: TierChoice[] = [
  { value: '1080p', label: '1080p', shortSide: 1080 },
  { value: '2k', label: '2K', shortSide: 1440 },
  { value: '4k', label: '4K', shortSide: 2160 },
]

const sourceSide = computed(() => resolutionShortSide(props.sourceResolution))

function modelForTier(tier: TierChoice): EnhancementModel | null {
  if (!props.models.length) return null
  if (props.modelValue?.model_config_id) {
    const preferred = props.models.find(m => m.id === props.modelValue?.model_config_id)
    if (preferred?.resolutions.some(r => r.value === tier.value)) return preferred
  }
  return props.models.find(m => m.resolutions.some(r => r.value === tier.value)) || null
}

function tierDisabledReason(tier: TierChoice): string {
  if (props.disabled) return tr('当前不可修改')
  if (!props.models.length) return tr('暂无可用视频增强服务，请先完成配置')
  if (tier.shortSide <= sourceSide.value) return tr('增强目标须高于当前生成清晰度（{p0}）', { p0: props.sourceResolution || '720p' })
  if (!modelForTier(tier)) return tr('增强服务未启用 {p0} 档位', { p0: tier.label })
  return ''
}

const activeResolution = computed(() => props.modelValue?.resolution?.toLowerCase() || '')

const activeModel = computed(() => {
  if (!props.modelValue) return null
  return props.models.find(item => item.id === props.modelValue?.model_config_id) || props.models[0] || null
})

const estimate = computed(() => {
  if (!props.modelValue || props.duration <= 0) return null
  const tier = TIERS.find(item => item.value === activeResolution.value)
  if (!tier) return null
  return enhancementEstimate(activeModel.value?.pricing, tier.shortSide, props.duration)
})

const invalidSelection = computed(() => {
  if (!props.modelValue) return false
  const tier = TIERS.find(item => item.value === activeResolution.value)
  if (!tier) return true
  return Boolean(tierDisabledReason(tier))
})

function selectNone() {
  if (props.disabled) return
  if (props.modelValue !== null) emit('update:modelValue', null)
}

function selectTier(tier: TierChoice) {
  if (tierDisabledReason(tier)) return
  if (activeResolution.value === tier.value) {
    emit('update:modelValue', null)
    return
  }
  const chosen = modelForTier(tier)
  if (!chosen) return
  emit('update:modelValue', {
    model_config_id: chosen.id,
    resolution: tier.value,
    ...(chosen.config_version ? { config_version: chosen.config_version } : {}),
  })
}
</script>

<template>
  <section class="auto-enhancement-picker" :aria-label="tr('视频增强')">
    <div class="auto-enhancement-header">
      <div class="auto-enhancement-title">
        <span>{{ tr('视频增强') }}</span>
        <InstantHelpTip
          :size="13"
          :content="tr('视频生成完成后自动超分增强并更新当前版本；可不选，或再次点击已选清晰度取消')"
        />
      </div>
      <span v-if="estimate && !invalidSelection" class="auto-enhancement-fee">
        {{ tr('预计 {p0}–{p1}', { p0: money(estimate.min), p1: money(estimate.max) }) }}
      </span>
    </div>

    <div class="pill-track" role="radiogroup" :aria-label="tr('视频增强清晰度')">
      <button
        type="button"
        class="pill-option"
        :class="{ 'is-selected': !modelValue }"
        role="radio"
        :aria-checked="!modelValue"
        :disabled="disabled"
        @click="selectNone"
      >
        {{ tr('不选') }}
      </button>
      <button
        v-for="tier in TIERS"
        :key="tier.value"
        type="button"
        class="pill-option"
        :class="{ 'is-selected': activeResolution === tier.value }"
        role="radio"
        :aria-checked="activeResolution === tier.value"
        :disabled="Boolean(tierDisabledReason(tier))"
        :title="tierDisabledReason(tier) || tr('点击选择 {p0}，再次点击可取消', { p0: tier.label })"
        :data-enhance-tier="tier.value"
        @click="selectTier(tier)"
      >
        {{ tier.label }}
      </button>
    </div>

    <p v-if="invalidSelection" class="auto-enhancement-alert" role="alert">
      {{ tr('请选择高于生成分辨率且已启用的高清化目标') }}
    </p>
  </section>
</template>

<style scoped>
.auto-enhancement-picker {
  margin-top: 14px;
  color: var(--app-text, #303442);
}

.auto-enhancement-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.auto-enhancement-title {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--app-text-secondary, #656b7b);
  font-size: 12px;
  font-weight: 500;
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

.auto-enhancement-fee {
  color: var(--app-accent, #5b5cf6);
  font-size: 11px;
  font-weight: 600;
}

.pill-track {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  padding: 4px;
  border-radius: 12px;
  background: var(--app-surface-muted, #f3f4f8);
  border: 1px solid var(--app-border, #e5e7ef);
}

.pill-option {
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
  opacity: 0.42;
  cursor: not-allowed;
}

.auto-enhancement-alert {
  margin: 6px 0 0;
  color: var(--creation-danger, #dc2626);
  font-size: 11px;
  line-height: 1.45;
}
</style>
