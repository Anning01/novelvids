<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { CircleHelp } from 'lucide-vue-next'

const props = withDefaults(defineProps<{
  content: string
  size?: number
}>(), {
  size: 13,
})

const triggerRef = ref<HTMLElement | null>(null)
const bubbleRef = ref<HTMLElement | null>(null)
const visible = ref(false)
const bubbleStyle = ref<Record<string, string>>({})
const themeVars = ref<Record<string, string>>({})

function captureTheme() {
  const el = triggerRef.value
  if (!el) return
  const style = getComputedStyle(el)
  const pick = (vfVar: string, appVar: string, fallback: string) => (
    style.getPropertyValue(vfVar).trim()
    || style.getPropertyValue(appVar).trim()
    || fallback
  )
  themeVars.value = {
    '--tip-bg': pick('--vf-bg-elevated', '--app-surface-raised', '#1f2330'),
    '--tip-text': pick('--vf-text-primary', '--app-text', '#303442'),
    '--tip-border': pick('--vf-border-strong', '--app-border', '#d8dce6'),
  }
}

function updatePosition() {
  const anchor = triggerRef.value?.getBoundingClientRect()
  const bubble = bubbleRef.value
  if (!anchor || !bubble) return
  const margin = 10
  const gap = 7
  const rect = bubble.getBoundingClientRect()
  const left = Math.min(
    window.innerWidth - rect.width - margin,
    Math.max(margin, anchor.left + anchor.width / 2 - rect.width / 2),
  )
  const above = anchor.top - rect.height - gap
  const top = above >= margin
    ? above
    : Math.min(window.innerHeight - rect.height - margin, anchor.bottom + gap)

  bubbleStyle.value = {
    ...themeVars.value,
    top: `${Math.max(margin, Math.round(top))}px`,
    left: `${Math.round(left)}px`,
  }
}

async function show() {
  if (!props.content || visible.value) return
  captureTheme()
  visible.value = true
  await nextTick()
  updatePosition()
  window.addEventListener('scroll', hide, true)
  window.addEventListener('resize', hide)
  window.addEventListener('keydown', onKeydown)
}

function hide() {
  if (!visible.value) return
  visible.value = false
  window.removeEventListener('scroll', hide, true)
  window.removeEventListener('resize', hide)
  window.removeEventListener('keydown', onKeydown)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') hide()
}

onBeforeUnmount(hide)
</script>

<template>
  <span
    ref="triggerRef"
    class="instant-help-tip"
    tabindex="0"
    :aria-label="content"
    @pointerenter="show"
    @pointerleave="hide"
    @focus="show"
    @blur="hide"
  >
    <CircleHelp :size="size" aria-hidden="true" />
  </span>

  <Teleport to="body">
    <Transition name="instant-tip-fade">
      <div
        v-if="visible && content"
        ref="bubbleRef"
        class="instant-help-bubble"
        :style="bubbleStyle"
        role="tooltip"
      >
        {{ content }}
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.instant-help-tip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px;
  margin: -2px;
  border-radius: 999px;
  color: var(--app-text-muted, #9398a8);
  cursor: help;
  transition: color 0.12s ease, background-color 0.12s ease;
}

.instant-help-tip:hover,
.instant-help-tip:focus-visible {
  color: var(--app-accent, #5b5cf6);
  background: color-mix(in srgb, var(--app-accent, #5b5cf6) 10%, transparent);
  outline: none;
}

.instant-help-bubble {
  position: fixed;
  z-index: 2300;
  max-width: min(300px, calc(100vw - 20px));
  padding: 8px 11px;
  border: 1px solid var(--tip-border, var(--app-border, #d8dce6));
  border-radius: 10px;
  background: var(--tip-bg, var(--app-surface-raised, #fff));
  color: var(--tip-text, var(--app-text, #303442));
  box-shadow: 0 10px 28px rgb(15 23 42 / 18%);
  font-size: 11.5px;
  font-weight: 450;
  line-height: 1.5;
  white-space: normal;
  pointer-events: none;
}

.instant-tip-fade-enter-active,
.instant-tip-fade-leave-active {
  transition: opacity 0.09s ease, transform 0.09s ease;
}

.instant-tip-fade-enter-from,
.instant-tip-fade-leave-to {
  opacity: 0;
  transform: translateY(3px);
}

@media (prefers-reduced-motion: reduce) {
  .instant-tip-fade-enter-active,
  .instant-tip-fade-leave-active {
    transition-duration: 0.01ms;
  }
}
</style>
