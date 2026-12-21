import type { VideoGenerationCapabilities } from '@/types'

export function maxVideoDuration(
  caps: VideoGenerationCapabilities,
  resolution?: string | null,
): number {
  const byResolution = caps.duration_max_by_resolution
  if (resolution && byResolution) {
    const target = resolution.trim().toLowerCase()
    for (const [key, value] of Object.entries(byResolution)) {
      if (key.trim().toLowerCase() === target && Number.isFinite(value)) {
        return Math.max(caps.duration_min, Math.min(caps.duration_max, Math.round(value)))
      }
    }
  }
  return caps.duration_max
}

export function modelDuration(
  seconds: number,
  caps: VideoGenerationCapabilities,
  resolution?: string | null,
): number {
  const maxDuration = maxVideoDuration(caps, resolution)
  const choices = caps.duration_choices
  if (choices?.length) {
    const allowed = choices.filter(value => value <= maxDuration)
    const pool = allowed.length ? allowed : choices
    return pool.reduce((best, value) =>
      Math.abs(value - seconds) < Math.abs(best - seconds) ? value : best)
  }
  return Math.max(caps.duration_min, Math.min(maxDuration, seconds))
}
