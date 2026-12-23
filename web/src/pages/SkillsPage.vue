<script setup lang="ts">
import { computed, ref, useId, watch, type Component } from 'vue'
import {
  BookOpen,
  Boxes,
  CheckCircle2,
  Clapperboard,
  Download,
  Film,
  Image as ImageIcon,
  Layers,
  LayoutGrid,
  List,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Star,
  Upload,
  Video,
} from 'lucide-vue-next'
import { tr } from '@/i18n'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppDataTableCard from '@/components/AppDataTableCard.vue'
import AppDateRangeFilter from '@/components/AppDateRangeFilter.vue'
import AppFilterPills from '@/components/AppFilterPills.vue'
import AppPageHeader from '@/components/AppPageHeader.vue'
import AppSearchInput from '@/components/AppSearchInput.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppStatRibbon, { type AppStatRibbonItem } from '@/components/AppStatRibbon.vue'
import AppTableSortHeader, { type TableSortOrder } from '@/components/AppTableSortHeader.vue'
import AppViewToggle from '@/components/AppViewToggle.vue'
import { appConfirm } from '@/shared/confirmDialog'
import { matchesDateRange, type DateRangeValue } from '@/shared/dateRange'
import SkillEditorDialog from '@/features/creation-agent/SkillEditorDialog.vue'
import GithubSkillImportDialog from '@/features/creation-agent/GithubSkillImportDialog.vue'
import SkillRowActions from '@/features/creation-agent/SkillRowActions.vue'
import {
  skillsApi,
  type CreativeSkill,
  type SkillPackageDraft,
  type TextTask,
} from '@/features/creation-agent/skillsApi'

const id = useId()

const tasks: { value: TextTask; label: string; icon: Component }[] = [
  { value: 'story', label: '故事分析', icon: BookOpen },
  { value: 'screenplay', label: '剧本改编', icon: Clapperboard },
  { value: 'assets', label: '资产提取', icon: Boxes },
  { value: 'storyboard', label: '分镜生成', icon: Film },
  { value: 'image', label: '图像生成', icon: ImageIcon },
  { value: 'video', label: '视频生成', icon: Video },
]

const task = ref<TextTask>('story')
const skills = ref<CreativeSkill[]>([])
const defaultId = ref(0)
const loading = ref(false)
const busy = ref(false)
const exportingId = ref<number | null>(null)
const error = ref('')
const status = ref('')
const search = ref('')
const source = ref<'all' | 'builtin' | 'mine'>('all')
const activeFilter = ref<'all' | 'active' | 'inactive'>('all')
const dateRange = ref<DateRangeValue>({ startDate: '', endDate: '' })
const sortBy = ref<string | null>(null)
const sortOrder = ref<TableSortOrder>(null)
const view = ref<'table' | 'cards'>('table')
const editing = ref(false)
const selected = ref<CreativeSkill>()
const imported = ref<SkillPackageDraft>()
const archiveInput = ref<HTMLInputElement>()
const importing = ref(false)
const githubImporting = ref(false)
let loadVersion = 0

const currentTaskMeta = computed(() => tasks.find(item => item.value === task.value) ?? tasks[0]!)
const builtinDefaultId = computed(() => (task.value === 'storyboard' ? -1 : 0))

const taskPillItems = computed(() =>
  tasks.map(item => ({
    value: item.value,
    label: tr(item.label),
    icon: item.icon,
    disabled: busy.value || importing.value,
  })),
)

const sourceOptions = computed(() => [
  { value: 'all', label: `${tr('全部来源')} (${skills.value.length})` },
  { value: 'builtin', label: `${tr('系统内置')} (${skills.value.filter(s => s.builtin).length})` },
  { value: 'mine', label: `${tr('我的 Skill')} (${skills.value.filter(s => !s.builtin).length})` },
])

const statusOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: 'active', label: tr('已启用') },
  { value: 'inactive', label: tr('已停用') },
])

const summaryStats = computed<AppStatRibbonItem[]>(() => {
  const activeCount = skills.value.filter(s => s.is_active).length
  const customCount = skills.value.filter(s => !s.builtin).length
  const defaultSkill = skills.value.find(s => s.id === defaultId.value) ?? skills.value.find(s => s.builtin)
  return [
    {
      key: 'total',
      label: tr('当前环节 Skill'),
      value: skills.value.length,
      unit: tr('个'),
      hint: tr(currentTaskMeta.value.label),
      icon: Layers,
      tone: 'accent',
    },
    {
      key: 'active',
      label: tr('已启用'),
      value: activeCount,
      unit: tr('个'),
      icon: CheckCircle2,
      tone: 'success',
    },
    {
      key: 'custom',
      label: tr('自定义 Skill'),
      value: customCount,
      unit: tr('个'),
      icon: Sparkles,
      tone: 'info',
    },
    {
      key: 'default',
      label: tr('当前默认生效'),
      value: defaultSkill?.name ? (defaultSkill.builtin ? tr(defaultSkill.name) : defaultSkill.name) : tr('内置默认'),
      hint: defaultId.value <= 0 ? tr('系统内置') : tr('自定义优先'),
      icon: Star,
      tone: 'warning',
    },
  ]
})

const hasActiveFilters = computed(
  () =>
    Boolean(search.value.trim())
    || source.value !== 'all'
    || activeFilter.value !== 'all'
    || Boolean(dateRange.value.startDate || dateRange.value.endDate)
    || Boolean(sortBy.value && sortOrder.value),
)

const visible = computed(() => {
  const kw = search.value.trim().toLocaleLowerCase()
  const hasDate = Boolean(dateRange.value.startDate || dateRange.value.endDate)
  const filtered = skills.value.filter(skill => {
    if (source.value === 'builtin' && !skill.builtin) return false
    if (source.value === 'mine' && skill.builtin) return false
    if (activeFilter.value === 'active' && !skill.is_active) return false
    if (activeFilter.value === 'inactive' && skill.is_active) return false
    if (hasDate && !matchesDateRange(skill.updated_at, dateRange.value)) return false
    if (!kw) return true
    return `${skill.name} ${skill.description}`.toLocaleLowerCase().includes(kw)
  })
  if (!sortBy.value || !sortOrder.value) return filtered
  const dir = sortOrder.value === 'asc' ? 1 : -1
  return [...filtered].sort((a, b) => {
    switch (sortBy.value) {
      case 'name':
        return a.name.localeCompare(b.name, 'zh-CN') * dir
      case 'builtin':
        return (Number(a.builtin) - Number(b.builtin)) * dir
      case 'is_active':
        return (Number(a.is_active) - Number(b.is_active)) * dir
      case 'updated_at':
        return (a.updated_at || '').localeCompare(b.updated_at || '') * dir
      default:
        return 0
    }
  })
})

function formatUpdatedAt(raw?: string | null, isBuiltin?: boolean): string {
  if (isBuiltin) return tr('系统内置')
  if (!raw) return '—'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

async function load() {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  skills.value = []
  try {
    const { data } = await skillsApi.list(task.value)
    if (version !== loadVersion) return
    skills.value = data.items
    defaultId.value = data.default_skill_id
  } catch (caught) {
    if (version === loadVersion) error.value = (caught as Error).message
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

watch(
  task,
  () => {
    status.value = ''
    search.value = ''
    source.value = 'all'
    activeFilter.value = 'all'
    dateRange.value = { startDate: '', endDate: '' }
    sortBy.value = null
    sortOrder.value = null
    void load()
  },
  { immediate: true },
)

function edit(skill?: CreativeSkill) {
  selected.value = skill
  imported.value = undefined
  editing.value = true
  status.value = ''
}

function closeEditor() {
  editing.value = false
  imported.value = undefined
}

async function duplicateSkill(skill: CreativeSkill) {
  busy.value = true
  error.value = ''
  try {
    const full = skill.is_summary ? (await skillsApi.detail(skill.id, task.value)).data : skill
    selected.value = {
      ...full,
      id: 0,
      builtin: true,
      name: `${full.name}-copy`,
    }
    imported.value = undefined
    editing.value = true
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    busy.value = false
  }
}

async function exportSkillZip(skill: CreativeSkill) {
  exportingId.value = skill.id
  error.value = ''
  try {
    const full = skill.is_summary || !skill.files
      ? (await skillsApi.detail(skill.id, task.value)).data
      : skill
    const blob = await skillsApi.exportArchive(full)
    if (typeof document !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      const safeName = (full.name || skill.name || 'skill').replace(/[\\/:*?"<>|]+/g, '-')
      link.download = `${safeName}.zip`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    }
    status.value = tr('已导出 Skill 压缩包：{p0}.zip', { p0: full.name || skill.name })
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    exportingId.value = null
  }
}

async function importArchive(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  error.value = ''
  try {
    imported.value = (await skillsApi.importArchive(task.value, file)).data
    selected.value = undefined
    editing.value = true
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    importing.value = false
  }
}

function saved(skill: CreativeSkill) {
  const exists = skills.value.some(item => item.id === skill.id)
  if (exists) {
    skills.value = skills.value.map(item => (item.id === skill.id ? skill : item))
  } else {
    const builtins = skills.value.filter(item => item.builtin)
    const customs = skills.value.filter(item => !item.builtin)
    skills.value = [...builtins, skill, ...customs]
  }
  status.value = tr('Skill 已保存，下一次生成时生效')
}

function onGithubImported(payload: { skill: CreativeSkill; task: TextTask; setAsDefault: boolean }) {
  githubImporting.value = false
  if (payload.task !== task.value) {
    task.value = payload.task
  } else {
    const builtins = skills.value.filter(item => item.builtin)
    const customs = skills.value.filter(item => !item.builtin && item.id !== payload.skill.id)
    skills.value = [...builtins, payload.skill, ...customs]
    if (payload.setAsDefault) defaultId.value = payload.skill.id
  }
  status.value = payload.setAsDefault
    ? tr('已从 GitHub 安装「{p0}」并设为当前默认 Skill', { p0: payload.skill.name })
    : tr('已从 GitHub 安装 Skill：{p0}', { p0: payload.skill.name })
}

async function setDefault(skill: CreativeSkill) {
  busy.value = true
  error.value = ''
  try {
    await skillsApi.setDefault(task.value, skill.id)
    defaultId.value = skill.id
    status.value = skill.builtin ? tr('已恢复为系统内置默认 Skill') : tr('已设为我的默认 Skill')
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    busy.value = false
  }
}

async function restoreBuiltinDefault() {
  const builtin = skills.value.find(item => item.id === builtinDefaultId.value) ?? skills.value.find(item => item.builtin)
  if (builtin) {
    await setDefault(builtin)
  }
}

async function toggle(skill: CreativeSkill) {
  busy.value = true
  error.value = ''
  try {
    const { data } = await skillsApi.setActive(skill.id, !skill.is_active, skill.version ?? 1)
    skills.value = skills.value.map(item => (item.id === data.id ? data : item))
    if (!data.is_active && defaultId.value === data.id) defaultId.value = builtinDefaultId.value
    status.value = data.is_active ? tr('Skill 已启用') : tr('Skill 已停用')
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    busy.value = false
  }
}

async function removeSkill(skill: CreativeSkill) {
  if (skill.builtin) return
  const ok = await appConfirm({
    title: tr('删除自定义 Skill'),
    message: tr('确认永久删除 Skill「{p0}」吗？删除后无法恢复；若当前为默认 Skill，将自动回退至系统内置默认。', { p0: skill.name }),
    confirmLabel: tr('确认删除'),
    tone: 'danger',
  })
  if (!ok) return
  busy.value = true
  error.value = ''
  try {
    await skillsApi.remove(skill.id)
    skills.value = skills.value.filter(item => item.id !== skill.id)
    if (defaultId.value === skill.id) defaultId.value = builtinDefaultId.value
    status.value = tr('已删除 Skill：{p0}', { p0: skill.name })
  } catch (caught) {
    error.value = (caught as Error).message
  } finally {
    busy.value = false
  }
}

function resetFilters() {
  search.value = ''
  source.value = 'all'
  activeFilter.value = 'all'
  dateRange.value = { startDate: '', endDate: '' }
  sortBy.value = null
  sortOrder.value = null
}
</script>

<template>
  <main class="skills-page">
    <AppPageHeader
      :title="tr('Skill 管理')"
      :subtitle="tr('统一管理故事、剧本、资产、分镜、图像与视频各步骤的中文 Skill 规则包，支持 GitHub 一键下载、在线试运行与 ZIP 导入导出。')"
    >
      <template #badge>
        <AppBadge tone="accent">{{ tr(currentTaskMeta.label) }}</AppBadge>
      </template>
      <template #actions>
        <AppButton
          v-if="defaultId !== builtinDefaultId"
          type="button"
          variant="ghost"
          size="sm"
          :disabled="busy || loading"
          @click="restoreBuiltinDefault"
        >
          <RotateCcw :size="14" aria-hidden="true" />
          {{ tr('恢复内置默认') }}
        </AppButton>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="busy || loading"
          @click="load"
        >
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          {{ tr('刷新') }}
        </AppButton>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="busy || importing"
          @click="githubImporting = true"
        >
          <Download :size="14" aria-hidden="true" />
          {{ tr('从 GitHub 导入') }}
        </AppButton>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :loading="importing"
          :disabled="busy"
          @click="archiveInput?.click()"
        >
          <Upload :size="14" aria-hidden="true" />
          {{ tr('导入 ZIP') }}
        </AppButton>
        <input
          ref="archiveInput"
          type="file"
          accept=".zip,.skill,application/zip"
          hidden
          :aria-label="tr('导入 Skill 压缩包')"
          @change="importArchive"
        />
        <AppButton
          type="button"
          variant="primary"
          size="sm"
          aria-haspopup="dialog"
          :disabled="importing"
          @click="edit()"
        >
          <Plus :size="15" aria-hidden="true" />
          {{ tr('新建 Skill') }}
        </AppButton>
      </template>
    </AppPageHeader>

    <AppStatRibbon
      :items="summaryStats"
      :aria-label="tr('Skill 概览指标')"
      :busy="loading"
    />

    <div class="skills-stage-bar">
      <AppFilterPills
        class="task-tabs"
        :model-value="task"
        :items="taskPillItems"
        :aria-label="tr('Skill 环节分类')"
        @update:model-value="task = $event as TextTask"
      />
    </div>

    <AppDataTableCard
      class="skills-library"
      :aria-labelledby="`${id}-list`"
      :loading="loading"
      :loading-text="tr('正在读取 Skill 列表…')"
      :empty="!visible.length"
      :empty-icon="SlidersHorizontal"
      :empty-title="tr('没有匹配的 Skill')"
      :empty-description="tr('可调整关键词、来源或启用状态筛选，也可以直接新建或导入 Skill。')"
      :table-aria-label="tr('Skill 列表')"
      :show-pagination="false"
    >
      <template #toolbar>
        <div class="toolbar-left">
          <h2 :id="`${id}-list`" class="sr-only">{{ tr(currentTaskMeta.label) }}</h2>
          <AppSearchInput
            v-model="search"
            density="compact"
            class="skills-search"
            :aria-label="tr('搜索 Skill')"
            :placeholder="tr('搜索 Skill 名称或说明…')"
          />
          <AppSelect
            :model-value="source"
            density="compact"
            :options="sourceOptions"
            :ariaLabel="tr('Skill 来源筛选')"
            @update:model-value="source = $event as 'all' | 'builtin' | 'mine'"
          />
          <AppSelect
            v-model="activeFilter"
            density="compact"
            :options="statusOptions"
            :ariaLabel="tr('Skill 状态筛选')"
          />
          <AppDateRangeFilter
            v-model="dateRange"
            density="compact"
            :label="tr('更新')"
            :aria-label="tr('按更新时间筛选')"
          />
          <AppButton
            v-if="hasActiveFilters"
            type="button"
            variant="ghost"
            size="sm"
            class="toolbar-reset-btn"
            @click="resetFilters"
          >
            <RotateCcw :size="13" aria-hidden="true" />
            {{ tr('重置') }}
          </AppButton>
        </div>

        <div class="toolbar-right">
          <AppViewToggle
            v-model="view"
            :aria-label="tr('显示方式')"
            :options="[
              { value: 'table', label: tr('表格'), ariaLabel: tr('表格视图'), icon: List },
              { value: 'cards', label: tr('卡片'), ariaLabel: tr('卡片视图'), icon: LayoutGrid },
            ]"
          />
        </div>
      </template>

      <template v-if="error || status" #banner>
        <div v-if="error" class="feedback-banner is-error" role="alert">
          <span>{{ error }}</span>
          <AppButton type="button" variant="ghost" size="sm" @click="load">{{ tr('重新加载') }}</AppButton>
        </div>
        <div v-else-if="status" class="feedback-banner is-status" role="status">
          <span>{{ status }}</span>
        </div>
      </template>

      <template #emptyActions>
        <AppButton
          v-if="hasActiveFilters"
          type="button"
          variant="secondary"
          size="sm"
          @click="resetFilters"
        >
          {{ tr('重置筛选条件') }}
        </AppButton>
        <AppButton type="button" variant="primary" size="sm" @click="edit()">
          <Plus :size="14" aria-hidden="true" />
          {{ tr('新建 Skill') }}
        </AppButton>
      </template>

      <template v-if="view === 'cards'" #customBody>
        <ul class="skills-cards">
          <li
            v-for="skill in visible"
            :key="skill.id"
            class="skill-card"
            :class="{ 'is-default': skill.id === defaultId, 'is-inactive': !skill.is_active }"
          >
            <div class="card-meta">
              <AppBadge :tone="skill.builtin ? 'neutral' : 'info'">
                {{ skill.builtin ? tr('系统内置') : tr('我的 Skill') }}
              </AppBadge>
              <span v-if="skill.id === defaultId" class="default-tag">{{ tr('默认') }}</span>
              <span v-if="skill.version_label" class="version-chip">{{ skill.version_label }}</span>
              <AppBadge :tone="skill.is_active ? 'success' : 'muted'" class="card-state-badge">
                {{ skill.is_active ? tr('已启用') : tr('已停用') }}
              </AppBadge>
            </div>

            <h3 class="card-title">{{ skill.builtin ? tr(skill.name) : skill.name }}</h3>
            <p class="card-desc">{{ (skill.builtin && skill.description ? tr(skill.description) : skill.description) || tr('暂无说明') }}</p>

            <div class="card-footer">
              <span class="card-updated">{{ formatUpdatedAt(skill.updated_at, skill.builtin) }}</span>
              <SkillRowActions
                :skill="skill"
                :default-id="defaultId"
                :busy="busy"
                :exporting-id="exportingId"
                @edit="edit(skill)"
                @duplicate="duplicateSkill(skill)"
                @export-zip="exportSkillZip(skill)"
                @default="setDefault(skill)"
                @toggle="toggle(skill)"
                @remove="removeSkill(skill)"
              />
            </div>
          </li>
        </ul>
      </template>

      <table class="app-data-table skills-data-table">
        <thead>
          <tr>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="name" :label="tr('Skill 名称与说明')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="builtin" :label="tr('来源')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="is_active" :label="tr('状态')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="updated_at" :label="tr('更新时间')" />
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="skill in visible"
            :key="skill.id"
            :class="{ 'is-row-muted': !skill.is_active }"
          >
            <td>
              <div class="skill-name-cell">
                <div class="skill-name">
                  <span class="skill-name__text">{{ skill.builtin ? tr(skill.name) : skill.name }}</span>
                  <span v-if="skill.id === defaultId" class="default-tag">{{ tr('默认') }}</span>
                  <span v-if="skill.version_label" class="version-chip">{{ skill.version_label }}</span>
                </div>
                <p class="skill-desc">{{ (skill.builtin && skill.description ? tr(skill.description) : skill.description) || tr('暂无说明') }}</p>
              </div>
            </td>
            <td>
              <AppBadge :tone="skill.builtin ? 'neutral' : 'info'">
                {{ skill.builtin ? tr('系统内置') : tr('我的 Skill') }}
              </AppBadge>
            </td>
            <td>
              <AppBadge :tone="skill.is_active ? 'success' : 'muted'">
                {{ skill.is_active ? tr('已启用') : tr('已停用') }}
              </AppBadge>
            </td>
            <td class="cell-time">{{ formatUpdatedAt(skill.updated_at, skill.builtin) }}</td>
            <td class="col-actions">
              <SkillRowActions
                :skill="skill"
                :default-id="defaultId"
                :busy="busy"
                :exporting-id="exportingId"
                @edit="edit(skill)"
                @duplicate="duplicateSkill(skill)"
                @export-zip="exportSkillZip(skill)"
                @default="setDefault(skill)"
                @toggle="toggle(skill)"
                @remove="removeSkill(skill)"
              />
            </td>
          </tr>
        </tbody>
      </table>
    </AppDataTableCard>

    <SkillEditorDialog
      v-if="editing"
      :task="task"
      :source="selected"
      :initial-draft="imported"
      @close="closeEditor"
      @saved="saved"
    />

    <GithubSkillImportDialog
      v-if="githubImporting"
      :task="task"
      @close="githubImporting = false"
      @imported="onGithubImported"
    />
  </main>
</template>

<style scoped>
.skills-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.skills-page :deep(.app-page-header) {
  margin-bottom: 0;
}

.skills-stage-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.toolbar-right {
  margin-left: auto;
}

.toolbar-reset-btn {
  height: 34px;
  padding: 0 10px;
}

.skills-search {
  flex: 0 1 210px;
  min-width: 180px;
  max-width: 225px;
}

.feedback-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 12px;
  border-radius: 9px;
  font-size: 12.5px;
}

.feedback-banner.is-error {
  color: #dc2626;
  background: color-mix(in srgb, #ef4444 10%, var(--app-surface));
  border: 1px solid color-mix(in srgb, #ef4444 26%, var(--app-border));
}

.feedback-banner.is-status {
  color: var(--app-accent);
  background: color-mix(in srgb, var(--app-accent-soft) 65%, var(--app-surface));
  border: 1px solid color-mix(in srgb, var(--app-accent) 24%, var(--app-border));
}

.skill-name-cell {
  max-width: 540px;
}

.skill-name {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.skill-name__text {
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 650;
}

.skill-desc {
  margin: 4px 0 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.default-tag {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 650;
  white-space: nowrap;
}

.version-chip {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  color: var(--app-text-muted);
  background: var(--app-surface-muted);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
}

.cell-time {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.skills-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(320px, 100%), 1fr));
  gap: 14px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.skill-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  background: var(--app-surface);
  transition: border-color 150ms ease, box-shadow 150ms ease, transform 150ms ease;
}

.skill-card:hover {
  border-color: var(--app-border-strong);
  box-shadow: 0 8px 22px rgb(15 23 42 / 6%);
  transform: translateY(-1px);
}

.skill-card.is-default {
  border-color: color-mix(in srgb, var(--app-accent) 42%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent-soft) 18%, var(--app-surface));
}

.skill-card.is-inactive {
  opacity: 0.72;
}

.card-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.card-state-badge {
  margin-left: auto;
}

.card-title {
  margin: 2px 0 0;
  color: var(--app-text);
  font-size: 15px;
  font-weight: 680;
  line-height: 1.35;
}

.card-desc {
  flex: 1 1 auto;
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.55;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.card-footer {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--app-border);
}

.card-updated {
  color: var(--app-text-muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.is-spinning {
  animation: skill-spin 900ms linear infinite;
}

@keyframes skill-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .skills-page {
    padding: 18px 16px 40px;
  }

  .toolbar-right {
    width: 100%;
    margin-left: 0;
  }

  .skills-search {
    flex: 1 1 180px;
    max-width: none;
  }
}
</style>
