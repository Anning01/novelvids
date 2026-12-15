import { tr } from '@/i18n'
import { projectKind, projectKindLabel, projectNumber, projectRuntime, projectSourceLabel } from '@/shared/projectOverview'
import { projectSource, readShortDramaSettings } from '@/shared/shortDramaProject'
import type { DubbingTaskItem, ErasureKind, ErasureTaskItem, ProjectOverviewItem } from '@/types'
import { TaskStatusEnum } from '@/types'

export type CreationViewMode = 'cards' | 'table'
export type MediaOrientation = 'landscape' | 'portrait' | 'square' | 'ultrawide'
export type StandardAspectKey = '9:16' | '3:4' | '1:1' | '4:3' | '16:9' | '21:9'

export type UnifiedWorkItem =
  | { kind: 'project'; key: string; project: ProjectOverviewItem }
  | { kind: 'erasure'; key: string; task: ErasureTaskItem }
  | { kind: 'dubbing'; key: string; task: DubbingTaskItem }

/**
 * Strictly returns ONLY the project's real cover (or for standalone clips, its single clip output).
 * Never substitutes arbitrary project assets or storyboard frames as a project cover.
 */
export function resolveProjectCoverSources(project: ProjectOverviewItem): {
  primary: string | null
  fallback: string | null
} {
  const source = projectSource(project)
  if (source === 'clip') {
    const primary = project.clip?.thumbnail || project.clip?.preview || project.cover_thumbnail || project.cover || null
    const fallback = project.clip?.preview || project.cover || null
    return { primary, fallback }
  }
  const primary = project.cover_thumbnail || project.cover || null
  const fallback = project.cover || null
  return { primary, fallback }
}

export function parseRatioDimensions(raw?: string | null): { w: number; h: number } | null {
  if (!raw) return null
  const match = /^(\d+(?:\.\d+)?)\s*[:×xX/]\s*(\d+(?:\.\d+)?)$/.exec(raw.trim())
  if (!match) return null
  const w = Number(match[1])
  const h = Number(match[2])
  if (!Number.isFinite(w) || !Number.isFinite(h) || w <= 0 || h <= 0) return null
  return { w, h }
}

export function classifyAspectRatio(w: number, h: number): {
  orientation: MediaOrientation
  standardKey: StandardAspectKey
  glyphWidth: number
  glyphHeight: number
} {
  const r = w / h
  if (r <= 0.65) {
    return { orientation: 'portrait', standardKey: '9:16', glyphWidth: 7, glyphHeight: 12 }
  }
  if (r < 0.92) {
    return { orientation: 'portrait', standardKey: '3:4', glyphWidth: 9, glyphHeight: 12 }
  }
  if (r <= 1.12) {
    return { orientation: 'square', standardKey: '1:1', glyphWidth: 10, glyphHeight: 10 }
  }
  if (r <= 1.52) {
    return { orientation: 'landscape', standardKey: '4:3', glyphWidth: 12, glyphHeight: 9 }
  }
  if (r <= 2.05) {
    return { orientation: 'landscape', standardKey: '16:9', glyphWidth: 14, glyphHeight: 8 }
  }
  return { orientation: 'ultrawide', standardKey: '21:9', glyphWidth: 16, glyphHeight: 7 }
}

/**
 * Determines how a real image of aspect ratio `r = width / height` should be framed inside
 * our balanced `3:2` (`1.50`) card stage:
 * - `'bleed'`: 4:3 (1.33) to 16:9 (1.78) — close to 3:2, fills the stage edge-to-edge cleanly.
 * - `'portrait'`: 9:16 (0.56), 3:4 (0.75), 1:1 (1.0) — upright uncropped poster over soft frosted glass.
 * - `'letterbox'`: 21:9 (2.33) — full-width uncropped cinema frame over soft frosted glass.
 */
export function resolveStageImageFitMode(ratioValue: number): 'bleed' | 'portrait' | 'letterbox' {
  if (ratioValue < 1.22) return 'portrait'
  if (ratioValue > 1.95) return 'letterbox'
  return 'bleed'
}

export function resolveProjectAspectMeta(project: ProjectOverviewItem): {
  orientation: MediaOrientation
  standardKey: StandardAspectKey | null
  ratioLabel: string
  ratioCss: string
  ratioValue: number
  glyphWidth: number
  glyphHeight: number
} {
  const settings = readShortDramaSettings(project)
  const source = projectSource(project)
  const rawRatio = settings.aspectRatio || (source === 'remake' ? project.remake?.source_resolution : null)
  const dims = parseRatioDimensions(rawRatio)
  if (dims) {
    const classified = classifyAspectRatio(dims.w, dims.h)
    const ratioLabel = settings.aspectRatio || classified.standardKey
    return {
      ...classified,
      ratioLabel,
      ratioCss: `${dims.w} / ${dims.h}`,
      ratioValue: dims.w / dims.h,
    }
  }
  return {
    orientation: 'landscape',
    standardKey: null,
    ratioLabel: '',
    ratioCss: '16 / 9',
    ratioValue: 16 / 9,
    glyphWidth: 14,
    glyphHeight: 8,
  }
}

export function resolveErasureAspectMeta(task: Pick<ErasureTaskItem | DubbingTaskItem, 'source_width' | 'source_height'>) {
  if (task.source_width > 0 && task.source_height > 0) {
    const classified = classifyAspectRatio(task.source_width, task.source_height)
    return {
      ...classified,
      ratioValue: task.source_width / task.source_height,
    }
  }
  return {
    orientation: 'landscape' as MediaOrientation,
    standardKey: '16:9' as StandardAspectKey,
    glyphWidth: 14,
    glyphHeight: 8,
    ratioValue: 16 / 9,
  }
}

export function matchesAspectFilter(
  filterValue: string,
  meta: { orientation: MediaOrientation; standardKey: StandardAspectKey | null },
): boolean {
  if (!filterValue || filterValue === 'all') return true
  if (filterValue === 'portrait') return meta.orientation === 'portrait'
  if (filterValue === 'landscape') return meta.orientation === 'landscape' || meta.orientation === 'ultrawide'
  return meta.standardKey === filterValue
}

export function resolveProjectSpecBadges(project: ProjectOverviewItem): string {
  const settings = readShortDramaSettings(project)
  const source = projectSource(project)
  const aspectMeta = resolveProjectAspectMeta(project)
  if (source === 'clip') {
    return [aspectMeta.ratioLabel, project.clip?.resolution || settings.resolution?.toUpperCase()].filter(Boolean).join(' · ')
  }
  if (source === 'remake') {
    return [aspectMeta.ratioLabel || project.remake?.source_resolution, settings.resolution?.toUpperCase()].filter(Boolean).join(' · ')
  }
  return [aspectMeta.ratioLabel, settings.resolution?.toUpperCase()].filter(Boolean).join(' · ')
}

export function resolveProjectSubtitle(project: ProjectOverviewItem): string {
  const source = projectSource(project)
  const specs = resolveProjectSpecBadges(project)
  if (source === 'clip') {
    const format = project.clip?.kind && ({ gif: tr('GIF 动图'), image: tr('图片'), video: tr('视频') })[project.clip.kind]
    return [format || tr('单次生成'), specs].filter(Boolean).join(' · ')
  }
  if (source === 'remake') {
    const filename = project.remake?.source_filename?.trim()
    const showOrigin = filename && filename !== project.name ? filename : tr('视频拆解与翻拍')
    return [showOrigin, specs].filter(Boolean).join(' · ')
  }
  return [projectKindLabel(project), specs].filter(Boolean).join(' · ')
}

export function resolveProjectStateLabel(project: ProjectOverviewItem): string {
  const source = projectSource(project)
  if (project.production.state === 'ready') {
    return source === 'clip' ? tr('已有结果') : tr('已有作品')
  }
  if (project.production.state === 'in_progress') return tr('制作中')
  return tr('未开始')
}

export function resolveSeriesStageSummary(project: ProjectOverviewItem): string {
  const p = project.production
  if (p.latest_episode_number !== null) {
    return tr('最近完成：第 {p0} 集', { p0: p.latest_episode_number })
  }
  if (p.pending_composition_count) {
    return tr('待合成 {p0} 集', { p0: p.pending_composition_count })
  }
  if (p.shot_count) {
    return tr('{p0} / {p1} 个分镜视频就绪', { p0: p.completed_shot_count, p1: p.shot_count })
  }
  return tr('尚未开始视频制作')
}

export function resolveTableProgressSummary(project: ProjectOverviewItem): {
  headline: string
  subline: string
  ratio: number | null
} {
  const source = projectSource(project)
  const p = project.production
  if (source === 'remake') {
    const srcTotal = project.remake?.source_count ?? 0
    const srcDone = project.remake?.analyzed_count ?? 0
    const shotTotal = p.shot_count
    const shotDone = p.completed_shot_count
    const denom = srcTotal + shotTotal
    const ratio = denom > 0 ? Math.min(1, (srcDone + shotDone) / denom) : null
    return {
      headline: `${tr('原片拆解')} ${srcDone}/${srcTotal} · ${tr('分镜视频')} ${shotDone}/${shotTotal}`,
      subline: project.remake?.source_duration_seconds
        ? `${tr('原片时长')} ${project.remake.source_duration_seconds.toFixed(1)}s`
        : tr('重制工作流'),
      ratio,
    }
  }
  if (source === 'clip') {
    const format = project.clip?.kind && ({ gif: tr('GIF 动图'), image: tr('图片'), video: tr('视频') })[project.clip.kind]
    const res = project.clip?.resolution || readShortDramaSettings(project).resolution?.toUpperCase() || ''
    return {
      headline: [format || tr('单次创作'), res].filter(Boolean).join(' · '),
      subline: p.state === 'ready' ? tr('生成已完成') : p.state === 'in_progress' ? tr('正在生成') : tr('草稿待生成'),
      ratio: p.state === 'ready' ? 1 : p.state === 'in_progress' ? 0.5 : 0,
    }
  }
  const rt = projectRuntime(p.finished_seconds ?? 0, p.unknown_finished_duration_count ?? 0)
  const episodeHeadline = p.completed_episode_count > 0
    ? `${tr('已完成 {p0} 集', { p0: projectNumber(p.completed_episode_count) })} · ${rt.value}${rt.unit}`
    : resolveSeriesStageSummary(project)
  const ratio = p.shot_count > 0 ? Math.min(1, p.completed_shot_count / p.shot_count) : (p.completed_episode_count > 0 ? 1 : null)
  return {
    headline: episodeHeadline,
    subline: `${projectNumber(p.chapter_count)} ${tr('章')} · ${projectNumber(p.asset_count)} ${tr('资产')}${p.shot_count ? ` · ${projectNumber(p.shot_count)} ${tr('镜头')}` : ''}`,
    ratio,
  }
}

export function matchesProjectSearch(project: ProjectOverviewItem, keyword: string): boolean {
  if (!keyword) return true
  const settings = readShortDramaSettings(project)
  const source = projectSource(project)
  const aspectMeta = resolveProjectAspectMeta(project)
  const orientWord = aspectMeta.orientation === 'portrait'
    ? '竖屏 portrait'
    : aspectMeta.orientation === 'ultrawide'
      ? '超宽屏 横屏 ultrawide landscape'
      : aspectMeta.orientation === 'landscape'
        ? '横屏 landscape'
        : '方图 square'
  const haystack = [
    project.name,
    projectSourceLabel(source),
    projectKindLabel(project),
    projectKind(project),
    settings.aspectRatio,
    aspectMeta.standardKey,
    settings.resolution,
    orientWord,
    project.clip?.resolution,
    project.remake?.source_filename,
    ...(project.tags ?? []),
  ]
    .filter(Boolean)
    .join(' ')
    .toLocaleLowerCase()
  return haystack.includes(keyword)
}

export function erasureKindLabel(kind: ErasureKind): string {
  if (kind === 'remove_watermark') return tr('AI去水印')
  if (kind === 'remove_subtitles') return tr('AI去字幕')
  if (kind === 'enhance_video') return tr('视频增强')
  return tr('音频增强')
}

export function isErasureTaskDraft(task: { stage?: string | null }): boolean {
  return task.stage === 'draft'
}

export function erasureTaskStatusLabel(
  task: { status: number; stage?: string | null },
  fallback: (status?: number) => string,
): string {
  if (isErasureTaskDraft(task)) return tr('待确认提示词')
  return fallback(task.status)
}

export function isErasureTaskActive(task: { status: number; stage?: string | null }): boolean {
  if (isErasureTaskDraft(task)) return false
  return task.status === TaskStatusEnum.PENDING || task.status === TaskStatusEnum.PROCESSING || task.status === TaskStatusEnum.QUEUED
}

export function isDubbingTaskActive(task: Pick<DubbingTaskItem, 'status'>): boolean {
  return task.status === TaskStatusEnum.PENDING || task.status === TaskStatusEnum.PROCESSING || task.status === TaskStatusEnum.QUEUED
}
