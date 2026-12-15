<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useAttrs, watch } from 'vue'
import {
  Check,
  ChevronDown,
  Loader2,
  Palette,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from 'lucide-vue-next'
import AppButton from './AppButton.vue'
import AppModalDialog from './AppModalDialog.vue'
import AppSearchInput from './AppSearchInput.vue'
import { api } from '@/api'

function mediaUrl(path: string | null | undefined): string {
  if (!path) return ''
  if (!path.startsWith('/media')) return path
  const base = ((import.meta.env.VITE_API_BASE ?? '') as string).replace(/\/+$/, '')
  return base ? `${base}${path}` : path
}

function persistedMediaRef(uploaded: { key?: string; url?: string; filename: string }): string {
  return uploaded.key || uploaded.url || `/media/${uploaded.filename}`
}
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { normalizeVisualStyles } from '@/shared/visualStylesCatalog'
import type { CustomVisualStylePayload, VisualStyleCategory, VisualStyleItem } from '@/types'

type FilterTab = 'all' | 'realistic' | '3d' | '2d' | 'custom'

const props = withDefaults(defineProps<{
  modelValue: string
  styles: VisualStyleItem[]
  ariaLabel?: string
  disabled?: boolean
  density?: 'default' | 'compact'
  align?: 'start' | 'end'
  allowAuto?: boolean
  canManageCustom?: boolean
}>(), {
  ariaLabel: '',
  disabled: false,
  density: 'default',
  align: 'end',
  allowAuto: false,
  canManageCustom: true,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  'stylesChange': [styles: VisualStyleItem[]]
}>()

const attrs = useAttrs()
const effectiveAriaLabel = computed(() => (
  props.ariaLabel || (typeof attrs['aria-label'] === 'string' ? attrs['aria-label'] : tr('视觉风格'))
))

const rootEl = ref<HTMLElement | null>(null)
const panelEl = ref<HTMLElement | null>(null)
const open = ref(false)
const activeTab = ref<FilterTab>('all')
const searchQuery = ref('')
const panelTheme = ref<Record<string, string>>({})
const panelPos = ref({ top: 0, left: 0, width: 696, opensUp: false })

// Hover preview state (floating 3-image sample preview above card)
const hoveredStyle = ref<VisualStyleItem | null>(null)
const previewPos = ref({ top: 0, left: 0, placement: 'top' as 'top' | 'bottom' })
const failedImages = ref<Set<string>>(new Set())

// Custom style CRUD dialog state
const customModalOpen = ref(false)
const editingCustomId = ref<number | null>(null)
const customForm = ref({
  name: '',
  imagePrompt: '',
  videoPrompt: '',
  sampleSlots: ['', '', ''] as [string, string, string],
})
const slotUploading = ref<[boolean, boolean, boolean]>([false, false, false])
const slotDragging = ref<[boolean, boolean, boolean]>([false, false, false])
const customFormError = ref('')
const savingCustom = ref(false)
const anySlotUploading = computed(() => slotUploading.value.some(Boolean))
const SAMPLE_SLOT_META = computed(() => [
  { index: 0 as const, label: tr('角色 / 封面'), ratio: '1:1' },
  { index: 1 as const, label: tr('场景示例'), ratio: '16:9' },
  { index: 2 as const, label: tr('道具示例'), ratio: '1:1' },
])

// Custom style delete confirmation dialog state
const deletingTarget = ref<VisualStyleItem | null>(null)
const deletingBusy = ref(false)

const normalizedStyles = computed<VisualStyleItem[]>(() => normalizeVisualStyles(props.styles))

const autoOption = computed<VisualStyleItem | null>(() => {
  const fromList = normalizedStyles.value.find(item => item.key === 'auto')
  if (fromList) return fromList
  if (!props.allowAuto) return null
  return {
    key: 'auto',
    label: tr('AI 识别风格'),
    category: 'auto',
    source: 'system',
    thumbnail_url: '',
    feature_image_urls: [],
  }
})

const catalogStyles = computed<VisualStyleItem[]>(() => (
  normalizedStyles.value.filter(item => item.key !== 'auto')
))

const categoryCounts = computed(() => {
  const counts = { all: 0, realistic: 0, '3d': 0, '2d': 0, custom: 0 }
  for (const item of catalogStyles.value) {
    counts.all += 1
    const cat = (item.category || 'realistic') as Exclude<VisualStyleCategory, 'auto'>
    if (cat in counts) counts[cat] += 1
  }
  return counts
})

const filterTabs = computed<Array<{ key: FilterTab; label: string; count: number }>>(() => [
  { key: 'all', label: tr('全部'), count: categoryCounts.value.all },
  { key: 'realistic', label: tr('真人'), count: categoryCounts.value.realistic },
  { key: '3d', label: '3D', count: categoryCounts.value['3d'] },
  { key: '2d', label: '2D', count: categoryCounts.value['2d'] },
  { key: 'custom', label: tr('自定义'), count: categoryCounts.value.custom },
])

const filteredStyles = computed<VisualStyleItem[]>(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  return catalogStyles.value.filter(item => {
    if (activeTab.value !== 'all' && (item.category || 'realistic') !== activeTab.value) {
      return false
    }
    if (!keyword) return true
    const haystack = `${item.label} ${tr(item.label)} ${item.image_prompt_preview || ''}`.toLowerCase()
    return haystack.includes(keyword)
  })
})

const selectedItem = computed<VisualStyleItem | null>(() => {
  if (props.modelValue === 'auto' && autoOption.value) return autoOption.value
  if (props.modelValue === 'custom') {
    return {
      key: 'custom',
      label: tr('自定义风格'),
      category: 'custom',
      source: 'custom',
      thumbnail_url: '',
      feature_image_urls: [],
    }
  }
  return catalogStyles.value.find(item => item.key === props.modelValue)
    ?? autoOption.value
    ?? catalogStyles.value[0]
    ?? null
})

function hasValidThumb(url: string | undefined): boolean {
  return Boolean(url && !failedImages.value.has(url))
}

function markImageFailed(url: string | undefined) {
  if (!url) return
  const next = new Set(failedImages.value)
  next.add(url)
  failedImages.value = next
}

function captureThemeVars() {
  if (!rootEl.value || typeof window === 'undefined') return
  const computedStyle = window.getComputedStyle(rootEl.value)
  const keys = [
    '--app-surface',
    '--app-surface-raised',
    '--app-surface-muted',
    '--app-surface-hover',
    '--app-border',
    '--app-border-strong',
    '--app-text',
    '--app-text-secondary',
    '--app-text-muted',
    '--app-accent',
    '--app-accent-soft',
    '--app-shadow',
    '--creation-danger',
  ]
  const vars: Record<string, string> = {}
  for (const key of keys) {
    const val = computedStyle.getPropertyValue(key).trim()
    if (val) vars[key] = val
  }
  panelTheme.value = vars
}

function updatePanelPosition() {
  if (!rootEl.value || typeof window === 'undefined') return
  const rect = rootEl.value.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const margin = 12
  const width = Math.min(704, Math.max(300, vw - margin * 2))
  const estimatedHeight = panelEl.value?.offsetHeight || 476

  let left = props.align === 'end' ? rect.right - width : rect.left
  if (left + width > vw - margin) left = vw - margin - width
  if (left < margin) left = margin

  const spaceBelow = vh - rect.bottom - margin
  const spaceAbove = rect.top - margin
  const opensUp = spaceBelow < Math.min(360, estimatedHeight) && spaceAbove > spaceBelow
  let top = opensUp ? rect.top - estimatedHeight - 8 : rect.bottom + 8
  if (top < margin) top = margin
  if (top + estimatedHeight > vh - margin) {
    top = Math.max(margin, vh - margin - estimatedHeight)
  }

  panelPos.value = { top, left, width, opensUp }
}

async function togglePanel() {
  if (props.disabled) return
  open.value = !open.value
  hoveredStyle.value = null
  if (!open.value) return
  searchQuery.value = ''
  captureThemeVars()
  updatePanelPosition()
  await nextTick()
  updatePanelPosition()
}

function closePanel() {
  open.value = false
  hoveredStyle.value = null
}

function selectValue(key: string) {
  emit('update:modelValue', key)
  closePanel()
}

function showHoverPreview(item: VisualStyleItem, event: MouseEvent | FocusEvent) {
  const hasSamples = Boolean(item.feature_image_urls?.length)
  const hasPrompt = Boolean(item.image_prompt_preview?.trim())
  if (!hasSamples && !hasPrompt) {
    hoveredStyle.value = null
    return
  }
  const target = event.currentTarget as HTMLElement | null
  if (!target || typeof window === 'undefined') return
  const rect = target.getBoundingClientRect()
  const vw = window.innerWidth
  const margin = 12
  const previewWidth = hasSamples ? Math.min(484, vw - margin * 2) : Math.min(320, vw - margin * 2)
  const previewHeight = hasSamples ? 142 : 116

  let left = rect.left + rect.width / 2 - previewWidth / 2
  if (left < margin) left = margin
  if (left + previewWidth > vw - margin) left = vw - margin - previewWidth

  const fitsAbove = rect.top - previewHeight - 12 >= margin
  const top = fitsAbove ? rect.top - previewHeight - 10 : rect.bottom + 10
  hoveredStyle.value = item
  previewPos.value = { top, left, placement: fitsAbove ? 'top' : 'bottom' }
}

function clearHoverPreview() {
  hoveredStyle.value = null
}

function openCreateCustomDialog() {
  hoveredStyle.value = null
  editingCustomId.value = null
  customForm.value = {
    name: '',
    imagePrompt: '',
    videoPrompt: '',
    sampleSlots: ['', '', ''],
  }
  slotUploading.value = [false, false, false]
  slotDragging.value = [false, false, false]
  customFormError.value = ''
  customModalOpen.value = true
}

function openEditCustomDialog(item: VisualStyleItem) {
  hoveredStyle.value = null
  if (!item.id) return
  editingCustomId.value = item.id
  const existing = item.feature_image_urls?.length
    ? item.feature_image_urls
    : (item.thumbnail_url ? [item.thumbnail_url] : [])
  customForm.value = {
    name: item.label,
    imagePrompt: item.image_prompt_preview || '',
    videoPrompt:
      item.video_prompt_preview && item.video_prompt_preview !== item.image_prompt_preview
        ? item.video_prompt_preview
        : '',
    sampleSlots: [existing[0] || '', existing[1] || '', existing[2] || ''],
  }
  slotUploading.value = [false, false, false]
  slotDragging.value = [false, false, false]
  customFormError.value = ''
  customModalOpen.value = true
}

const ACCEPTED_IMAGE_RE = /\.(png|jpe?g|webp)$/i
const MAX_SAMPLE_IMAGE_BYTES = 20 * 1024 * 1024

async function uploadSampleFiles(startSlot: 0 | 1 | 2, files: File[]) {
  if (!files.length || savingCustom.value) return
  customFormError.value = ''
  const validFiles: File[] = []
  for (const file of files) {
    const isImage = file.type.startsWith('image/') || ACCEPTED_IMAGE_RE.test(file.name)
    if (!isImage) {
      customFormError.value = tr('示例图片仅支持 PNG、JPG 或 WebP 格式')
      return
    }
    if (file.size > MAX_SAMPLE_IMAGE_BYTES) {
      customFormError.value = tr('单张示例图片不能超过 20MB')
      return
    }
    validFiles.push(file)
  }

  // Assign first file to target slot, and extra files (if multi-selected) to remaining slots
  const assignments: Array<{ slot: 0 | 1 | 2; file: File }> = []
  const candidateSlots: Array<0 | 1 | 2> = [startSlot]
  for (const idx of [0, 1, 2] as const) {
    if (idx !== startSlot && !customForm.value.sampleSlots[idx]) candidateSlots.push(idx)
  }
  for (const idx of [0, 1, 2] as const) {
    if (!candidateSlots.includes(idx)) candidateSlots.push(idx)
  }
  validFiles.slice(0, 3).forEach((file, i) => {
    const target = candidateSlots[i]
    if (target !== undefined) assignments.push({ slot: target, file })
  })

  await Promise.all(assignments.map(async ({ slot, file }) => {
    slotUploading.value[slot] = true
    try {
      const uploaded = await api.upload(file)
      customForm.value.sampleSlots[slot] = persistedMediaRef(uploaded)
    } catch (error) {
      const msg = (error as Error).message || tr('示例图片上传失败')
      customFormError.value = msg
      notice.error(msg)
    } finally {
      slotUploading.value[slot] = false
    }
  }))
}

function onSlotFileChange(slot: 0 | 1 | 2, event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (files.length) void uploadSampleFiles(slot, files)
}

function onSlotDrop(slot: 0 | 1 | 2, event: DragEvent) {
  event.preventDefault()
  slotDragging.value[slot] = false
  if (savingCustom.value || slotUploading.value[slot]) return
  const files = Array.from(event.dataTransfer?.files || [])
  if (files.length) void uploadSampleFiles(slot, files)
}

function removeSampleSlot(slot: 0 | 1 | 2) {
  customForm.value.sampleSlots[slot] = ''
}

async function submitCustomStyle() {
  if (savingCustom.value || anySlotUploading.value) return
  const name = customForm.value.name.trim()
  const imagePrompt = customForm.value.imagePrompt.trim()
  if (!name) {
    customFormError.value = tr('请填写自定义风格名称')
    return
  }
  if (!imagePrompt) {
    customFormError.value = tr('请填写画面风格提示词')
    return
  }
  const sampleUrls = customForm.value.sampleSlots.map(s => s.trim()).filter(Boolean)
  const payload: CustomVisualStylePayload = {
    name,
    image_prompt: imagePrompt,
    video_prompt: customForm.value.videoPrompt.trim(),
    cover_url: sampleUrls[0] || '',
    feature_image_urls: sampleUrls,
  }
  savingCustom.value = true
  customFormError.value = ''
  try {
    if (editingCustomId.value !== null) {
      const res = await api.updateCustomVisualStyle(editingCustomId.value, payload)
      const updated = normalizedStyles.value.map(item => (
        item.id === editingCustomId.value || item.key === res.data.key ? res.data : item
      ))
      emit('stylesChange', updated)
      notice.success(tr('自定义风格已更新'))
      customModalOpen.value = false
    } else {
      const res = await api.createCustomVisualStyle(payload)
      const nextList = [...normalizedStyles.value, res.data]
      emit('stylesChange', nextList)
      emit('update:modelValue', res.data.key)
      notice.success(tr('自定义风格已保存到风格库'))
      customModalOpen.value = false
      closePanel()
    }
  } catch (error) {
    const msg = (error as Error).message || tr('保存自定义风格失败')
    customFormError.value = msg
    notice.error(msg)
  } finally {
    savingCustom.value = false
  }
}

function requestDeleteCustom(item: VisualStyleItem) {
  hoveredStyle.value = null
  deletingTarget.value = item
}

async function confirmDeleteCustom() {
  const target = deletingTarget.value
  if (!target?.id || deletingBusy.value) return
  deletingBusy.value = true
  try {
    await api.deleteCustomVisualStyle(target.id)
    const remaining = normalizedStyles.value.filter(item => item.key !== target.key)
    emit('stylesChange', remaining)
    if (props.modelValue === target.key) {
      const fallback = autoOption.value?.key ?? remaining[0]?.key ?? 'custom'
      emit('update:modelValue', fallback)
    }
    notice.success(tr('已删除自定义风格'))
    deletingTarget.value = null
  } catch (error) {
    notice.error((error as Error).message || tr('删除自定义风格失败'))
  } finally {
    deletingBusy.value = false
  }
}

function onDocumentPointerDown(event: PointerEvent) {
  if (!open.value || customModalOpen.value || deletingTarget.value) return
  const target = event.target as Node | null
  if (!target) return
  if (rootEl.value?.contains(target) || panelEl.value?.contains(target)) return
  closePanel()
}

function onWindowKeydown(event: KeyboardEvent) {
  if (!open.value || customModalOpen.value || deletingTarget.value) return
  if (event.key === 'Escape') {
    event.stopPropagation()
    closePanel()
    rootEl.value?.querySelector('button')?.focus()
  }
}

function onViewportChange() {
  if (!open.value) return
  hoveredStyle.value = null
  updatePanelPosition()
}

watch(open, isOpen => {
  if (typeof window === 'undefined') return
  if (isOpen) {
    document.addEventListener('pointerdown', onDocumentPointerDown)
    window.addEventListener('keydown', onWindowKeydown)
    window.addEventListener('resize', onViewportChange)
    window.addEventListener('scroll', onViewportChange, true)
  } else {
    document.removeEventListener('pointerdown', onDocumentPointerDown)
    window.removeEventListener('keydown', onWindowKeydown)
    window.removeEventListener('resize', onViewportChange)
    window.removeEventListener('scroll', onViewportChange, true)
  }
})

onBeforeUnmount(() => {
  if (typeof window === 'undefined') return
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  window.removeEventListener('keydown', onWindowKeydown)
  window.removeEventListener('resize', onViewportChange)
  window.removeEventListener('scroll', onViewportChange, true)
})
</script>

<template>
  <div ref="rootEl" class="visual-style-picker" :class="[`is-${density}`, { 'is-open': open, 'is-disabled': disabled }]">
    <button
      type="button"
      class="visual-style-trigger"
      :aria-label="effectiveAriaLabel"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :disabled="disabled"
      data-test="visual-style-trigger"
      @click="togglePanel"
    >
      <span class="visual-style-trigger__thumb" aria-hidden="true">
        <img
          v-if="hasValidThumb(selectedItem?.thumbnail_url)"
          :src="mediaUrl(selectedItem?.thumbnail_url)"
          alt=""
          @error="markImageFailed(selectedItem?.thumbnail_url)"
        />
        <Palette v-else-if="selectedItem?.category === 'custom'" :size="14" />
        <Sparkles v-else :size="14" />
      </span>
      <span class="visual-style-trigger__label">
        {{ selectedItem ? tr(selectedItem.label) : tr('选择风格') }}
      </span>
      <ChevronDown class="visual-style-trigger__chevron" :size="14" aria-hidden="true" />
    </button>

    <Teleport to="body">
      <div
        v-if="open && !customModalOpen && !deletingTarget"
        ref="panelEl"
        class="style-library-popover"
        :style="{
          top: `${panelPos.top}px`,
          left: `${panelPos.left}px`,
          width: `${panelPos.width}px`,
          ...panelTheme,
        }"
        role="dialog"
        :aria-label="tr('风格库')"
        data-test="style-library-popover"
      >
        <header class="style-library-header">
          <div class="style-library-header__top">
            <div class="style-library-title-group">
              <h3>{{ tr('风格库') }}</h3>
              <button
                v-if="autoOption"
                type="button"
                role="option"
                class="style-auto-chip"
                :class="{ 'is-selected': modelValue === 'auto' }"
                :aria-selected="modelValue === 'auto'"
                data-test="style-option-auto"
                @click="selectValue('auto')"
              >
                <Sparkles :size="13" aria-hidden="true" />
                <span>{{ tr(autoOption.label) }}</span>
              </button>
            </div>
            <AppButton
              v-if="canManageCustom"
              variant="secondary"
              size="xs"
              type="button"
              data-test="open-create-custom-style"
              @click="openCreateCustomDialog"
            >
              <Plus :size="13" />
              {{ tr('新建自定义风格') }}
            </AppButton>
          </div>

          <div class="style-library-toolbar">
            <div class="style-category-tabs" role="tablist" :aria-label="tr('风格分类')">
              <button
                v-for="tab in filterTabs"
                :key="tab.key"
                type="button"
                role="tab"
                class="style-category-tab"
                :class="{ 'is-active': activeTab === tab.key }"
                :aria-selected="activeTab === tab.key"
                :data-test="`style-tab-${tab.key}`"
                @click="activeTab = tab.key; clearHoverPreview()"
              >
                <span>{{ tab.label }}</span>
                <small>{{ tab.count }}</small>
              </button>
            </div>

            <AppSearchInput
              v-model="searchQuery"
              density="compact"
              class="style-library-search"
              :placeholder="tr('搜索风格')"
              :aria-label="tr('搜索风格')"
            />
          </div>
        </header>

        <div
          class="style-library-grid"
          role="listbox"
          :aria-label="tr('视觉风格列表')"
          @scroll="clearHoverPreview"
        >
          <!-- Builtin & Team Saved Custom Style Cards -->
          <div
            v-for="item in filteredStyles"
            :key="item.key"
            class="style-card-cell"
            @mouseenter="showHoverPreview(item, $event)"
            @mouseleave="clearHoverPreview"
          >
            <button
              type="button"
              role="option"
              class="style-card"
              :class="{
                'is-selected': modelValue === item.key,
                'is-custom-saved': item.source === 'custom',
              }"
              :aria-selected="modelValue === item.key"
              :data-test="`style-card-${item.key}`"
              @click="selectValue(item.key)"
              @focus="showHoverPreview(item, $event)"
              @blur="clearHoverPreview"
            >
              <img
                v-if="hasValidThumb(item.thumbnail_url)"
                class="style-card__cover"
                :src="mediaUrl(item.thumbnail_url)"
                :alt="tr(item.label)"
                loading="lazy"
                @error="markImageFailed(item.thumbnail_url)"
              />
              <span v-else class="style-card__custom-art" aria-hidden="true">
                <Palette :size="18" />
                <small>{{ (item.image_prompt_preview || '').slice(0, 32) }}</small>
              </span>

              <span v-if="modelValue === item.key" class="style-card__check" aria-hidden="true">
                <Check :size="12" :stroke-width="3" />
              </span>

              <span class="style-card__caption">{{ tr(item.label) }}</span>
            </button>

            <div
              v-if="item.source === 'custom' && canManageCustom && item.id"
              class="style-card__actions"
            >
              <button
                type="button"
                class="style-card__action-btn"
                :title="tr('编辑自定义风格')"
                :aria-label="tr('编辑自定义风格')"
                :data-test="`edit-custom-style-${item.id}`"
                @click.stop="openEditCustomDialog(item)"
              >
                <Pencil :size="12" />
              </button>
              <button
                type="button"
                class="style-card__action-btn is-danger"
                :title="tr('删除自定义风格')"
                :aria-label="tr('删除自定义风格')"
                :data-test="`delete-custom-style-${item.id}`"
                @click.stop="requestDeleteCustom(item)"
              >
                <Trash2 :size="12" />
              </button>
            </div>
          </div>

          <!-- Empty State -->
          <div
            v-if="!filteredStyles.length"
            class="style-library-empty"
            data-test="style-library-empty"
          >
            <p>{{ searchQuery.trim() ? tr('未找到匹配的视觉风格') : tr('当前分类下暂无自定义风格') }}</p>
            <AppButton
              v-if="activeTab === 'custom' && canManageCustom && !searchQuery.trim()"
              variant="secondary"
              size="xs"
              type="button"
              @click="openCreateCustomDialog"
            >
              <Plus :size="13" />
              {{ tr('创建第一个自定义风格') }}
            </AppButton>
          </div>
        </div>
      </div>

      <!-- Floating 3-Image Hover Preview Card -->
      <div
        v-if="open && !customModalOpen && !deletingTarget && hoveredStyle"
        class="style-hover-preview"
        :class="`is-${previewPos.placement}`"
        :style="{
          top: `${previewPos.top}px`,
          left: `${previewPos.left}px`,
          ...panelTheme,
        }"
        aria-hidden="true"
        data-test="style-hover-preview"
      >
        <div
          v-if="hoveredStyle.feature_image_urls && hoveredStyle.feature_image_urls.length"
          class="style-hover-preview__trio"
        >
          <figure
            v-for="(imgUrl, idx) in hoveredStyle.feature_image_urls.slice(0, 3)"
            :key="`${hoveredStyle.key}-${idx}`"
            class="style-hover-preview__frame"
            :class="{ 'is-wide': idx === 1 && hoveredStyle.feature_image_urls.length >= 3 }"
          >
            <img :src="mediaUrl(imgUrl)" alt="" />
          </figure>
        </div>
        <div v-else class="style-hover-preview__prompt">
          <strong>{{ tr(hoveredStyle.label) }}</strong>
          <p>{{ hoveredStyle.image_prompt_preview }}</p>
        </div>
      </div>
    </Teleport>

    <!-- Create / Edit Reusable Team Custom Style Modal -->
    <AppModalDialog
      :open="customModalOpen"
      :title="editingCustomId !== null ? tr('编辑自定义风格') : tr('新建可复用自定义风格')"
      :subtitle="tr('保存后归入团队「自定义」风格分类，可在创建短剧、重制工坊与项目设置中直接复用。')"
      :icon="Palette"
      width="md"
      as-form
      teleport
      :busy="savingCustom"
      @close="customModalOpen = false"
      @submit="submitCustomStyle"
    >
      <label class="app-modal-field">
        <span>{{ tr('风格名称') }}</span>
        <input
          v-model="customForm.name"
          type="text"
          maxlength="64"
          :disabled="savingCustom"
          :placeholder="tr('例如：暗黑水墨武侠 / 胶片港风霓虹')"
          data-test="custom-style-name-input"
        />
      </label>

      <label class="app-modal-field">
        <span>{{ tr('画面风格提示词（生图）') }}</span>
        <textarea
          v-model="customForm.imagePrompt"
          rows="4"
          maxlength="2000"
          :disabled="savingCustom"
          :placeholder="tr('描述画面材质、色彩倾向、人物造型比例、布光与镜头景深质感……')"
          data-test="custom-style-image-prompt"
        />
        <p class="app-modal-hint">{{ customForm.imagePrompt.length }} / 2000</p>
      </label>

      <label class="app-modal-field">
        <span>{{ tr('视频动态提示词（选填，留空自动复用画面提示词）') }}</span>
        <textarea
          v-model="customForm.videoPrompt"
          rows="3"
          maxlength="2000"
          :disabled="savingCustom"
          :placeholder="tr('描述人物动作物理规律、摄影机运镜习惯与动态光影稳定性……')"
          data-test="custom-style-video-prompt"
        />
      </label>

      <div class="app-modal-field">
        <span>{{ tr('示例图片（选填，最多 3 张，首张兼作卡片封面）') }}</span>
        <div class="custom-sample-grid" data-test="custom-style-sample-uploader">
          <label
            v-for="slot in SAMPLE_SLOT_META"
            :key="slot.index"
            class="custom-sample-slot"
            :class="{
              'is-wide': slot.index === 1,
              'has-image': Boolean(customForm.sampleSlots[slot.index]),
              'is-dragging': slotDragging[slot.index],
              'is-uploading': slotUploading[slot.index],
            }"
            :data-test="`custom-sample-slot-${slot.index}`"
            @dragover.prevent="!savingCustom && (slotDragging[slot.index] = true)"
            @dragenter.prevent="!savingCustom && (slotDragging[slot.index] = true)"
            @dragleave.prevent="slotDragging[slot.index] = false"
            @drop="onSlotDrop(slot.index, $event)"
          >
            <input
              type="file"
              class="custom-sample-slot__input"
              accept="image/png,image/jpeg,image/webp"
              multiple
              :disabled="savingCustom || slotUploading[slot.index]"
              :aria-label="slot.label"
              :data-test="`custom-sample-input-${slot.index}`"
              @change="onSlotFileChange(slot.index, $event)"
            />

            <template v-if="slotUploading[slot.index]">
              <Loader2 :size="18" class="custom-sample-slot__spinner" aria-hidden="true" />
              <small>{{ tr('上传中…') }}</small>
            </template>

            <template v-else-if="customForm.sampleSlots[slot.index]">
              <img
                class="custom-sample-slot__preview"
                :src="mediaUrl(customForm.sampleSlots[slot.index])"
                :alt="slot.label"
              />
              <span class="custom-sample-slot__badge">{{ slot.label }}</span>
              <button
                type="button"
                class="custom-sample-slot__remove"
                :title="tr('移除图片')"
                :aria-label="tr('移除图片')"
                :data-test="`remove-custom-sample-${slot.index}`"
                @click.stop.prevent="removeSampleSlot(slot.index)"
              >
                <X :size="12" />
              </button>
            </template>

            <template v-else>
              <span class="custom-sample-slot__icon" aria-hidden="true">
                <UploadCloud :size="17" />
              </span>
              <strong>{{ slot.label }}</strong>
              <small>{{ slot.ratio }} · {{ tr('点击或拖拽上传') }}</small>
            </template>
          </label>
        </div>
      </div>

      <p v-if="customFormError" class="style-modal-error" role="alert">{{ customFormError }}</p>

      <template #footer>
        <AppButton variant="ghost" size="sm" type="button" :disabled="savingCustom || anySlotUploading" @click="customModalOpen = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton variant="primary" size="sm" type="submit" :disabled="anySlotUploading" :loading="savingCustom" data-test="submit-custom-style">
          {{ editingCustomId !== null ? tr('保存修改') : tr('保存并选用') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- Delete Confirmation Modal -->
    <AppModalDialog
      :open="Boolean(deletingTarget)"
      :title="tr('删除自定义风格')"
      :subtitle="tr('删除后，已使用该风格的历史项目会自动保留其完整提示词快照，不受影响。')"
      tone="danger"
      width="sm"
      teleport
      :busy="deletingBusy"
      @close="deletingTarget = null"
    >
      <p class="style-delete-copy">
        {{ tr('确定要从风格库移除「{p0}」吗？', { p0: deletingTarget?.label || '' }) }}
      </p>
      <template #footer>
        <AppButton variant="ghost" size="sm" type="button" :disabled="deletingBusy" @click="deletingTarget = null">
          {{ tr('取消') }}
        </AppButton>
        <AppButton
          variant="danger"
          size="sm"
          type="button"
          :loading="deletingBusy"
          data-test="confirm-delete-custom-style"
          @click="confirmDeleteCustom"
        >
          {{ tr('确认删除') }}
        </AppButton>
      </template>
    </AppModalDialog>
  </div>
</template>

<style scoped>
.visual-style-picker {
  position: relative;
  display: inline-flex;
  min-width: 148px;
}

.visual-style-picker.is-compact {
  min-width: 132px;
}

.visual-style-trigger {
  display: inline-flex;
  width: 100%;
  height: 36px;
  align-items: center;
  gap: 8px;
  padding: 0 10px 0 7px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  color: var(--app-text);
  background: var(--app-surface);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  cursor: pointer;
  box-sizing: border-box;
  transition: border-color 150ms ease, box-shadow 150ms ease, background-color 150ms ease;
}

.visual-style-picker.is-compact .visual-style-trigger {
  height: 30px;
  padding: 0 8px 0 6px;
  border-radius: 8px;
  font-size: 12px;
}

.visual-style-trigger:hover:not(:disabled) {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover, var(--app-surface));
}

.visual-style-picker.is-open .visual-style-trigger,
.visual-style-trigger:focus-visible {
  outline: none;
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 16%, transparent);
}

.visual-style-trigger:disabled {
  opacity: 0.58;
  cursor: not-allowed;
}

.visual-style-trigger__thumb {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  overflow: hidden;
  border-radius: 6px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.visual-style-picker.is-compact .visual-style-trigger__thumb {
  width: 19px;
  height: 19px;
  border-radius: 5px;
}

.visual-style-trigger__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.visual-style-trigger__label {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.visual-style-trigger__chevron {
  flex: 0 0 auto;
  color: var(--app-text-muted);
  transition: transform 160ms ease;
}

.visual-style-picker.is-open .visual-style-trigger__chevron {
  transform: rotate(180deg);
}

.style-library-popover {
  position: fixed;
  z-index: 950;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px 20px;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 22px 60px rgb(15 23 42 / 22%);
  box-sizing: border-box;
  animation: style-popover-in 150ms cubic-bezier(0.16, 1, 0.3, 1);
}

.style-library-header {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.style-library-header__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.style-library-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
}

.style-library-header h3 {
  margin: 0;
  color: var(--app-text);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.3;
}

.style-auto-chip {
  display: inline-flex;
  height: 26px;
  align-items: center;
  gap: 5px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 140ms ease, background-color 140ms ease, color 140ms ease;
}

.style-auto-chip:hover {
  border-color: var(--app-accent);
  color: var(--app-accent);
}

.style-auto-chip.is-selected {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.style-library-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.style-category-tabs {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 10px;
  background: var(--app-surface-muted);
}

.style-category-tab {
  display: inline-flex;
  height: 28px;
  align-items: center;
  gap: 5px;
  padding: 0 12px;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease, box-shadow 140ms ease;
}

.style-category-tab small {
  color: var(--app-text-muted);
  font-size: 11px;
  font-weight: 500;
}

.style-category-tab:hover {
  color: var(--app-text);
}

.style-category-tab.is-active {
  color: var(--app-text);
  background: var(--app-surface);
  font-weight: 650;
  box-shadow: 0 1px 3px rgb(15 23 42 / 10%);
}

.style-category-tab.is-active small {
  color: var(--app-accent);
  font-weight: 650;
}

.style-category-tab:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.style-library-search {
  flex: 0 1 196px;
  width: 196px;
}

.style-library-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  max-height: min(376px, 54vh);
  padding: 2px;
  overflow-y: auto;
}

.style-card-cell {
  position: relative;
}

.style-card {
  position: relative;
  display: flex;
  width: 100%;
  aspect-ratio: 1 / 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 2px solid transparent;
  border-radius: 14px;
  overflow: hidden;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  cursor: pointer;
  transition: transform 150ms ease, border-color 150ms ease, box-shadow 150ms ease;
}

.style-card:hover {
  transform: translateY(-1px);
  box-shadow: 0 8px 20px rgb(15 23 42 / 14%);
}

.style-card:focus-visible {
  outline: none;
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 20%, transparent);
}

.style-card.is-selected {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent) 22%, transparent);
}

.style-card--custom-entry {
  gap: 8px;
  border: 1px dashed var(--app-border-strong, var(--app-border));
  color: var(--app-text-secondary);
  background: color-mix(in srgb, var(--app-surface-muted) 72%, var(--app-surface));
}

.style-card--custom-entry:hover {
  border-style: solid;
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.style-card--custom-entry.is-selected {
  border-style: solid;
  border-width: 2px;
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.style-card__custom-icon {
  display: grid;
  place-items: center;
}

.style-card__custom-title {
  font-size: 12.5px;
  font-weight: 600;
}

.style-card__cover {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.style-card__custom-art {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 12px 10px 30px;
  box-sizing: border-box;
  color: var(--app-accent);
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--app-accent) 16%, var(--app-surface)) 0%,
    var(--app-surface-muted) 100%
  );
}

.style-card__custom-art small {
  display: -webkit-box;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 10.5px;
  line-height: 1.35;
  text-align: center;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.style-card__check {
  position: absolute;
  top: 7px;
  right: 7px;
  z-index: 2;
  display: grid;
  width: 20px;
  height: 20px;
  place-items: center;
  border: 1.5px solid #fff;
  border-radius: 999px;
  color: #fff;
  background: var(--app-accent);
  box-shadow: 0 2px 6px rgb(15 23 42 / 28%);
}

.style-card__caption {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  z-index: 1;
  padding: 18px 6px 7px;
  overflow: hidden;
  color: #fff;
  background: linear-gradient(180deg, transparent 0%, rgb(15 23 42 / 64%) 45%, rgb(15 23 42 / 90%) 100%);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.25;
  text-align: center;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.style-card__actions {
  position: absolute;
  top: 6px;
  left: 6px;
  z-index: 3;
  display: flex;
  gap: 4px;
  opacity: 0;
  transition: opacity 140ms ease;
}

.style-card-cell:hover .style-card__actions,
.style-card-cell:focus-within .style-card__actions {
  opacity: 1;
}

.style-card__action-btn {
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: #fff;
  background: rgb(15 23 42 / 68%);
  backdrop-filter: blur(4px);
  cursor: pointer;
  transition: background-color 130ms ease;
}

.style-card__action-btn:hover {
  background: var(--app-accent);
}

.style-card__action-btn.is-danger:hover {
  background: #dc2626;
}

.style-library-empty {
  grid-column: 1 / -1;
  display: flex;
  min-height: 140px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 20px;
  border: 1px dashed var(--app-border);
  border-radius: 14px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 12.5px;
}

.style-library-empty p {
  margin: 0;
}

/* Floating 3-Image Hover Preview */
.style-hover-preview {
  position: fixed;
  z-index: 980;
  padding: 8px;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 20px 48px rgb(15 23 42 / 26%);
  pointer-events: none;
  animation: style-preview-fade 120ms ease;
}

.style-hover-preview__trio {
  display: flex;
  align-items: center;
  gap: 7px;
}

.style-hover-preview__frame {
  width: 118px;
  height: 118px;
  margin: 0;
  flex: 0 0 auto;
  overflow: hidden;
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.style-hover-preview__frame.is-wide {
  width: 210px;
}

.style-hover-preview__frame img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.style-hover-preview__prompt {
  max-width: 300px;
  padding: 4px 6px;
}

.style-hover-preview__prompt strong {
  display: block;
  margin-bottom: 4px;
  color: var(--app-text);
  font-size: 12.5px;
}

.style-hover-preview__prompt p {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
}

.style-modal-error {
  margin: 0;
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--creation-danger, #dc2626) 35%, var(--app-border));
  border-radius: 9px;
  color: var(--creation-danger, #dc2626);
  background: color-mix(in srgb, var(--creation-danger, #dc2626) 8%, var(--app-surface));
  font-size: 12.5px;
}

.custom-sample-grid {
  display: grid;
  grid-template-columns: 1fr 1.45fr 1fr;
  gap: 10px;
}

.custom-sample-slot {
  position: relative;
  display: flex;
  height: 98px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 8px;
  border: 1.5px dashed var(--app-border-strong, var(--app-border));
  border-radius: 11px;
  overflow: hidden;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  text-align: center;
  cursor: pointer;
  box-sizing: border-box;
  transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease;
}

.custom-sample-slot:hover {
  border-color: var(--app-accent);
  background: color-mix(in srgb, var(--app-accent) 5%, var(--app-surface-muted));
}

.custom-sample-slot:focus-within,
.custom-sample-slot.is-dragging {
  border-style: solid;
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 14%, transparent);
}

.custom-sample-slot.has-image {
  padding: 0;
  border-style: solid;
  border-color: var(--app-border);
}

.custom-sample-slot__input {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
  opacity: 0;
}

.custom-sample-slot__icon {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border-radius: 8px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.custom-sample-slot strong {
  color: var(--app-text);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.25;
}

.custom-sample-slot small {
  color: var(--app-text-muted);
  font-size: 10.5px;
  line-height: 1.25;
}

.custom-sample-slot__preview {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.custom-sample-slot__badge {
  position: absolute;
  bottom: 5px;
  left: 5px;
  padding: 2px 6px;
  border-radius: 5px;
  color: #fff;
  background: rgb(15 23 42 / 72%);
  backdrop-filter: blur(4px);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.3;
}

.custom-sample-slot__remove {
  position: absolute;
  top: 5px;
  right: 5px;
  display: grid;
  width: 21px;
  height: 21px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 999px;
  color: #fff;
  background: rgb(15 23 42 / 72%);
  cursor: pointer;
  transition: background-color 130ms ease;
}

.custom-sample-slot__remove:hover {
  background: #dc2626;
}

.custom-sample-slot__spinner {
  color: var(--app-accent);
  animation: style-slot-spin 0.9s linear infinite;
}

@keyframes style-slot-spin {
  to { transform: rotate(360deg); }
}

.style-delete-copy {
  margin: 0;
  color: var(--app-text);
  font-size: 13px;
  line-height: 1.6;
}

@keyframes style-popover-in {
  from {
    opacity: 0;
    transform: translateY(6px) scale(0.99);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

@keyframes style-preview-fade {
  from { opacity: 0; transform: translateY(3px); }
  to { opacity: 1; transform: translateY(0); }
}

@media (max-width: 680px) {
  .style-library-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .style-library-search {
    flex: 1 1 100%;
    width: 100%;
  }
  .style-hover-preview {
    display: none;
  }
}
</style>
