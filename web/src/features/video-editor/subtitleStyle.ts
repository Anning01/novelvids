import type { CSSProperties } from 'vue'
import type { ClipPatch, EditDocument, SubtitleClip, SubtitlePreset } from './types'
import { subtitleFontFamily } from './subtitleFonts'
import { subtitleLines } from './model'

const BASE_FONT_SIZE = 42

function px(value: number): string {
  return `${Number(value.toFixed(2))}px`
}

function buildDropShadowFilter(shadowPx: number, shadowColor: string, isExtruded3d: boolean, ambientShift: number): string {
  if (shadowPx <= 0) return 'none'
  if (isExtruded3d) {
    const q1 = px(shadowPx * 0.25)
    const q2 = px(shadowPx * 0.5)
    return `drop-shadow(${q1} ${q1} 0px ${shadowColor}) drop-shadow(${q1} ${q1} 0px ${shadowColor}) drop-shadow(${q2} ${q2} 0px ${shadowColor})`
  }
  return `drop-shadow(${px(ambientShift)} ${px(ambientShift)} ${px(shadowPx)} ${shadowColor})`
}

export interface SubtitleVectorSpec {
  height: number
  lineHeight: number
  anchor: 'start' | 'middle' | 'end'
  anchorX: '0%' | '50%' | '100%'
  lines: string[]
  fill: string
  stroke: string
  strokeWidth: number
  filter: string
}

/**
 * Computes true vector SVG `<text>` stroke & layout parameters so CJK subtitles render
 * with native Skia/CoreGraphics `stroke-linejoin="round"` anti-aliased curves (zero teeth,
 * zero miter spikes) matching CapCut and FFmpeg libass.
 */
export function subtitleVectorSpec(clip: SubtitleClip, document: EditDocument, height: number): SubtitleVectorSpec {
  const scale = height / 1080
  const fontScale = clip.font_size / BASE_FONT_SIZE
  const outward = (clip.stroke_width ?? 2) * fontScale * scale
  const strokeColor = clip.stroke_color ?? '#000000'
  const rawShadow = clip.shadow ?? 1
  const shadowPx = rawShadow * fontScale * scale
  const shadowColor = clip.shadow_color ?? '#000000'
  const isExtruded3d = shadowColor.toLowerCase() !== '#000000' && rawShadow >= 3
  const lineHeight = (clip.font_size * 1.2 + (clip.line_spacing ?? 0)) * scale
  const lines = subtitleLines(clip, document).split('\n')
  const align = clip.align ?? 'center'
  return {
    height: Math.max(1, lines.length * lineHeight),
    lineHeight,
    anchor: align === 'left' ? 'start' : align === 'right' ? 'end' : 'middle',
    anchorX: align === 'left' ? '0%' : align === 'right' ? '100%' : '50%',
    lines,
    fill: clip.color,
    stroke: outward > 0 ? strokeColor : 'none',
    strokeWidth: outward > 0 ? Number((outward * 2).toFixed(2)) : 0,
    filter: buildDropShadowFilter(shadowPx, shadowColor, isExtruded3d, scale),
  }
}

export function subtitleAppearance(clip: SubtitleClip, height: number): CSSProperties {
  const scale = height / 1080
  const fontScale = clip.font_size / BASE_FONT_SIZE
  const outward = (clip.stroke_width ?? 2) * fontScale * scale
  const bg = clip.background_color ?? null
  return {
    color: clip.color,
    fontFamily: subtitleFontFamily(clip.font),
    fontSize: px(clip.font_size * scale),
    fontWeight: clip.bold ? 700 : 400,
    fontStyle: clip.italic ? 'italic' : 'normal',
    textDecoration: clip.underline ? 'underline' : 'none',
    opacity: clip.opacity ?? 1,
    letterSpacing: px((clip.letter_spacing ?? 0) * scale),
    lineHeight: px((clip.font_size * 1.2 + (clip.line_spacing ?? 0)) * scale),
    textAlign: clip.align ?? 'center',
    WebkitTextStroke: '0px transparent',
    textShadow: 'none',
    ...(bg
      ? {
          backgroundColor: bg,
          padding: `${px(Math.max(2, 5 * fontScale * scale))} ${px(Math.max(4, 13 * fontScale * scale))}`,
          borderRadius: px(Math.max(2, 6 * fontScale * scale)),
          boxSizing: 'content-box' as const,
        }
      : {
          outlineOffset: `${Math.max(3, Math.round(outward + 4 * scale))}px`,
        }),
  }
}

export function subtitleBlockWidth(clip: SubtitleClip, document: EditDocument, height: number): number {
  const size = clip.font_size * height / 1080, spacing = (clip.letter_spacing ?? 0) * height / 1080
  return Math.max(1, ...subtitleLines(clip, document).split('\n').map(line =>
    Array.from(line).reduce((sum, char) => sum + (/[^\u0000-\u00ff]/u.test(char) ? 1 : .55) * size, 0) + Math.max(0, Array.from(line).length - 1) * spacing))
}

export function presetSwatchStyle(preset: SubtitlePreset): CSSProperties {
  if (preset.background_color) {
    return {
      color: preset.color,
      backgroundColor: preset.background_color,
      width: '100%',
      height: '100%',
      display: 'grid',
      placeItems: 'center',
      borderRadius: '5px',
      WebkitTextStroke: '0px transparent',
      textShadow: 'none',
    }
  }
  return { color: preset.color }
}

export function presetSwatchFilter(preset: SubtitlePreset): string {
  if (preset.background_color || !preset.shadow) return 'none'
  const shadowColor = preset.shadow_color ?? '#000000'
  const isExtruded3d = shadowColor.toLowerCase() !== '#000000' && preset.shadow >= 3
  return buildDropShadowFilter(isExtruded3d ? 2.4 : 1.6, isExtruded3d ? shadowColor : '#000a', isExtruded3d, 1)
}

export function presetPatch(preset: SubtitlePreset): ClipPatch {
  return {
    color: preset.color,
    bold: preset.bold,
    stroke_color: preset.stroke_color,
    stroke_width: preset.stroke_width,
    shadow: preset.shadow,
    shadow_color: preset.shadow_color ?? '#000000',
    background_color: preset.background_color ?? null,
  }
}

export function presetSelected(clip: SubtitleClip, preset: SubtitlePreset) {
  return clip.color === preset.color
    && (clip.stroke_color ?? '#000000') === preset.stroke_color
    && (clip.stroke_width ?? 2) === preset.stroke_width
    && (clip.shadow ?? 1) === preset.shadow
    && (clip.shadow_color ?? '#000000').toLowerCase() === (preset.shadow_color ?? '#000000').toLowerCase()
    && (clip.background_color ?? null) === (preset.background_color ?? null)
    && !!clip.bold === preset.bold
}
