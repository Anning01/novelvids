import { modelDuration } from '@/shared/videoDuration'
import { matchSupportedOption } from '@/shared/modelPricing'
import type { Scene, VideoGenerationCapabilities, VideoGenerationModel } from '@/types'

export const SHOT_ASPECT_RATIOS = ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9', 'adaptive'] as const
export const SHOT_RESOLUTIONS = ['480p', '720p', '1080p', '4k'] as const

export type ShotAspectRatio = typeof SHOT_ASPECT_RATIOS[number]
export type ShotResolution = typeof SHOT_RESOLUTIONS[number]
export type ShotReferenceMode = 'prompt' | 'image'

export interface ShotProjectDefaults {
  aspectRatio: ShotAspectRatio
  resolution: ShotResolution
}

export interface ShotWorkbenchConfig {
  duration: number
  aspectRatio: string
  resolution: string
  outputFormat: string
  generateAudio: boolean
  useLastFrame: boolean
  referenceMode: ShotReferenceMode
  referenceModes: Record<string, ShotReferenceMode>
  firstFrameUrl: string
  lastFrameUrl: string
  activeVideoId: number | null
  modelType: number | null
}

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function stringValue(value: unknown) {
  return typeof value === 'string' ? value : ''
}

function numberOrNull(value: unknown) {
  const number = Number(value)
  return Number.isFinite(number) && number > 0 ? number : null
}

function referenceModes(value: unknown): Record<string, ShotReferenceMode> {
  return Object.fromEntries(
    Object.entries(recordValue(value))
      .filter((entry): entry is [string, ShotReferenceMode] => entry[1] === 'prompt' || entry[1] === 'image'),
  )
}

export function normalizeShotDuration(
  seconds: number,
  caps?: VideoGenerationCapabilities,
  resolution?: string | null,
) {
  const duration = Number.isFinite(seconds) ? seconds : 6
  return caps ? modelDuration(duration, caps, resolution) : Math.max(1, Math.min(45, duration))
}

export function normalizeShotConfig(
  scene: Pick<Scene, 'duration' | 'metadata'>,
  projectDefaults: { aspectRatio: string; resolution: string },
  models: VideoGenerationModel[] = [],
): ShotWorkbenchConfig {
  const workbench = recordValue(recordValue(scene.metadata).workbench)
  const modelType = numberOrNull(workbench.modelType)
  const caps = (models.find(model => model.config_id === modelType) ?? models[0])?.capabilities
  const ratios: readonly string[] = caps?.aspect_ratios_by_mode?.[workbench.useLastFrame === true ? 'keyframes' : 'reference']
    ?? caps?.aspect_ratios ?? SHOT_ASPECT_RATIOS
  const resolutions: readonly string[] = caps?.resolutions ?? SHOT_RESOLUTIONS
  const savedRatio = stringValue(workbench.aspectRatio)
  const savedResolution = stringValue(workbench.resolution)
  const aspectRatio = ratios.includes(savedRatio) ? savedRatio
    : ratios.includes(projectDefaults.aspectRatio) ? projectDefaults.aspectRatio : caps?.default_aspect_ratio ?? '9:16'
  const resolution = matchSupportedOption(resolutions, savedResolution)
    ?? matchSupportedOption(resolutions, projectDefaults.resolution)
    ?? matchSupportedOption(resolutions, caps?.default_resolution)
    ?? caps?.default_resolution
    ?? '720p'
  return {
    duration: normalizeShotDuration(Number(scene.duration ?? 6), caps, resolution),
    aspectRatio,
    resolution,
    outputFormat: stringValue(workbench.outputFormat) || 'mp4',
    generateAudio: workbench.generateAudio !== false,
    useLastFrame: workbench.useLastFrame === true,
    referenceMode: workbench.referenceMode === 'image' ? 'image' : 'prompt',
    referenceModes: referenceModes(workbench.referenceModes),
    firstFrameUrl: stringValue(workbench.firstFrameUrl),
    lastFrameUrl: stringValue(workbench.lastFrameUrl),
    activeVideoId: numberOrNull(workbench.activeVideoId),
    modelType,
  }
}

export function patchShotWorkbenchConfig(
  metadata: Scene['metadata'],
  config: ShotWorkbenchConfig,
): Record<string, unknown> {
  return {
    ...recordValue(metadata),
    workbench: { ...config },
  }
}

export function shotGenerationOptions(
  config: ShotWorkbenchConfig,
  capabilities?: VideoGenerationCapabilities,
) {
  const generationMode = config.useLastFrame ? 'keyframes' as const : 'reference' as const
  const ratios = capabilities?.aspect_ratios_by_mode[generationMode]
    || capabilities?.aspect_ratios
    || [...SHOT_ASPECT_RATIOS]
  const resolution = !capabilities
    ? config.resolution
    : matchSupportedOption(capabilities.resolutions, config.resolution)
      ?? matchSupportedOption(capabilities.resolutions, capabilities.default_resolution)
      ?? capabilities.resolutions[0]
  const aspectRatio = ratios.includes(config.aspectRatio)
    ? config.aspectRatio
    : ratios.includes(capabilities?.default_aspect_ratio || '')
      ? capabilities?.default_aspect_ratio
      : ratios[0]
  const outputFormat = !capabilities || capabilities.output_formats.includes(config.outputFormat)
    ? config.outputFormat
    : capabilities.default_output_format
  const roundedDuration = Math.round(config.duration)
  const duration = capabilities
    ? modelDuration(roundedDuration, capabilities, resolution)
    : roundedDuration
  return {
    generation_mode: generationMode,
    first_frame_url: config.firstFrameUrl || undefined,
    last_frame_url: config.useLastFrame ? config.lastFrameUrl || undefined : undefined,
    resolution,
    aspect_ratio: aspectRatio,
    duration,
    output_format: outputFormat,
    generate_audio: capabilities?.supports_audio === false ? false : config.generateAudio,
  }
}
