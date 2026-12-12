import type { CSSProperties } from 'vue'
import type { ClipPatch, EditDocument, SubtitleClip, SubtitlePreset } from './types'
import { subtitleFontFamily } from './subtitleFonts'
import { subtitleLines } from './model'

const BASE_FONT_SIZE = 42

function px(value: number): string {
  return `${Number(value.toFixed(2))}px`
}

/**
 * Builds a round-join outer stroke + optional 3D / ambient shadow via concentric circular
 * text-shadow rings so acute CJK strokes get plump CapCut/libass rounded corners instead
 * of spiky CSS miter needles.
 */
function roundOutlineAndShadow(
  outward: number,
  strokeColor: string,
  shadowPx: number,
  shadowColor: string,
  coloredShadow: boolean,
  ambientOffset: number,
): string {
  const layers: string[] = []
  if (outward > 0) {
    const rings = Math.max(1, Math.min(6, Math.ceil(outward / 2.2)))
    for (let ring = 1; ring <= rings; ring++) {
      const r = (outward * ring) / rings
      const steps = Math.min(24, Math.max(8, Math.ceil((2 * Math.PI * r) / 2.2)))
      for (let i = 0; i < steps; i++) {
        const angle = (2 * Math.PI * i) / steps
        layers.push(`${px(Math.cos(angle) * r)} ${px(Math.sin(angle) * r)} 0px ${strokeColor}`)
      }
    }
  }
  if (shadowPx > 0) {
    if (coloredShadow) {
      const extrudeSteps = Math.max(1, Math.min(5, Math.ceil(shadowPx / 1.8)))
      for (let step = 1; step <= extrudeSteps; step++) {
        const offset = (shadowPx * step) / extrudeSteps
        if (outward > 0 && step === extrudeSteps) {
          for (let i = 0; i < 8; i++) {
            const angle = (Math.PI * i) / 4
            layers.push(`${px(offset + Math.cos(angle) * outward)} ${px(offset + Math.sin(angle) * outward)} 0px ${shadowColor}`)
          }
        }
        layers.push(`${px(offset)} ${px(offset)} 0px ${shadowColor}`)
      }
    } else {
      const shift = ambientOffset + outward * 0.35
      layers.push(`${px(shift)} ${px(shift)} ${px(shadowPx)} ${shadowColor}`)
    }
  }
  return layers.length ? layers.join(', ') : 'none'
}

export function subtitleAppearance(clip: SubtitleClip, height: number): CSSProperties {
  const scale = height / 1080
  const fontScale = clip.font_size / BASE_FONT_SIZE
  const outward = (clip.stroke_width ?? 2) * fontScale * scale
  const stroke = clip.stroke_color ?? '#000000'
  const shadowSize = (clip.shadow ?? 1) * fontScale * scale
  const shadowColor = clip.shadow_color ?? '#000000'
  const bg = clip.background_color ?? null
  const coloredShadow = shadowColor.toLowerCase() !== '#000000'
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
    // Keep inner vector stroke <= 0.5 * outward so Chromium's 4x miter limit stays strictly inside radius `outward`.
    WebkitTextStroke: bg || !outward ? '0px transparent' : `${px(outward * 0.5)} ${stroke}`,
    paintOrder: 'stroke fill',
    textShadow: bg ? 'none' : roundOutlineAndShadow(outward, stroke, shadowSize, shadowColor, coloredShadow, scale),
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
  const shadowColor = preset.shadow_color ?? '#000000'
  const coloredShadow = shadowColor.toLowerCase() !== '#000000'
  const outward = preset.stroke_width ? Math.max(1.5, preset.stroke_width * 0.45) : 0
  const shadowPx = preset.shadow ? (coloredShadow ? 2.4 : 1.8) : 0
  return {
    color: preset.color,
    WebkitTextStroke: outward ? `${px(outward * 0.5)} ${preset.stroke_color}` : '0px transparent',
    paintOrder: 'stroke fill',
    textShadow: roundOutlineAndShadow(outward, preset.stroke_color, shadowPx, coloredShadow ? shadowColor : '#000a', coloredShadow, 1),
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
