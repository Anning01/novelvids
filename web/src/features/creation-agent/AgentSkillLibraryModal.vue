<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  Blocks,
  BookOpenText,
  Check,
  Clapperboard,
  Film,
  Image as ImageIcon,
  LoaderCircle,
  Search,
  Settings2,
  Sparkles,
  Video,
} from 'lucide-vue-next'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { skillsApi, type CreativeSkill, type TextTask } from './skillsApi'

const ALL_TASKS: TextTask[] = ['story', 'screenplay', 'assets', 'storyboard', 'image', 'video']

const props = defineProps<{
  open: boolean
  activeTask: TextTask | null
  selectedSkillId?: number
  disabled?: boolean
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  select: [payload: { skill: CreativeSkill; task: TextTask }]
  clear: []
}>()

const search = ref('')
const viewTab = ref<'all' | 'pinned' | 'custom'>('all')
const taskFilter = ref<TextTask | 'all'>('all')
const loading = ref(false)
const error = ref('')
const savingId = ref<number | null>(null)
const skillsByTask = ref<Record<TextTask, CreativeSkill[]>>({
  story: [],
  screenplay: [],
  assets: [],
  storyboard: [],
  image: [],
  video: [],
})
const defaultByTask = ref<Partial<Record<TextTask, number>>>({})
const searchInput = ref<HTMLInputElement | null>(null)

const taskDefinitions = computed(() => [
  { key: 'story' as const, label: tr('故事分析'), icon: Sparkles },
  { key: 'screenplay' as const, label: tr('剧本改编'), icon: BookOpenText },
  { key: 'assets' as const, label: tr('资产设定'), icon: Settings2 },
  { key: 'storyboard' as const, label: tr('分镜设计'), icon: Clapperboard },
  { key: 'image' as const, label: tr('图像制作'), icon: ImageIcon },
  { key: 'video' as const, label: tr('视频生成'), icon: Video },
])

function taskLabel(task: TextTask): string {
  return taskDefinitions.value.find(item => item.key === task)?.label ?? task
}

const allSkills = computed<CreativeSkill[]>(() =>
  ALL_TASKS.flatMap(task => (skillsByTask.value[task] || []).filter(skill => skill.is_active)),
)

const activeEffectiveTask = computed(() => props.activeTask)

function isSkillSelected(skill: CreativeSkill): boolean {
  if (props.selectedSkillId !== undefined) {
    return skill.id === props.selectedSkillId && (!activeEffectiveTask.value || skill.task === activeEffectiveTask.value)
  }
  return Boolean(activeEffectiveTask.value && skill.task === activeEffectiveTask.value && skill.id === defaultByTask.value[skill.task])
}

const pinnedSkills = computed(() => allSkills.value.filter(isSkillSelected))
const customSkills = computed(() => allSkills.value.filter(skill => !skill.builtin))

const taskCounts = computed(() =>
  Object.fromEntries(ALL_TASKS.map(task => [
    task,
    (skillsByTask.value[task] || []).filter(skill => skill.is_active).length,
  ])) as Record<TextTask, number>,
)

const visibleSkills = computed(() => {
  const kw = search.value.trim().toLocaleLowerCase()
  const base = viewTab.value === 'pinned'
    ? pinnedSkills.value
    : viewTab.value === 'custom'
      ? customSkills.value
      : allSkills.value

  return base.filter(skill => {
    if (viewTab.value === 'all' && taskFilter.value !== 'all' && skill.task !== taskFilter.value) return false
    if (!kw) return true
    const haystack = `${skill.name} ${skill.description || ''} ${taskLabel(skill.task)}`.toLocaleLowerCase()
    return haystack.includes(kw)
  })
})

async function loadCatalog() {
  loading.value = true
  error.value = ''
  const tasksToLoad: TextTask[] = props.activeTask
    ? [props.activeTask, ...ALL_TASKS.filter(t => t !== props.activeTask)]
    : ALL_TASKS
  try {
    const responses = await Promise.allSettled(tasksToLoad.map(async task => ({
      task,
      res: await skillsApi.list(task),
    })))
    const nextSkills = { ...skillsByTask.value }
    const nextDefaults = { ...defaultByTask.value }
    let anyLoaded = false
    let firstErr = ''
    for (const entry of responses) {
      if (entry.status === 'fulfilled') {
        anyLoaded = true
        nextSkills[entry.value.task] = entry.value.res.data.items
        nextDefaults[entry.value.task] = entry.value.res.data.default_skill_id
      } else if (!firstErr) {
        firstErr = entry.reason instanceof Error ? entry.reason.message : tr('读取技能列表失败')
      }
    }
    skillsByTask.value = nextSkills
    defaultByTask.value = nextDefaults
    if (!anyLoaded && firstErr) error.value = firstErr
  } finally {
    loading.value = false
  }
}

async function toggleSkill(skill: CreativeSkill) {
  if (props.disabled || savingId.value !== null) return
  if (isSkillSelected(skill) && props.selectedSkillId !== undefined) {
    emit('clear')
    return
  }
  savingId.value = skill.id
  error.value = ''
  try {
    if (defaultByTask.value[skill.task] !== skill.id) {
      await skillsApi.setDefault(skill.task, skill.id)
      defaultByTask.value = { ...defaultByTask.value, [skill.task]: skill.id }
    }
    emit('select', { skill, task: skill.task })
    notice.success(tr('已选用技能：{p0}', { p0: skill.name }))
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : tr('切换默认技能失败')
  } finally {
    savingId.value = null
  }
}

function selectView(next: 'all' | 'pinned' | 'custom') {
  viewTab.value = next
  if (next !== 'all') taskFilter.value = 'all'
}

function selectTaskCategory(task: TextTask | 'all') {
  viewTab.value = 'all'
  taskFilter.value = task
}

function close() {
  emit('update:open', false)
}

function onWindowKeydown(event: KeyboardEvent) {
  if (props.open && event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close()
  }
}

watch(() => props.open, isOpen => {
  if (isOpen) {
    search.value = ''
    viewTab.value = 'all'
    taskFilter.value = props.activeTask ?? 'all'
    void loadCatalog()
    void nextTick(() => searchInput.value?.focus())
    window.addEventListener('keydown', onWindowKeydown, true)
  } else {
    window.removeEventListener('keydown', onWindowKeydown, true)
  }
}, { immediate: true })

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onWindowKeydown, true)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="agent-skill-modal">
      <div
        v-if="open"
        class="agent-skill-modal-backdrop"
        data-agent-skill-library-modal="true"
        @pointerdown.self="close"
      >
        <div class="agent-skill-modal-frame">
          <button
            type="button"
            class="agent-skill-modal-close"
            :aria-label="tr('关闭技能库')"
            @click="close"
          >
            <kbd>ESC</kbd>
            <span>{{ tr('关闭') }}</span>
          </button>

          <section
            class="agent-skill-library-shell"
            role="dialog"
            aria-modal="true"
            :aria-label="tr('技能库')"
          >
            <aside class="agent-skill-library-sidebar">
              <label class="agent-skill-library-search">
                <Search :size="15" aria-hidden="true" />
                <input
                  ref="searchInput"
                  v-model="search"
                  type="search"
                  :placeholder="tr('搜索技能…')"
                  :aria-label="tr('搜索技能')"
                />
              </label>

              <nav class="agent-skill-library-nav" :aria-label="tr('技能分类')">
                <div class="agent-skill-library-group">
                  <div class="agent-skill-library-heading">{{ tr('我的技能') }}</div>
                  <button
                    type="button"
                    class="agent-skill-library-tab"
                    :class="{ 'is-active': viewTab === 'all' && taskFilter === 'all' }"
                    :aria-pressed="viewTab === 'all' && taskFilter === 'all'"
                    @click="selectTaskCategory('all')"
                  >
                    {{ tr('全部技能') }}
                    <span>{{ allSkills.length }}</span>
                  </button>
                  <button
                    type="button"
                    class="agent-skill-library-tab"
                    :class="{ 'is-active': viewTab === 'pinned' }"
                    :aria-pressed="viewTab === 'pinned'"
                    @click="selectView('pinned')"
                  >
                    {{ tr('当前已启用') }}
                    <span>{{ pinnedSkills.length }}</span>
                  </button>
                  <button
                    type="button"
                    class="agent-skill-library-tab"
                    :class="{ 'is-active': viewTab === 'custom' }"
                    :aria-pressed="viewTab === 'custom'"
                    @click="selectView('custom')"
                  >
                    {{ tr('自定义技能') }}
                    <span>{{ customSkills.length }}</span>
                  </button>
                </div>

                <div class="agent-skill-library-group">
                  <div class="agent-skill-library-heading">{{ tr('短剧工序') }}</div>
                  <button
                    v-for="cat in taskDefinitions"
                    :key="cat.key"
                    type="button"
                    class="agent-skill-library-tab has-icon"
                    :class="{ 'is-active': viewTab === 'all' && taskFilter === cat.key }"
                    :aria-pressed="viewTab === 'all' && taskFilter === cat.key"
                    @click="selectTaskCategory(cat.key)"
                  >
                    <component :is="cat.icon" :size="15" aria-hidden="true" />
                    {{ cat.label }}
                    <span>{{ taskCounts[cat.key] || 0 }}</span>
                  </button>
                </div>
              </nav>
            </aside>

            <div class="agent-skill-library-content">
              <header class="agent-skill-library-header">
                <div class="agent-skill-library-title">
                  <h2>{{ tr('技能库') }}</h2>
                  <span v-if="activeTask" class="agent-skill-library-phase">
                    <Film :size="12" aria-hidden="true" />
                    {{ tr('当前工序') }} · {{ taskLabel(activeTask) }}
                  </span>
                </div>
                <button
                  type="button"
                  class="agent-skill-library-count"
                  @click="selectView('pinned')"
                >
                  {{ tr('已启用') }} <strong>{{ pinnedSkills.length }}</strong>
                </button>
              </header>

              <p v-if="error" class="agent-skill-library-error" role="alert">{{ error }}</p>

              <div class="agent-skill-library-list" :aria-busy="loading">
                <article
                  v-for="skill in visibleSkills"
                  :key="`${skill.task}:${skill.id}`"
                  class="agent-skill-card"
                  :class="{ 'is-selected': isSkillSelected(skill) }"
                >
                  <div class="agent-skill-card__top">
                    <span class="agent-skill-card__category">{{ taskLabel(skill.task) }}</span>
                    <span v-if="defaultByTask[skill.task] === skill.id" class="agent-skill-card__default">
                      {{ tr('默认') }}
                    </span>
                  </div>

                  <div class="agent-skill-card__title-row">
                    <h3 :title="skill.name">{{ skill.builtin ? tr(skill.name) : skill.name }}</h3>
                    <button
                      type="button"
                      class="agent-skill-card__action"
                      :class="{ 'is-selected': isSkillSelected(skill) }"
                      :disabled="disabled || savingId !== null"
                      :aria-pressed="isSkillSelected(skill)"
                      @click="toggleSkill(skill)"
                    >
                      <LoaderCircle v-if="savingId === skill.id" :size="13" class="is-spin" aria-hidden="true" />
                      <Check v-else-if="isSkillSelected(skill)" :size="13" aria-hidden="true" />
                      <span>{{ isSkillSelected(skill) ? tr('已启用') : tr('选用') }}</span>
                    </button>
                  </div>

                  <div class="agent-skill-card__meta">
                    <span>{{ skill.builtin ? tr('猫影官方') : tr('我的技能') }}</span>
                    <template v-if="skill.version_label">
                      <span aria-hidden="true">·</span>
                      <span>{{ skill.version_label }}</span>
                    </template>
                  </div>

                  <p :title="skill.description || tr('按当前工序规范引导 Agent 完成创作与修改。')">
                    {{ skill.description || tr('按当前工序规范引导 Agent 完成创作与修改。') }}
                  </p>
                </article>

                <div v-if="loading && !visibleSkills.length" class="agent-skill-library-state">
                  <LoaderCircle :size="20" class="is-spin" aria-hidden="true" />
                  <span>{{ tr('正在读取技能…') }}</span>
                </div>

                <div v-else-if="!loading && !visibleSkills.length" class="agent-skill-library-state">
                  <Blocks :size="24" aria-hidden="true" />
                  <span>{{ search ? tr('没有找到匹配的技能') : tr('当前分类暂无可用技能') }}</span>
                </div>
              </div>

              <footer class="agent-skill-library-footer">
                <span>{{ tr('共 {p0} 个技能', { p0: visibleSkills.length }) }}</span>
                <span>{{ tr('选用后自动作为该工序默认技能，也可在输入框输入 / 快速唤出') }}</span>
              </footer>
            </div>
          </section>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.agent-skill-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: grid;
  place-items: center;
  padding: 52px 20px 24px;
  background: rgb(8 10 18 / 56%);
}

.agent-skill-modal-frame {
  position: relative;
  width: min(920px, 100%);
}

.agent-skill-modal-close {
  position: absolute;
  top: -38px;
  left: 6px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 30px;
  padding: 0 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #f4f5f8;
  font-size: 13px;
  cursor: pointer;
}

.agent-skill-modal-close kbd {
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--app-accent, #7c5cf6);
  color: #fff;
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
}

.agent-skill-library-shell {
  --skill-surface-soft: color-mix(in srgb, var(--app-text) 4.5%, transparent);
  --skill-surface-hover: color-mix(in srgb, var(--app-text) 8%, transparent);
  --skill-caption: color-mix(in srgb, var(--app-text) 56%, var(--app-surface));
  display: grid;
  grid-template-columns: 196px minmax(0, 1fr);
  height: min(640px, 74dvh);
  max-height: calc(100dvh - 96px);
  overflow: hidden;
  border-radius: 26px;
  background: var(--app-surface);
  color: var(--app-text);
  box-shadow: 0 28px 90px rgb(0 0 0 / 38%);
}

.agent-skill-library-sidebar {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  min-height: 0;
  margin: 20px 0;
  padding: 0 14px;
  border-right: 1px solid color-mix(in srgb, var(--app-text) 8%, transparent);
}

.agent-skill-library-search {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
  height: 38px;
  padding: 0 13px;
  border-radius: 999px;
  background: var(--skill-surface-soft);
  color: var(--skill-caption);
}

.agent-skill-library-search input {
  width: 100%;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--app-text);
  font-size: 13px;
}

.agent-skill-library-search input::placeholder {
  color: var(--skill-caption);
}

.agent-skill-library-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.agent-skill-library-group {
  display: grid;
  gap: 3px;
}

.agent-skill-library-group + .agent-skill-library-group {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid color-mix(in srgb, var(--app-text) 8%, transparent);
}

.agent-skill-library-heading {
  padding: 0 10px 4px;
  color: var(--skill-caption);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.agent-skill-library-tab {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 36px;
  padding: 6px 10px;
  border: 0;
  border-radius: 11px;
  background: transparent;
  color: var(--skill-caption);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.agent-skill-library-tab:not(.has-icon)::before {
  content: '';
  width: 4px;
  height: 4px;
  flex: none;
  border-radius: 999px;
  background: currentColor;
  opacity: 0.4;
}

.agent-skill-library-tab span {
  margin-left: auto;
  color: var(--skill-caption);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.agent-skill-library-tab:hover {
  background: var(--skill-surface-hover);
  color: var(--app-text);
}

.agent-skill-library-tab.is-active {
  background: var(--skill-surface-soft);
  color: var(--app-text);
  font-weight: 600;
}

.agent-skill-library-tab.is-active::before {
  opacity: 1;
}

.agent-skill-library-content {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.agent-skill-library-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 20px 24px 12px;
}

.agent-skill-library-title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.agent-skill-library-title h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.agent-skill-library-phase {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 9px;
  border-radius: 999px;
  background: var(--skill-surface-soft);
  color: var(--skill-caption);
  font-size: 11.5px;
}

.agent-skill-library-count {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 12px;
  border: 0;
  border-radius: 999px;
  background: var(--skill-surface-soft);
  color: var(--skill-caption);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.agent-skill-library-count strong {
  color: var(--app-text);
  font-variant-numeric: tabular-nums;
}

.agent-skill-library-count:hover {
  background: var(--skill-surface-hover);
  color: var(--app-text);
}

.agent-skill-library-error {
  margin: 0 24px 10px;
  padding: 8px 12px;
  border-radius: 10px;
  background: color-mix(in srgb, #ef4444 12%, transparent);
  color: #ef4444;
  font-size: 12px;
}

.agent-skill-library-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  align-content: start;
  gap: 12px;
  padding: 4px 24px 16px;
}

.agent-skill-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 156px;
  padding: 18px;
  border-radius: 20px;
  background: var(--skill-surface-soft);
  transition: background-color 0.15s ease, outline-color 0.15s ease;
}

.agent-skill-card:hover {
  background: var(--skill-surface-hover);
}

.agent-skill-card.is-selected {
  outline: 1.5px solid color-mix(in srgb, var(--app-accent) 62%, transparent);
  outline-offset: -1.5px;
  background: color-mix(in srgb, var(--app-accent) 7%, var(--skill-surface-soft));
}

.agent-skill-card__top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.agent-skill-card__category {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 6px;
  background: var(--skill-surface-hover);
  color: var(--skill-caption);
  font-size: 11px;
  font-weight: 500;
}

.agent-skill-card__default {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  background: color-mix(in srgb, var(--app-accent) 14%, transparent);
  color: var(--app-accent);
  font-size: 11px;
  font-weight: 550;
}

.agent-skill-card__title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.agent-skill-card__title-row h3 {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15px;
  font-weight: 620;
  line-height: 1.4;
}

.agent-skill-card__action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  flex: none;
  min-width: 64px;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: var(--skill-surface-hover);
  color: var(--app-text);
  font: inherit;
  font-size: 12px;
  font-weight: 540;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.agent-skill-card__action:hover:not(:disabled) {
  background: color-mix(in srgb, var(--app-text) 14%, transparent);
}

.agent-skill-card__action.is-selected {
  background: color-mix(in srgb, var(--app-accent) 18%, transparent);
  color: var(--app-accent);
}

.agent-skill-card__action:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.agent-skill-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--skill-caption);
  font-size: 11.5px;
}

.agent-skill-card > p {
  margin: 2px 0 0;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: var(--skill-caption);
  font-size: 12.5px;
  line-height: 1.6;
}

.agent-skill-library-state {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 220px;
  color: var(--skill-caption);
  font-size: 13px;
}

.agent-skill-library-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 8px 24px;
  border-top: 1px solid color-mix(in srgb, var(--app-text) 8%, transparent);
  color: var(--skill-caption);
  font-size: 11.5px;
}

.is-spin {
  animation: skill-spin 1s linear infinite;
}

@keyframes skill-spin {
  to {
    transform: rotate(360deg);
  }
}

.agent-skill-modal-enter-active,
.agent-skill-modal-leave-active {
  transition: opacity 0.18s ease;
}

.agent-skill-modal-enter-active .agent-skill-library-shell,
.agent-skill-modal-leave-active .agent-skill-library-shell {
  transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.18s ease;
}

.agent-skill-modal-enter-from,
.agent-skill-modal-leave-to {
  opacity: 0;
}

.agent-skill-modal-enter-from .agent-skill-library-shell,
.agent-skill-modal-leave-to .agent-skill-library-shell {
  transform: scale(0.96) translateY(8px);
}

@media (max-width: 680px) {
  .agent-skill-library-shell {
    grid-template-columns: 1fr;
    height: min(680px, 82dvh);
  }
  .agent-skill-library-sidebar {
    margin: 14px 14px 0;
    padding: 0 0 10px;
    border-right: 0;
    border-bottom: 1px solid color-mix(in srgb, var(--app-text) 8%, transparent);
  }
  .agent-skill-library-nav {
    flex-direction: row;
    overflow-x: auto;
  }
  .agent-skill-library-group {
    display: flex;
    gap: 4px;
  }
  .agent-skill-library-group + .agent-skill-library-group {
    margin-top: 0;
    padding-top: 0;
    border-top: 0;
  }
  .agent-skill-library-heading {
    display: none;
  }
}
</style>
