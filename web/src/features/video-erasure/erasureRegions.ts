import type {
  ErasureKind,
  ErasureMode,
  ErasureParams,
  ErasureRegion,
  ErasureRegionRole,
} from '@/types'

export const MAX_REGIONS_PER_ROLE = 20
export const MIN_REGION_SIZE = 0.02

export type RegionHandle = 'move' | 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w'

export interface NormalizedBox {
  x: number
  y: number
  width: number
  height: number
}

export interface EditorRegion extends NormalizedBox {
  id: string
  role: ErasureRegionRole
  start_ms?: number
  end_ms?: number
}

export interface RegionPreset {
  id: string
  label: string
  role: ErasureRegionRole
  box: NormalizedBox
}

function round4(value: number): number {
  return Math.round(value * 10000) / 10000
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

export function clampNormalizedBox(box: NormalizedBox): NormalizedBox {
  const x = clamp(box.x, 0, 1 - MIN_REGION_SIZE)
  const y = clamp(box.y, 0, 1 - MIN_REGION_SIZE)
  const width = clamp(box.width, MIN_REGION_SIZE, 1 - x)
  const height = clamp(box.height, MIN_REGION_SIZE, 1 - y)
  return {
    x: round4(x),
    y: round4(y),
    width: round4(width),
    height: round4(height),
  }
}

export function boxFromPoints(x1: number, y1: number, x2: number, y2: number): NormalizedBox {
  const left = clamp(Math.min(x1, x2), 0, 1 - MIN_REGION_SIZE)
  const top = clamp(Math.min(y1, y2), 0, 1 - MIN_REGION_SIZE)
  const right = clamp(Math.max(x1, x2), left + MIN_REGION_SIZE, 1)
  const bottom = clamp(Math.max(y1, y2), top + MIN_REGION_SIZE, 1)
  return clampNormalizedBox({
    x: left,
    y: top,
    width: right - left,
    height: bottom - top,
  })
}

export function resizeBoxByHandle(
  origin: NormalizedBox,
  handle: RegionHandle,
  dx: number,
  dy: number,
): NormalizedBox {
  if (handle === 'move') {
    return clampNormalizedBox({
      x: clamp(origin.x + dx, 0, 1 - origin.width),
      y: clamp(origin.y + dy, 0, 1 - origin.height),
      width: origin.width,
      height: origin.height,
    })
  }
  let left = origin.x
  let top = origin.y
  let right = origin.x + origin.width
  let bottom = origin.y + origin.height

  if (handle.includes('w')) left = clamp(origin.x + dx, 0, right - MIN_REGION_SIZE)
  if (handle.includes('e')) right = clamp(origin.x + origin.width + dx, left + MIN_REGION_SIZE, 1)
  if (handle.includes('n')) top = clamp(origin.y + dy, 0, bottom - MIN_REGION_SIZE)
  if (handle.includes('s')) bottom = clamp(origin.y + origin.height + dy, top + MIN_REGION_SIZE, 1)

  return clampNormalizedBox({
    x: left,
    y: top,
    width: right - left,
    height: bottom - top,
  })
}

export function isRegionActiveAtTime(region: Pick<EditorRegion, 'start_ms' | 'end_ms'>, timeMs: number): boolean {
  if (region.start_ms !== undefined && timeMs < region.start_ms) return false
  if (region.end_ms !== undefined && timeMs >= region.end_ms) return false
  return true
}

function serializeRegion(region: EditorRegion): ErasureRegion {
  const box = clampNormalizedBox(region)
  const out: ErasureRegion = {
    unit: 'ratio',
    x: box.x,
    y: box.y,
    width: box.width,
    height: box.height,
  }
  if (region.start_ms !== undefined) out.start_ms = Math.max(0, Math.round(region.start_ms))
  if (region.end_ms !== undefined) out.end_ms = Math.max(1, Math.round(region.end_ms))
  return out
}

export function buildErasureParams(mode: ErasureMode, items: EditorRegion[]): ErasureParams {
  const regions = items.filter(item => item.role === 'regions').map(serializeRegion)
  const forceRegions = items.filter(item => item.role === 'force_regions').map(serializeRegion)
  const protectRegions = items.filter(item => item.role === 'protect_regions').map(serializeRegion)

  const out: ErasureParams = { mode }
  if (mode === 'regions') out.regions = regions
  if (forceRegions.length) out.force_regions = forceRegions
  if (protectRegions.length) out.protect_regions = protectRegions
  return out
}

export function presetsForKind(kind: ErasureKind): RegionPreset[] {
  if (kind === 'remove_subtitles') {
    return [
      { id: 'bottom-subtitle', label: '底部常规字幕区', role: 'regions', box: { x: 0.05, y: 0.78, width: 0.9, height: 0.16 } },
      { id: 'top-subtitle', label: '顶部花字/双语区', role: 'regions', box: { x: 0.08, y: 0.06, width: 0.84, height: 0.14 } },
      { id: 'center-protect', label: '保护画面主体', role: 'protect_regions', box: { x: 0.25, y: 0.2, width: 0.5, height: 0.5 } },
    ]
  }
  return [
    { id: 'top-left-wm', label: '左上角水印', role: 'regions', box: { x: 0.03, y: 0.03, width: 0.22, height: 0.1 } },
    { id: 'top-right-wm', label: '右上角水印', role: 'regions', box: { x: 0.75, y: 0.03, width: 0.22, height: 0.1 } },
    { id: 'bottom-left-wm', label: '左下角水印', role: 'regions', box: { x: 0.03, y: 0.87, width: 0.22, height: 0.1 } },
    { id: 'bottom-right-wm', label: '右下角水印', role: 'regions', box: { x: 0.75, y: 0.87, width: 0.22, height: 0.1 } },
  ]
}

export function formatMsShort(ms?: number): string {
  if (ms === undefined || !Number.isFinite(ms)) return '--'
  const sec = Math.max(0, ms) / 1000
  const mins = Math.floor(sec / 60)
  const rem = (sec % 60).toFixed(1).padStart(4, '0')
  return `${mins}:${rem}`
}

export function describeErasureParamsSummary(
  params: ErasureParams | null | undefined,
  translate: (text: string, vars?: Record<string, string | number>) => string,
  kind?: ErasureKind,
): string {
  if (kind === 'enhance_video' || (!kind && params?.resolution)) {
    const res = String(params?.resolution || '1080p').toUpperCase()
    return translate('目标清晰度 {p0}', { p0: res })
  }
  if (kind === 'enhance_audio' || (!kind && (params?.prompt || params?.output_format || params?.intent_preset))) {
    const fmt = params?.output_format === 'ogg_opus'
      ? 'OGG'
      : String(params?.output_format || 'wav').toUpperCase()
    const sr = params?.sample_rate ? `${Number((params.sample_rate / 1000).toFixed(1))}kHz` : ''
    const presetLabels: Record<string, string> = {
      auto_foley: translate('智能拟音与环境声'),
      clean_dialogue: translate('对白清晰与原声修复'),
      cinematic_bgm: translate('补充契合氛围配乐'),
      action_impact: translate('强化动作材质音效'),
    }
    const rawPrompt = (params?.prompt || params?.initial_wish || '').replace(/\s+/g, ' ').trim()
    const snippet = rawPrompt
      ? (rawPrompt.length > 24 ? `${rawPrompt.slice(0, 24)}…` : rawPrompt)
      : (params?.intent_preset && presetLabels[params.intent_preset]) || translate('智能拟音与环境声')
    return [fmt, sr, snippet].filter(Boolean).join(' · ')
  }
  const effective = params ?? { mode: 'auto' as ErasureMode }
  const parts: string[] = [
    effective.mode === 'regions'
      ? translate('指定区域识别 ({p0} 处)', { p0: effective.regions?.length ?? 0 })
      : translate('全画面自动识别'),
  ]
  if (effective.force_regions?.length) {
    parts.push(translate('强力去除 {p0} 处', { p0: effective.force_regions.length }))
  }
  if (effective.protect_regions?.length) {
    parts.push(translate('保护 {p0} 处', { p0: effective.protect_regions.length }))
  }
  return parts.join(' · ')
}
