<script setup lang="ts">
import { Box, Film, Image, StickyNote, Video } from 'lucide-vue-next'
import { ref } from 'vue'
import { tr } from '@/i18n'

defineProps<{ context?: boolean; watermarkEnabled?: boolean; composerEnabled?: boolean }>()
defineEmits<{ select: [action: 'addAsset' | 'addShot' | 'addNote' | 'addWatermark' | 'addComposer'] }>()

const menu = ref<HTMLElement>()
const items = () => Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])
function focusFirst() { items()[0]?.focus({ preventScroll: true }) }

function openAt(event: MouseEvent) {
  const el = menu.value
  if (!el?.showPopover) return
  el.showPopover()
  const gap = 8
  const x = Math.min(event.clientX, window.innerWidth - el.offsetWidth - gap)
  const y = Math.min(event.clientY, window.innerHeight - el.offsetHeight - gap)
  el.style.left = Math.max(gap, x) + 'px'
  el.style.top = Math.max(gap, y) + 'px'
  el.focus({ preventScroll: true })
}

function close() { menu.value?.hidePopover?.() }

function navigate(event: KeyboardEvent) {
  // Keep Space available for native button activation inside the menu.
  if (event.code === 'Space') event.stopPropagation()
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  const buttons = items()
  if (!buttons.length) return
  const current = buttons.findIndex(button => button === document.activeElement)
  let index = event.key === 'ArrowUp' ? (current < 0 ? buttons.length - 1 : current - 1) : current + 1
  if (event.key === 'Home') index = 0
  if (event.key === 'End') index = buttons.length - 1
  event.preventDefault()
  buttons[(index + buttons.length) % buttons.length]?.focus()
}

defineExpose({ openAt, close, focusFirst })
</script>

<template>
  <div ref="menu" class="workbench-add-menu" :class="{ 'workbench-add-menu--context': context }"
    :popover="context ? 'auto' : undefined" tabindex="-1" role="menu" :aria-label="tr('添加节点菜单')" @keydown="navigate">
    <p class="workbench-add-menu__heading">{{ tr('添加节点') }}</p>
    <button type="button" role="menuitem" :aria-label="tr('新增资产')" @click="$emit('select', 'addAsset')">
      <Box :size="18" aria-hidden="true" />
      <span>{{ tr('资产') }}</span>
    </button>
    <button type="button" role="menuitem" :aria-label="tr('新增视频')" @click="$emit('select', 'addShot')">
      <Video :size="18" aria-hidden="true" />
      <span>{{ tr('视频') }}</span>
    </button>
    <button type="button" role="menuitem" :aria-label="tr('新增便签')" @click="$emit('select', 'addNote')">
      <StickyNote :size="18" aria-hidden="true" />
      <span>{{ tr('便签') }}</span>
    </button>
    <button v-if="watermarkEnabled" type="button" role="menuitem" :aria-label="tr('新增水印')" @click="$emit('select', 'addWatermark')">
      <Image :size="18" aria-hidden="true" />
      <span>{{ tr('水印') }}</span>
    </button>
    <button v-if="composerEnabled" type="button" role="menuitem" :aria-label="tr('新增视频合成器')" @click="$emit('select', 'addComposer')">
      <Film :size="18" aria-hidden="true" />
      <span>{{ tr('视频合成器') }}</span>
    </button>
    <slot />
  </div>
</template>
