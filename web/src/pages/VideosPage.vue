<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Box,
  Check,
  Layers,
  Library,
  Map as MapIcon,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  UserRound,
  X,
} from 'lucide-vue-next'
import { api, request } from '@/api'
import { tr } from '@/i18n'
import { useAuthStore } from '@/features/auth/authStore'
import AppButton from '@/components/AppButton.vue'
import AppTabs from '@/components/AppTabs.vue'
import AppSelect, { type AppSelectOption } from '@/components/AppSelect.vue'
import { catalogApi, type CatalogProjectItem } from '@/features/resource-library/catalog'
import { confirmAssetDeletion } from '@/shared/confirmCreativeDeletion'
import { appConfirmState } from '@/shared/confirmDialog'
import { fallbackImage } from '@/shared/mediaFallback'
import { notice } from '@/shared/notice'
import type { Asset, AssetVariant, Chapter, PaginationResponse } from '@/types'

type AssetCategory = 'character' | 'scene' | 'prop'
type AssetStatusFilter = '' | 'with_image' | 'without_image' | 'with_variants'
type AssetSortMode = 'chapter' | 'name' | 'recent'

const PAGE_SIZE = 24
const ASSET_TYPE_BY_CATEGORY: Record<AssetCategory, number> = {
  character: 1,
  scene: 2,
  prop: 3,
}

const auth = useAuthStore()
const projects = ref<CatalogProjectItem[]>([])
const project = ref('')
const onlyProjectsWithAssets = ref(false)
const chapters = ref<Chapter[]>([])
const chaptersLoading = ref(false)
const selectedEpisode = ref('')
const type = ref<AssetCategory>('character')
const search = ref('')
const statusFilter = ref<AssetStatusFilter>('')
const sortMode = ref<AssetSortMode>('chapter')
const allAssets = ref<Asset[]>([])
const activeVariantByAsset = ref<Record<number, number | null>>({})
const publishedAssetIds = ref(new Set<number>())
const previewAsset = ref<Asset | null>(null)
const previewVariantId = ref<number | null>(null)
const page = ref(1)
const loading = ref(false)
const error = ref('')

const batchSelectMode = ref(false)
const batchDeleting = ref(false)
const selectedBatchIds = ref(new Set<number>())
const lastBatchToggledId = ref<number | null>(null)

let sequence = 0
let scope = 0

const editable = computed(() => (
  auth.enabled === false || ['admin', 'creator', 'super'].includes(auth.role || '')
))

const dramaProjects = computed(() => (
  projects.value.filter(row => !(row.author === '片段创作' && !row.asset_count))
))

const hasBothEmptyAndPopulatedProjects = computed(() => (
  dramaProjects.value.some(row => (row.asset_count ?? 0) > 0)
  && dramaProjects.value.some(row => row.asset_count === 0)
))

const visibleProjects = computed(() => {
  if (!onlyProjectsWithAssets.value) return dramaProjects.value
  const nonEmpty = dramaProjects.value.filter(row => (row.asset_count ?? 0) > 0)
  return nonEmpty.length ? nonEmpty : dramaProjects.value
})

const selectedProject = computed(() => (
  projects.value.find(row => String(row.id) === project.value) ?? null
))

const projectOptions = computed<AppSelectOption[]>(() => (
  visibleProjects.value.map((row) => {
    const hasStats = typeof row.asset_count === 'number'
    if (!hasStats) {
      return { value: String(row.id), label: row.name }
    }
    const isRemake = row.workflow_kind === 'remake'
    const epCount = row.chapter_count ?? row.total_chapters ?? 0
    const assetCount = row.asset_count ?? 0
    return {
      value: String(row.id),
      label: row.name,
      groupKey: isRemake ? 'remake' : 'script',
      groupName: isRemake ? tr('拉片重制') : tr('剧本短剧'),
      discountBadge: tr('{p0} 项资产', { p0: assetCount }),
      discountTone: assetCount > 0 ? 'emerald' : 'neutral',
      sublabel: tr('{p0} 集 · 角色 {p1} / 场景 {p2} / 道具 {p3}', {
        p0: epCount,
        p1: row.character_count ?? 0,
        p2: row.scene_count ?? 0,
        p3: row.prop_count ?? 0,
      }),
      searchKeywords: [
        row.aspect_ratio,
        row.resolution,
        isRemake ? '拉片 重制 remake' : '剧本 短剧 script',
      ].filter(Boolean).join(' '),
    }
  })
))

const activeCategoryLabel = computed(() => (
  type.value === 'character' ? tr('角色') : type.value === 'scene' ? tr('场景') : tr('道具')
))

const tabs = computed(() => {
  const current = selectedProject.value
  const formatTab = (base: string, count?: number) => (
    typeof count === 'number' ? `${base} (${count})` : base
  )
  return [
    { value: 'character', label: formatTab(tr('角色'), current?.character_count), icon: UserRound },
    { value: 'scene', label: formatTab(tr('场景'), current?.scene_count), icon: MapIcon },
    { value: 'prop', label: formatTab(tr('道具'), current?.prop_count), icon: Box },
  ]
})

const chapterByNumber = computed(() => {
  const map = new Map<number, Chapter>()
  for (const ch of chapters.value) map.set(ch.number, ch)
  return map
})

const selectedChapter = computed(() => {
  if (!selectedEpisode.value || selectedEpisode.value === 'unassigned') return null
  const id = Number(selectedEpisode.value)
  return chapters.value.find(ch => ch.id === id) ?? null
})

function normalizedSourceChapters(asset: Asset): number[] {
  if (!Array.isArray(asset.source_chapters)) return []
  return [...new Set(asset.source_chapters.filter(num => Number.isInteger(num) && num > 0))].sort((a, b) => a - b)
}

const episodeAssetCounts = computed(() => {
  const counts = new Map<number, number>()
  let unassigned = 0
  for (const asset of allAssets.value) {
    const nums = normalizedSourceChapters(asset)
    if (!nums.length) {
      unassigned += 1
      continue
    }
    let matchedKnown = false
    for (const num of nums) {
      counts.set(num, (counts.get(num) || 0) + 1)
      if (chapterByNumber.value.has(num)) matchedKnown = true
    }
    if (!matchedKnown && chapters.value.length > 0) unassigned += 1
  }
  return { byNumber: counts, unassigned }
})

function formatChapterLabel(ch: Chapter): string {
  const cleaned = (ch.name || '').replace(/^第\s*\d+\s*[集章回][\s·:：-]*/, '').trim()
  return cleaned
    ? tr('第 {p0} 集 · {p1}', { p0: ch.number, p1: cleaned })
    : tr('第 {p0} 集', { p0: ch.number })
}

const episodeOptions = computed<AppSelectOption[]>(() => {
  const opts: AppSelectOption[] = [
    {
      value: '',
      label: chapters.value.length
        ? tr('全部分集（{p0} 集）', { p0: chapters.value.length })
        : tr('全部分集'),
    },
  ]
  for (const ch of chapters.value) {
    const cnt = episodeAssetCounts.value.byNumber.get(ch.number) || 0
    const title = formatChapterLabel(ch)
    opts.push({
      value: String(ch.id),
      label: `${title} (${cnt})`,
      searchKeywords: `${ch.number} 第${ch.number}集 第${ch.number}章 ${ch.name || ''}`,
    })
  }
  if (episodeAssetCounts.value.unassigned > 0) {
    opts.push({
      value: 'unassigned',
      label: `${tr('全局 / 未归属分集')} (${episodeAssetCounts.value.unassigned})`,
    })
  }
  return opts
})

const statusOptions = computed<AppSelectOption[]>(() => [
  { value: '', label: tr('全部状态') },
  { value: 'with_image', label: tr('已生成主图') },
  { value: 'without_image', label: tr('待生成主图') },
  { value: 'with_variants', label: tr('含衍生形态') },
])

const sortOptions = computed<AppSelectOption[]>(() => [
  { value: 'chapter', label: tr('按出场集序') },
  { value: 'name', label: tr('按名称排序') },
  { value: 'recent', label: tr('按最近更新') },
])

const filteredAssets = computed(() => {
  const kw = search.value.trim().toLocaleLowerCase()
  const ep = selectedEpisode.value
  const targetChapter = selectedChapter.value

  const matched = allAssets.value.filter((asset) => {
    const nums = normalizedSourceChapters(asset)
    if (ep === 'unassigned') {
      const hasKnown = nums.some(num => chapterByNumber.value.has(num))
      if (nums.length > 0 && (hasKnown || chapters.value.length === 0)) return false
    } else if (targetChapter) {
      if (!nums.includes(targetChapter.number)) return false
    }

    if (statusFilter.value === 'with_image' && !assetHasAnyImage(asset)) return false
    if (statusFilter.value === 'without_image' && assetHasAnyImage(asset)) return false
    if (statusFilter.value === 'with_variants' && !(asset.variants && asset.variants.length > 0)) return false

    if (kw) {
      const variantText = (asset.variants || [])
        .map(v => `${v.name} ${v.description || ''}`)
        .join(' ')
      const haystack = [
        asset.canonical_name,
        asset.description,
        ...(asset.aliases || []),
        variantText,
      ]
        .filter(Boolean)
        .join(' ')
        .toLocaleLowerCase()
      if (!haystack.includes(kw)) return false
    }
    return true
  })

  return [...matched].sort((a, b) => {
    if (sortMode.value === 'recent') {
      const ta = Date.parse(a.updated_at || a.created_at || '') || 0
      const tb = Date.parse(b.updated_at || b.created_at || '') || 0
      if (tb !== ta) return tb - ta
    } else if (sortMode.value === 'chapter') {
      const ca = normalizedSourceChapters(a)[0] ?? Number.MAX_SAFE_INTEGER
      const cb = normalizedSourceChapters(b)[0] ?? Number.MAX_SAFE_INTEGER
      if (ca !== cb) return ca - cb
    }
    return (a.canonical_name || '').localeCompare(b.canonical_name || '', 'zh-Hans-CN')
  })
})

const hasActiveFilters = computed(() => Boolean(
  selectedEpisode.value || statusFilter.value || search.value.trim(),
))

const imagedAssetCount = computed(() => (
  filteredAssets.value.filter(asset => assetHasAnyImage(asset)).length
))

const totalVariantCount = computed(() => (
  filteredAssets.value.reduce((sum, asset) => sum + (asset.variants?.length || 0), 0)
))

const pages = computed(() => (
  Math.max(1, Math.ceil(filteredAssets.value.length / PAGE_SIZE))
))

const pagedGridAssets = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return filteredAssets.value.slice(start, start + PAGE_SIZE)
})

const displayedSelectableAssets = computed(() => pagedGridAssets.value)

const selectedBatchAssets = computed(() => (
  allAssets.value.filter(item => selectedBatchIds.value.has(item.id))
))

const selectedBatchCount = computed(() => selectedBatchAssets.value.length)

const allDisplayedSelected = computed(() => (
  displayedSelectableAssets.value.length > 0
  && displayedSelectableAssets.value.every(item => selectedBatchIds.value.has(item.id))
))

const projectSettingsHref = computed(() => {
  if (!project.value) return '/projects'
  const query = selectedChapter.value ? `?chapter=${selectedChapter.value.id}` : ''
  return `/create/short-drama/manual/${project.value}${query}`
})

function assetSettingsHref(asset: Asset) {
  const firstNum = normalizedSourceChapters(asset)[0]
  const chapterId = selectedChapter.value?.id
    ?? (firstNum ? chapterByNumber.value.get(firstNum)?.id : undefined)
  const params = new URLSearchParams({ asset: String(asset.id) })
  if (chapterId) params.set('chapter', String(chapterId))
  return `/create/short-drama/manual/${asset.novel_id}?${params}`
}

function assetHasAnyImage(asset: Asset): boolean {
  if (asset.main_image) return true
  return Boolean(asset.variants?.some(variant => variant.images?.length))
}

function activeVariantFor(asset: Asset): AssetVariant | null {
  const selectedId = activeVariantByAsset.value[asset.id]
  if (!selectedId || !asset.variants?.length) return null
  return asset.variants.find(variant => variant.id === selectedId) ?? null
}

function selectCardVariant(asset: Asset, variantId: number | null) {
  activeVariantByAsset.value = {
    ...activeVariantByAsset.value,
    [asset.id]: variantId,
  }
}

function cardImageSrc(asset: Asset): { thumb: string; raw: string } | null {
  const variant = activeVariantFor(asset)
  if (variant) {
    const raw = variant.images?.[0] || ''
    const thumb = variant.image_thumbnails?.[0] || raw
    if (raw) return { thumb, raw }
  }
  if (asset.main_image) {
    return {
      thumb: asset.main_image_thumbnail || asset.main_image,
      raw: asset.main_image,
    }
  }
  return null
}

function cardDescription(asset: Asset): string {
  const variant = activeVariantFor(asset)
  if (variant?.description?.trim()) return variant.description.trim()
  return asset.description?.trim() || tr('暂无资产描述')
}

function formatEpisodeBadge(asset: Asset): string {
  const nums = normalizedSourceChapters(asset)
  if (!nums.length) return tr('全局')
  if (nums.length === 1) return tr('第 {p0} 集', { p0: nums[0] })
  return tr('第 {p0} 集起 · 共 {p1} 集', { p0: nums[0], p1: nums.length })
}

function formatEpisodeListTitle(asset: Asset): string {
  const nums = normalizedSourceChapters(asset)
  if (!nums.length) return tr('跨集全局资产')
  return nums.map(num => tr('第 {p0} 集', { p0: num })).join('、')
}

async function fetchAllPages<T>(buildUrl: (pageNum: number) => string): Promise<T[]> {
  const first = await request<PaginationResponse<T>>(buildUrl(1))
  const totalPages = first.data.pagination?.pages ?? 1
  if (totalPages <= 1) return first.data.items || []
  const collected = [...(first.data.items || [])]
  for (let start = 2; start <= totalPages; start += 4) {
    const end = Math.min(totalPages, start + 3)
    const batch = await Promise.all(
      Array.from({ length: end - start + 1 }, (_, idx) => request<PaginationResponse<T>>(buildUrl(start + idx))),
    )
    for (const res of batch) {
      collected.push(...(res.data.items || []))
    }
  }
  return collected
}

async function loadChaptersForProject(novelId: string, expectedScope: number) {
  if (!novelId) {
    chapters.value = []
    return
  }
  chaptersLoading.value = true
  try {
    const list = await fetchAllPages<Chapter>(
      pageNum => `/chapter?${new URLSearchParams({
        novel_id: novelId,
        page: String(pageNum),
        page_size: '100',
        sort: 'number',
      })}`,
    )
    if (expectedScope === scope && project.value === novelId) {
      chapters.value = [...list].sort((a, b) => a.number - b.number)
    }
  } catch {
    if (expectedScope === scope && project.value === novelId) {
      chapters.value = []
    }
  } finally {
    if (expectedScope === scope && project.value === novelId) {
      chaptersLoading.value = false
    }
  }
}

async function loadAssets() {
  const version = ++sequence
  page.value = 1
  allAssets.value = []
  activeVariantByAsset.value = {}
  if (!project.value) return
  loading.value = true
  error.value = ''
  try {
    const assetType = String(ASSET_TYPE_BY_CATEGORY[type.value] || 1)
    const novelId = project.value
    const list = await fetchAllPages<Asset>(
      pageNum => `/asset?${new URLSearchParams({
        novel_id: novelId,
        asset_type: assetType,
        page: String(pageNum),
        page_size: '100',
        sort: 'canonical_name',
      })}`,
    )
    if (version === sequence) {
      allAssets.value = list
    }
  } catch (reason) {
    if (version === sequence) {
      error.value = reason instanceof Error ? reason.message : tr('资产加载失败')
    }
  } finally {
    if (version === sequence) loading.value = false
  }
}

async function reloadCurrentProject() {
  if (!project.value) return
  const currentScope = scope
  await loadChaptersForProject(project.value, currentScope)
  await loadAssets()
}

function toggleOnlyProjectsWithAssets() {
  onlyProjectsWithAssets.value = !onlyProjectsWithAssets.value
  if (
    onlyProjectsWithAssets.value
    && project.value
    && !visibleProjects.value.some(item => String(item.id) === project.value)
  ) {
    project.value = String(visibleProjects.value[0]?.id || '')
  }
}

function selectEpisodePill(value: string) {
  selectedEpisode.value = selectedEpisode.value === value ? '' : value
}

function resetAssetFilters() {
  selectedEpisode.value = ''
  statusFilter.value = ''
  search.value = ''
}

function openPreview(asset: Asset) {
  if (batchSelectMode.value) return
  previewAsset.value = asset
  previewVariantId.value = activeVariantByAsset.value[asset.id] ?? null
}

function closePreview() {
  previewAsset.value = null
  previewVariantId.value = null
}

const previewActiveVariant = computed(() => {
  if (!previewAsset.value || !previewVariantId.value) return null
  return previewAsset.value.variants?.find(v => v.id === previewVariantId.value) ?? null
})

const previewImageUrl = computed(() => {
  if (!previewAsset.value) return ''
  if (previewActiveVariant.value) {
    return previewActiveVariant.value.image_previews?.[0]
      || previewActiveVariant.value.images?.[0]
      || ''
  }
  return previewAsset.value.main_image_preview || previewAsset.value.main_image || ''
})

async function publish(asset: Asset) {
  const version = scope
  try {
    await catalogApi.publish('asset', asset.id)
    if (version === scope) {
      const next = new Set(publishedAssetIds.value)
      next.add(asset.id)
      publishedAssetIds.value = next
      notice.success(tr('已存入团队资源库'))
    }
  } catch (reason) {
    if (version === scope) {
      notice.error(reason instanceof Error ? reason.message : tr('保存失败'))
    }
  }
}

function adjustProjectCountsOnDelete(deletedCount: number) {
  if (!deletedCount || !selectedProject.value) return
  projects.value = projects.value.map((row) => {
    if (String(row.id) !== project.value || typeof row.asset_count !== 'number') return row
    const key = type.value === 'character'
      ? 'character_count'
      : type.value === 'scene'
        ? 'scene_count'
        : 'prop_count'
    const currentKindCount = Math.max(0, (row[key] ?? 0) - deletedCount)
    return {
      ...row,
      [key]: currentKindCount,
      asset_count: Math.max(0, (row.asset_count ?? 0) - deletedCount),
    }
  })
}

async function removeSingleAsset(asset: Asset) {
  if (!editable.value || batchDeleting.value) return
  try {
    if (!await confirmAssetDeletion([{ id: asset.id, name: asset.canonical_name }])) return
    await api.deleteAsset(asset.id)
    allAssets.value = allAssets.value.filter(item => item.id !== asset.id)
    if (previewAsset.value?.id === asset.id) closePreview()
    adjustProjectCountsOnDelete(1)
    notice.success(tr('资产已删除'))
  } catch (reason) {
    notice.error(reason instanceof Error ? reason.message : tr('删除失败'))
  }
}

function enterBatchSelectMode() {
  if (!editable.value || batchDeleting.value) return
  selectedBatchIds.value = new Set()
  lastBatchToggledId.value = null
  batchSelectMode.value = true
}

function exitBatchSelectMode() {
  if (batchDeleting.value) return
  batchSelectMode.value = false
  selectedBatchIds.value = new Set()
  lastBatchToggledId.value = null
}

function toggleBatchAsset(asset: Asset, event?: MouseEvent) {
  if (batchDeleting.value) return
  const nextChecked = !selectedBatchIds.value.has(asset.id)
  const next = new Set(selectedBatchIds.value)
  if (event?.shiftKey && lastBatchToggledId.value !== null) {
    const list = displayedSelectableAssets.value
    const startIdx = list.findIndex(item => item.id === lastBatchToggledId.value)
    const endIdx = list.findIndex(item => item.id === asset.id)
    if (startIdx >= 0 && endIdx >= 0) {
      const from = Math.min(startIdx, endIdx)
      const to = Math.max(startIdx, endIdx)
      for (let idx = from; idx <= to; idx++) {
        const candidate = list[idx]
        if (candidate) nextChecked ? next.add(candidate.id) : next.delete(candidate.id)
      }
      selectedBatchIds.value = next
      lastBatchToggledId.value = asset.id
      return
    }
  }
  nextChecked ? next.add(asset.id) : next.delete(asset.id)
  selectedBatchIds.value = next
  lastBatchToggledId.value = asset.id
}

function toggleSelectAllDisplayed() {
  if (batchDeleting.value || !displayedSelectableAssets.value.length) return
  const next = new Set(selectedBatchIds.value)
  if (allDisplayedSelected.value) {
    for (const item of displayedSelectableAssets.value) next.delete(item.id)
  } else {
    for (const item of displayedSelectableAssets.value) next.add(item.id)
  }
  selectedBatchIds.value = next
}

async function removeSelectedAssets() {
  const targets = selectedBatchAssets.value
  if (!targets.length || batchDeleting.value || !editable.value) return
  try {
    if (!await confirmAssetDeletion(targets.map(item => ({ id: item.id, name: item.canonical_name })))) return
  } catch (reason) {
    notice.error(reason instanceof Error ? reason.message : tr('删除失败'))
    return
  }

  batchDeleting.value = true
  const deletedIds = new Set<number>()
  let firstError: Error | null = null
  try {
    for (const target of targets) {
      try {
        await api.deleteAsset(target.id)
        deletedIds.add(target.id)
      } catch (reason) {
        firstError = reason as Error
        break
      }
    }
    if (deletedIds.size > 0) {
      allAssets.value = allAssets.value.filter(item => !deletedIds.has(item.id))
      if (previewAsset.value && deletedIds.has(previewAsset.value.id)) closePreview()
      const next = new Set(selectedBatchIds.value)
      for (const id of deletedIds) next.delete(id)
      selectedBatchIds.value = next
      adjustProjectCountsOnDelete(deletedIds.size)
    }
  } finally {
    batchDeleting.value = false
  }

  if (firstError) {
    notice.error(
      deletedIds.size > 0
        ? tr('已删除 {p0} 项，剩余资产删除失败：{p1}', { p0: deletedIds.size, p1: firstError.message })
        : firstError.message,
    )
    return
  }
  const count = deletedIds.size
  exitBatchSelectMode()
  notice.success(tr('已删除 {p0} 项{p1}', { p0: count, p1: activeCategoryLabel.value }))
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented || appConfirmState.open) return
  if (previewAsset.value) {
    event.preventDefault()
    closePreview()
    return
  }
  if (batchSelectMode.value && !batchDeleting.value) {
    event.preventDefault()
    exitBatchSelectMode()
  }
}

watch(() => auth.activeTeamId, async () => {
  const version = ++scope
  ++sequence
  project.value = ''
  projects.value = []
  chapters.value = []
  selectedEpisode.value = ''
  allAssets.value = []
  exitBatchSelectMode()
  loading.value = true
  error.value = ''
  try {
    const response = await catalogApi.projects()
    if (version !== scope) return
    projects.value = response.data.items
    const preferred = dramaProjects.value.find(row => (row.asset_count ?? 0) > 0) ?? dramaProjects.value[0]
    project.value = String(preferred?.id || '')
  } catch (reason) {
    if (version === scope) {
      error.value = reason instanceof Error ? reason.message : tr('项目加载失败')
    }
  } finally {
    if (version === scope && !project.value) loading.value = false
  }
}, { immediate: true })

watch(project, async (nextProject) => {
  selectedEpisode.value = ''
  publishedAssetIds.value = new Set()
  exitBatchSelectMode()
  closePreview()
  if (!nextProject) {
    chapters.value = []
    allAssets.value = []
    return
  }
  const currentScope = scope
  await loadChaptersForProject(nextProject, currentScope)
  await loadAssets()
})

watch(type, () => {
  exitBatchSelectMode()
  closePreview()
  page.value = 1
  void loadAssets()
})

watch([selectedEpisode, statusFilter, sortMode, search], () => {
  page.value = 1
})

watch(pages, (maxPage) => {
  if (page.value > maxPage) page.value = maxPage
})

onMounted(() => {
  window.addEventListener('keydown', onWindowKeydown)
})

onBeforeUnmount(() => {
  ++sequence
  ++scope
  window.removeEventListener('keydown', onWindowKeydown)
})
</script>

<template>
  <main class="assets-page">
    <header class="assets-header">
      <div>
        <h1>{{ tr('项目资产') }}</h1>
        <p>{{ tr('管理每个项目独立的角色、场景和道具，支持按分集与衍生形态分级筛选。') }}</p>
      </div>
      <div class="assets-header__links">
        <RouterLink v-if="project" :to="projectSettingsHref" class="assets-nav-link is-primary">
          <SlidersHorizontal :size="15" aria-hidden="true" />{{ tr('前往项目设定') }}
        </RouterLink>
        <RouterLink to="/resource-library" class="assets-nav-link">
          <Library :size="15" aria-hidden="true" />{{ tr('前往资源库') }}
        </RouterLink>
      </div>
    </header>

    <section class="assets-control-panel" :aria-label="tr('项目与分集筛选')">
      <div class="asset-filters">
        <div class="asset-filters__hierarchy">
          <div class="asset-filter-field is-project">
            <span class="asset-filter-field__label">{{ tr('项目') }}</span>
            <AppSelect
              v-model="project"
              :options="projectOptions"
              :ariaLabel="tr('项目')"
              :searchable="true"
              :menu-width="460"
              :disabled="!projectOptions.length"
            />
            <button
              v-if="hasBothEmptyAndPopulatedProjects"
              type="button"
              class="asset-project-chip"
              :class="{ 'is-active': onlyProjectsWithAssets }"
              :aria-pressed="onlyProjectsWithAssets"
              @click="toggleOnlyProjectsWithAssets"
            >
              {{ tr('仅看有资产') }}
            </button>
          </div>

          <span v-if="chapters.length" class="asset-hierarchy-arrow" aria-hidden="true">/</span>

          <div v-if="chapters.length" class="asset-filter-field is-episode">
            <span class="asset-filter-field__label">{{ tr('分集') }}</span>
            <AppSelect
              v-model="selectedEpisode"
              :options="episodeOptions"
              :ariaLabel="tr('分集')"
              :searchable="chapters.length >= 6"
              :menu-width="320"
              :disabled="!project || chaptersLoading"
            />
          </div>
        </div>

        <div class="asset-filters__tools">
          <form class="asset-search-box" @submit.prevent="page = 1">
            <Search class="asset-search-box__icon" :size="15" aria-hidden="true" />
            <input
              v-model="search"
              type="search"
              :placeholder="tr('搜索资产名称、别名、形态或描述…')"
              :aria-label="tr('搜索资产')"
            />
            <AppButton
              v-if="search"
              type="button"
              variant="ghost"
              size="xs"
              icon-only
              :aria-label="tr('清除搜索')"
              @click="search = ''"
            >
              <X :size="14" />
            </AppButton>
          </form>

          <AppSelect
            v-model="statusFilter"
            class="asset-compact-select"
            :options="statusOptions"
            :ariaLabel="tr('资产状态')"
            density="compact"
            :menu-width="180"
          />

          <AppSelect
            v-model="sortMode"
            class="asset-compact-select"
            :options="sortOptions"
            :ariaLabel="tr('排序方式')"
            density="compact"
            :menu-width="180"
          />

          <AppButton
            type="button"
            variant="secondary"
            size="sm"
            icon-only
            :disabled="!project || loading"
            :aria-label="tr('刷新')"
            :title="tr('刷新')"
            @click="reloadCurrentProject"
          >
            <RefreshCw :size="14" :class="{ 'is-spinning': loading }" />
          </AppButton>
        </div>
      </div>

      <AppTabs
        :items="tabs"
        :model-value="type"
        :label="tr('项目资产分类')"
        @update:model-value="type = $event as AssetCategory"
      />

      <div v-if="project && (!loading || chapters.length)" class="episode-hierarchy-bar">
        <div v-if="chapters.length" class="episode-pills" role="navigation" :aria-label="tr('分集层级导航')">
          <button
            type="button"
            class="episode-pill"
            :class="{ 'is-active': !selectedEpisode }"
            @click="selectedEpisode = ''"
          >
            <span>{{ tr('全部') }}</span>
            <em>{{ allAssets.length }}</em>
          </button>
          <button
            v-for="ch in chapters"
            :key="ch.id"
            type="button"
            class="episode-pill"
            :class="{
              'is-active': selectedEpisode === String(ch.id),
              'is-empty': !(episodeAssetCounts.byNumber.get(ch.number) || 0),
            }"
            :title="formatChapterLabel(ch)"
            @click="selectEpisodePill(String(ch.id))"
          >
            <span>{{ tr('第 {p0} 集', { p0: ch.number }) }}</span>
            <em>{{ episodeAssetCounts.byNumber.get(ch.number) || 0 }}</em>
          </button>
          <button
            v-if="episodeAssetCounts.unassigned > 0"
            type="button"
            class="episode-pill"
            :class="{ 'is-active': selectedEpisode === 'unassigned' }"
            @click="selectEpisodePill('unassigned')"
          >
            <span>{{ tr('全局 / 未归属') }}</span>
            <em>{{ episodeAssetCounts.unassigned }}</em>
          </button>
        </div>
        <p v-else class="asset-library-note">{{ tr('公共角色和参考音色已统一在资源库管理。') }}</p>

        <div class="episode-hierarchy-bar__actions">
          <span class="asset-metrics-summary">
            {{ tr('共 {p0} 项 · 已出图 {p1}', { p0: filteredAssets.length, p1: imagedAssetCount }) }}
            <template v-if="totalVariantCount"> · {{ tr('衍生形态 {p0}', { p0: totalVariantCount }) }}</template>
          </span>

          <template v-if="editable && filteredAssets.length">
            <AppButton
              v-if="!batchSelectMode"
              type="button"
              variant="ghost"
              size="xs"
              class="project-batch-toggle"
              @click="enterBatchSelectMode"
            >
              <Trash2 :size="13" aria-hidden="true" />{{ tr('批量删除') }}
            </AppButton>
            <div v-else class="project-batch-actions" role="toolbar" :aria-label="tr('批量删除操作')">
              <span class="project-batch-count" role="status" aria-live="polite">
                {{ tr('已选择 {p0} 项', { p0: selectedBatchCount }) }}
              </span>
              <AppButton
                type="button"
                variant="ghost"
                size="xs"
                :disabled="!displayedSelectableAssets.length || batchDeleting"
                @click="toggleSelectAllDisplayed"
              >
                {{ allDisplayedSelected ? tr('取消全选') : tr('全选') }}
              </AppButton>
              <AppButton
                type="button"
                variant="danger"
                size="xs"
                class="project-batch-confirm"
                :loading="batchDeleting"
                :disabled="!selectedBatchCount || batchDeleting"
                @click="removeSelectedAssets"
              >
                <Trash2 v-if="!batchDeleting" :size="13" aria-hidden="true" />
                {{ batchDeleting ? tr('删除中…') : selectedBatchCount ? tr('删除 ({p0})', { p0: selectedBatchCount }) : tr('删除') }}
              </AppButton>
              <AppButton
                type="button"
                variant="ghost"
                size="xs"
                :disabled="batchDeleting"
                @click="exitBatchSelectMode"
              >
                {{ tr('取消') }}
              </AppButton>
            </div>
          </template>
        </div>
      </div>
    </section>

    <div v-if="loading" class="asset-state" role="status">
      <RefreshCw class="is-spinning" :size="23" />{{ tr('正在加载资产库…') }}
    </div>

    <div v-else-if="error" class="asset-state" role="alert">
      <p>{{ error }}</p>
      <AppButton variant="secondary" size="sm" @click="reloadCurrentProject">{{ tr('重新加载') }}</AppButton>
    </div>

    <div v-else-if="!projects.length" class="asset-state">
      <Library :size="30" />
      <p>{{ tr('还没有项目资产') }}</p>
      <small>{{ tr('先创建一个短剧项目，角色、场景和道具会按项目与分集自动归档。') }}</small>
    </div>

    <div v-else-if="!filteredAssets.length" class="asset-state">
      <Library :size="30" />
      <p>{{ hasActiveFilters ? tr('未找到符合筛选条件的{p0}', { p0: activeCategoryLabel }) : tr('暂无项目资产') }}</p>
      <AppButton v-if="hasActiveFilters" variant="secondary" size="sm" @click="resetAssetFilters">
        {{ tr('重置筛选条件') }}
      </AppButton>
      <RouterLink v-else-if="project" :to="projectSettingsHref" class="assets-nav-link is-primary">
        <SlidersHorizontal :size="14" aria-hidden="true" />{{ tr('前往项目提取或添加资产') }}
      </RouterLink>
    </div>

    <div v-else class="project-asset-grid">
      <article
        v-for="asset in pagedGridAssets"
        :key="asset.id"
        class="project-asset-card"
        :class="{
          'is-batch-mode': batchSelectMode,
          'is-batch-checked': batchSelectMode && selectedBatchIds.has(asset.id),
        }"
        @click="batchSelectMode && toggleBatchAsset(asset, $event)"
      >
        <div class="project-asset-card__media" @click="!batchSelectMode && openPreview(asset)">
          <img
            v-if="cardImageSrc(asset)"
            :src="cardImageSrc(asset)!.thumb"
            :alt="asset.canonical_name"
            loading="lazy"
            @error="fallbackImage($event, cardImageSrc(asset)!.raw)"
          />
          <div v-else class="asset-placeholder">
            <component :is="type === 'character' ? UserRound : type === 'scene' ? MapIcon : Box" :size="30" />
            <small>{{ tr('待生成图片') }}</small>
          </div>

          <span class="project-asset-card__episode-tag" :title="formatEpisodeListTitle(asset)">
            {{ formatEpisodeBadge(asset) }}
          </span>

          <span v-if="asset.variants?.length" class="project-asset-card__variant-badge">
            <Layers :size="11" aria-hidden="true" />{{ tr('{p0} 个形态', { p0: asset.variants.length + 1 }) }}
          </span>

          <button
            v-if="batchSelectMode"
            type="button"
            class="project-asset-check"
            :class="{ 'is-checked': selectedBatchIds.has(asset.id) }"
            role="checkbox"
            :aria-checked="selectedBatchIds.has(asset.id)"
            :aria-label="tr('选择{p0}', { p0: asset.canonical_name })"
            :disabled="batchDeleting"
            @click.stop="toggleBatchAsset(asset, $event)"
          >
            <Check v-if="selectedBatchIds.has(asset.id)" :size="13" aria-hidden="true" />
          </button>
          <button
            v-else-if="editable"
            type="button"
            class="project-asset-delete"
            :aria-label="tr('删除{p0}', { p0: asset.canonical_name })"
            :title="tr('删除')"
            @click.stop="removeSingleAsset(asset)"
          >
            <Trash2 :size="13" aria-hidden="true" />
          </button>
        </div>

        <div class="project-asset-card__body">
          <div class="project-asset-card__title-row">
            <h2 :title="asset.canonical_name">{{ asset.canonical_name }}</h2>
            <small v-if="asset.aliases?.length" :title="asset.aliases.join(' / ')">
              {{ asset.aliases[0] }}
            </small>
          </div>

          <div v-if="asset.variants?.length" class="project-asset-variants" :aria-label="tr('形态层级')" @click.stop>
            <button
              type="button"
              :class="{ 'is-active': !activeVariantByAsset[asset.id] }"
              :disabled="batchSelectMode"
              @click="selectCardVariant(asset, null)"
            >
              {{ tr('主形象') }}
            </button>
            <button
              v-for="variant in asset.variants"
              :key="variant.id"
              type="button"
              :class="{ 'is-active': activeVariantByAsset[asset.id] === variant.id }"
              :disabled="batchSelectMode"
              :title="variant.name"
              @click="selectCardVariant(asset, variant.id)"
            >
              {{ variant.name }}
            </button>
          </div>

          <p>{{ cardDescription(asset) }}</p>

          <div class="project-asset-card__footer" @click.stop>
            <AppButton
              v-if="editable"
              size="xs"
              variant="secondary"
              :disabled="batchSelectMode || publishedAssetIds.has(asset.id)"
              @click="publish(asset)"
            >
              <Check v-if="publishedAssetIds.has(asset.id)" :size="12" aria-hidden="true" />
              {{ publishedAssetIds.has(asset.id) ? tr('已存入资源库') : tr('存入团队资源库') }}
            </AppButton>
            <RouterLink
              :to="assetSettingsHref(asset)"
              class="project-asset-card__edit"
              :tabindex="batchSelectMode ? -1 : 0"
            >
              {{ tr('编辑设定') }}
            </RouterLink>
          </div>
        </div>
      </article>
    </div>

    <footer v-if="pages > 1" class="assets-pagination">
      <AppButton variant="secondary" size="sm" :disabled="page <= 1 || loading" @click="page = Math.max(1, page - 1)">
        {{ tr('上一页') }}
      </AppButton>
      <span>{{ page }} / {{ pages }}</span>
      <AppButton variant="secondary" size="sm" :disabled="page >= pages || loading" @click="page = Math.min(pages, page + 1)">
        {{ tr('下一页') }}
      </AppButton>
    </footer>

    <!-- 资产多形态预览弹层 -->
    <Teleport to="body">
      <div v-if="previewAsset" class="asset-preview-backdrop" @click.self="closePreview">
        <section class="asset-preview-dialog" role="dialog" aria-modal="true" :aria-label="previewAsset.canonical_name">
          <header class="asset-preview-dialog__header">
            <div>
              <h2>{{ previewAsset.canonical_name }}</h2>
              <p>
                <span>{{ formatEpisodeListTitle(previewAsset) }}</span>
                <template v-if="previewAsset.aliases?.length">
                  · {{ tr('别名：') }}{{ previewAsset.aliases.join('、') }}
                </template>
              </p>
            </div>
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭')" @click="closePreview">
              <X :size="18" />
            </AppButton>
          </header>

          <div class="asset-preview-dialog__stage">
            <img
              v-if="previewImageUrl"
              :src="previewImageUrl"
              :alt="previewAsset.canonical_name"
              @error="fallbackImage($event, previewActiveVariant?.images?.[0] || previewAsset.main_image)"
            />
            <div v-else class="asset-preview-dialog__empty">
              <component :is="type === 'character' ? UserRound : type === 'scene' ? MapIcon : Box" :size="38" />
              <span>{{ tr('当前形态尚未生成参考图') }}</span>
            </div>
          </div>

          <div v-if="previewAsset.variants?.length" class="asset-preview-dialog__variants">
            <button
              type="button"
              :class="{ 'is-active': !previewVariantId }"
              @click="previewVariantId = null"
            >
              {{ tr('主形象') }}
            </button>
            <button
              v-for="variant in previewAsset.variants"
              :key="variant.id"
              type="button"
              :class="{ 'is-active': previewVariantId === variant.id }"
              @click="previewVariantId = variant.id"
            >
              {{ variant.name }}
            </button>
          </div>

          <p class="asset-preview-dialog__desc">
            {{ previewActiveVariant?.description || previewAsset.description || tr('暂无资产描述') }}
          </p>

          <footer class="asset-preview-dialog__footer">
            <AppButton
              v-if="editable"
              variant="secondary"
              size="sm"
              :disabled="publishedAssetIds.has(previewAsset.id)"
              @click="publish(previewAsset)"
            >
              {{ publishedAssetIds.has(previewAsset.id) ? tr('已存入资源库') : tr('存入团队资源库') }}
            </AppButton>
            <RouterLink :to="assetSettingsHref(previewAsset)" class="assets-nav-link is-primary" @click="closePreview">
              <SlidersHorizontal :size="14" aria-hidden="true" />{{ tr('前往项目设定编辑') }}
            </RouterLink>
          </footer>
        </section>
      </div>
    </Teleport>
  </main>
</template>

<style scoped>
.assets-page {
  min-height: 100%;
  padding: 24px 28px 36px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.assets-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px 20px;
  margin-bottom: 18px;
}

.assets-header h1 {
  margin: 0 0 6px;
  font-size: 24px;
  letter-spacing: -0.01em;
}

.assets-header p {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
}

.assets-header__links {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.assets-nav-link {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
  transition: border-color .16s ease, color .16s ease, background-color .16s ease;
}

.assets-nav-link:hover,
.assets-nav-link:focus-visible {
  border-color: var(--app-border-strong);
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.assets-nav-link.is-primary {
  border-color: color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.assets-nav-link.is-primary:hover,
.assets-nav-link.is-primary:focus-visible {
  border-color: var(--app-accent);
}

.assets-control-panel {
  margin-bottom: 20px;
  padding: 14px 16px 12px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(31 35 53 / 3%);
}

.asset-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  margin-bottom: 10px;
}

.asset-filters__hierarchy {
  display: flex;
  flex: 1 1 420px;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.asset-filter-field {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.asset-filter-field__label {
  flex-shrink: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.asset-filter-field.is-project :deep(.app-select) {
  width: min(320px, 46vw);
  min-width: 190px;
}

.asset-filter-field.is-episode :deep(.app-select) {
  width: min(210px, 36vw);
  min-width: 150px;
}

.asset-hierarchy-arrow {
  color: var(--app-text-muted);
  font-size: 13px;
  user-select: none;
}

.asset-project-chip {
  min-height: 32px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}

.asset-project-chip:hover,
.asset-project-chip:focus-visible {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}

.asset-project-chip.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 36%, var(--app-border));
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.asset-filters__tools {
  display: flex;
  flex: 1 1 380px;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.asset-search-box {
  display: flex;
  flex: 1 1 210px;
  min-width: 180px;
  max-width: 320px;
  height: 36px;
  align-items: center;
  gap: 7px;
  padding: 0 6px 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface-muted);
  transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease;
}

.asset-search-box:focus-within {
  border-color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 12%, transparent);
}

.asset-search-box__icon {
  flex-shrink: 0;
  color: var(--app-text-muted);
}

.asset-search-box input {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0;
  border: 0;
  outline: 0;
  color: var(--app-text);
  background: transparent;
  font: inherit;
  font-size: 12px;
}

.asset-search-box input::placeholder {
  color: var(--app-text-muted);
}

.asset-search-box input::-webkit-search-cancel-button {
  display: none;
}

.asset-compact-select {
  width: 126px;
}

.asset-compact-select :deep(.app-select__trigger) {
  min-height: 36px;
}

.episode-hierarchy-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  margin-top: 12px;
}

.episode-pills {
  display: flex;
  flex: 1 1 320px;
  min-width: 0;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  padding-bottom: 2px;
  scrollbar-width: thin;
}

.episode-pill {
  display: inline-flex;
  flex: 0 0 auto;
  min-height: 28px;
  align-items: center;
  gap: 5px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}

.episode-pill em {
  font-style: normal;
  color: var(--app-text-muted);
  font-size: 10px;
}

.episode-pill.is-empty {
  opacity: .62;
}

.episode-pill:hover,
.episode-pill:focus-visible {
  border-color: var(--app-border-strong);
  color: var(--app-text);
  opacity: 1;
}

.episode-pill.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 40%, var(--app-border));
  color: var(--app-accent);
  background: var(--app-accent-soft);
  opacity: 1;
}

.episode-pill.is-active em {
  color: var(--app-accent);
}

.asset-library-note {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 11px;
}

.episode-hierarchy-bar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.asset-metrics-summary {
  color: var(--app-text-muted);
  font-size: 11px;
  white-space: nowrap;
}

.project-batch-toggle {
  color: var(--app-text-secondary);
}

.project-batch-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 4px 2px 8px;
  border: 1px solid color-mix(in srgb, var(--creation-danger) 34%, var(--app-border));
  border-radius: 9px;
  background: var(--app-surface-muted);
}

.project-batch-count {
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.project-asset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(226px, 1fr));
  gap: 16px;
}

.project-asset-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface);
  transition: border-color .18s ease, box-shadow .18s ease, transform .18s ease;
}

.project-asset-card:hover,
.project-asset-card:focus-within {
  border-color: var(--app-border-strong);
  box-shadow: var(--app-shadow);
  transform: translateY(-2px);
}

.project-asset-card.is-batch-mode {
  cursor: pointer;
}

.project-asset-card.is-batch-checked {
  border-color: var(--creation-danger);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--creation-danger) 24%, transparent), var(--app-shadow);
}

.project-asset-card__media {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 10;
  overflow: hidden;
  background: var(--app-surface-muted);
  cursor: pointer;
}

.project-asset-card__media > img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.asset-placeholder {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--app-text-muted);
}

.asset-placeholder small {
  font-size: 11px;
}

.project-asset-card__episode-tag {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  max-width: calc(100% - 48px);
  overflow: hidden;
  padding: 3px 8px;
  border-radius: 999px;
  color: #fff;
  background: rgb(20 22 28 / 72%);
  backdrop-filter: blur(6px);
  font-size: 10px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-asset-card__variant-badge {
  position: absolute;
  bottom: 8px;
  left: 8px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  color: #fff;
  background: rgb(91 92 246 / 84%);
  backdrop-filter: blur(6px);
  font-size: 10px;
  font-weight: 600;
}

.project-asset-delete {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 3;
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  padding: 0;
  border: 1px solid var(--app-border-strong);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-raised);
  box-shadow: 0 4px 12px rgb(20 22 28 / 16%);
  opacity: 0;
  cursor: pointer;
  transition: opacity .16s ease, color .16s ease, border-color .16s ease;
}

.project-asset-card:hover .project-asset-delete,
.project-asset-card:focus-within .project-asset-delete {
  opacity: 1;
}

.project-asset-delete:hover,
.project-asset-delete:focus-visible {
  border-color: var(--creation-danger);
  color: var(--creation-danger);
}

.project-asset-check {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 3;
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  padding: 0;
  border: 1.5px solid var(--app-border-strong);
  border-radius: 7px;
  color: transparent;
  background: var(--app-surface-raised);
  box-shadow: 0 4px 12px rgb(20 22 28 / 16%);
  cursor: pointer;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease;
}

.project-asset-check:hover:not(:disabled),
.project-asset-check:focus-visible {
  border-color: var(--creation-danger);
}

.project-asset-check.is-checked {
  border-color: #c94a58;
  color: #fff;
  background: #c94a58;
}

.project-asset-card__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  padding: 13px 14px 14px;
}

.project-asset-card__title-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.project-asset-card h2 {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-asset-card__title-row small {
  flex-shrink: 0;
  max-width: 42%;
  overflow: hidden;
  color: var(--app-text-muted);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-asset-variants {
  display: flex;
  align-items: center;
  gap: 5px;
  overflow-x: auto;
  scrollbar-width: none;
}

.project-asset-variants::-webkit-scrollbar {
  display: none;
}

.project-asset-variants button {
  flex: 0 0 auto;
  max-width: 110px;
  overflow: hidden;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 10px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.project-asset-variants button.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 36%, var(--app-border));
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.project-asset-card p {
  display: -webkit-box;
  margin: 0;
  min-height: 50px;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 11px;
  line-height: 1.65;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.project-asset-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 4px;
}

.project-asset-card__edit {
  margin-left: auto;
  color: var(--app-accent);
  font-size: 11px;
  font-weight: 600;
  text-decoration: none;
  white-space: nowrap;
}

.project-asset-card__edit:hover,
.project-asset-card__edit:focus-visible {
  text-decoration: underline;
}

.asset-state {
  display: flex;
  min-height: 300px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--app-text-secondary);
  font-size: 13px;
  text-align: center;
}

.asset-state p {
  margin: 0;
}

.asset-state small {
  color: var(--app-text-muted);
  font-size: 12px;
}

.assets-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-top: 24px;
  font-size: 12px;
  color: var(--app-text-secondary);
}

.asset-preview-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: grid;
  padding: 20px;
  place-items: center;
  background: rgb(10 12 18 / 72%);
  backdrop-filter: blur(8px);
}

.asset-preview-dialog {
  display: grid;
  width: min(760px, 94vw);
  max-height: min(86dvh, 780px);
  overflow-y: auto;
  gap: 14px;
  padding: 18px 20px;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: var(--app-shadow);
}

.asset-preview-dialog__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.asset-preview-dialog__header h2 {
  margin: 0 0 4px;
  font-size: 17px;
}

.asset-preview-dialog__header p {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 12px;
}

.asset-preview-dialog__stage {
  display: grid;
  min-height: 240px;
  max-height: 440px;
  place-items: center;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.asset-preview-dialog__stage img {
  max-width: 100%;
  max-height: 438px;
  object-fit: contain;
}

.asset-preview-dialog__empty {
  display: grid;
  place-items: center;
  gap: 8px;
  padding: 40px 20px;
  color: var(--app-text-muted);
  font-size: 12px;
}

.asset-preview-dialog__variants {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.asset-preview-dialog__variants button {
  min-height: 28px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.asset-preview-dialog__variants button.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.asset-preview-dialog__desc {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.asset-preview-dialog__footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--app-border);
}

.is-spinning {
  animation: asset-spin .8s linear infinite;
}

@keyframes asset-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 760px) {
  .assets-page { padding: 16px 12px 28px; }
  .assets-control-panel { padding: 12px; }
  .asset-filter-field { width: 100%; }
  .asset-filter-field.is-project :deep(.app-select),
  .asset-filter-field.is-episode :deep(.app-select) { flex: 1; width: auto; }
  .asset-hierarchy-arrow { display: none; }
  .asset-search-box { max-width: none; flex-basis: 100%; }
  .project-asset-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .project-asset-card__body { padding: 10px; }
  .project-asset-card h2 { font-size: 12px; }
}
</style>
