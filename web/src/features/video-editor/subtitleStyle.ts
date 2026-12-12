import type { CSSProperties } from 'vue'
import type { ClipPatch, EditDocument, SubtitleClip, SubtitlePreset } from './types'
import { subtitleFontFamily } from './subtitleFonts'
import { subtitleLines } from './model'

export function subtitleAppearance(clip: SubtitleClip, height: number): CSSProperties {
  const scale = height / 1080
  const outward = (clip.stroke_width ?? 2) * scale
  const stroke = clip.stroke_color ?? '#000000'
  const shadowSize = clip.shadow ?? 1
  const shadowColor = clip.shadow_color ?? '#000000'
  const bg = clip.background_color ?? null
  const coloredShadow = shadowColor.toLowerCase() !== '#000000'
  const textShadow = bg || !shadowSize
    ? 'none'
    : coloredShadow
      ? `${shadowSize * scale}px ${shadowSize * scale}px 0px ${shadowColor}`
      : `${scale}px ${scale}px ${shadowSize * scale}px ${shadowColor}`
  return {
    color: clip.color,
    fontFamily: subtitleFontFamily(clip.font),
    fontSize: `${clip.font_size * scale}px`,
    fontWeight: clip.bold ? 700 : 400,
    fontStyle: clip.italic ? 'italic' : 'normal',
    textDecoration: clip.underline ? 'underline' : 'none',
    opacity: clip.opacity ?? 1,
    letterSpacing: `${(clip.letter_spacing ?? 0) * scale}px`,
    lineHeight: `${(clip.font_size * 1.2 + (clip.line_spacing ?? 0)) * scale}px`,
    textAlign: clip.align ?? 'center',
    WebkitTextStroke: bg || !outward ? '0px transparent' : `${outward * 2}px ${stroke}`,
    paintOrder: 'stroke fill',
    textShadow,
    ...(bg
      ? {
          backgroundColor: bg,
          padding: `${Math.max(1, 4 * scale)}px ${Math.max(2, 12 * scale)}px`,
          borderRadius: `${Math.max(2, 6 * scale)}px`,
          boxSizing: 'content-box' as const,
        }
      : {}),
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
  const shadowColor = preset.shadow_color ?? '#000000'
  const coloredShadow = shadowColor.toLowerCase() !== '#000000'
  return {
    color: preset.color,
    WebkitTextStroke: preset.stroke_width ? `${Math.max(2.6, preset.stroke_width * 0.72)}px ${preset.stroke_color}` : '0px transparent',
    paintOrder: 'stroke fill',
    textShadow: preset.shadow
      ? coloredShadow
        ? `2.2px 2.2px 0px ${shadowColor}`
        : '1px 1.5px 2px #000a'
      : 'none',
  }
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
