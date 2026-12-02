import { useAuthStore } from '@/features/auth/authStore'
import type { ImageGenerationModel, VideoGenerationCapabilities, VideoGenerationModel, WorkbenchProjectConfig } from '@/types'
import { DEFAULT_ASSET_ASPECT_RATIO, imageGenerationParameters, normalizeAssetConfig, patchAssetWorkbenchConfig, type AssetWorkbenchConfig } from './assetConfig'
import { normalizeShotConfig, shotGenerationOptions, type ShotWorkbenchConfig } from './shotConfig'

type GenerationKind = 'image' | 'video'

function storageKey(kind: GenerationKind) {
  const auth = useAuthStore()
  return `novelvids:canvas:generation:${auth.user?.id ?? 'local'}:${auth.activeTeamId ?? 'personal'}:${kind}`
}

function readSettings(kind: GenerationKind): Record<string, unknown> | null {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey(kind)) ?? 'null')
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : null
  } catch { return null }
}

function writeSettings(kind: GenerationKind, settings: Record<string, unknown>) {
  try { localStorage.setItem(storageKey(kind), JSON.stringify(settings)) }
  catch { /* Creating a card still works when browser storage is unavailable. */ }
}

export function rememberImageSettings({ modelConfigId, clarity, aspectRatio, outputFormat }: AssetWorkbenchConfig) {
  writeSettings('image', { modelConfigId, clarity, aspectRatio, outputFormat })
}

export function newImageSettings(models: ImageGenerationModel[]) {
  const saved = readSettings('image')
  const model = models.find(item => item.config_id === saved?.modelConfigId) ?? models[0]
  if (!saved || !model) return { aspect_ratio: DEFAULT_ASSET_ASPECT_RATIO, workbench: { aspectRatio: DEFAULT_ASSET_ASPECT_RATIO } }

  const base = normalizeAssetConfig({ metadata: { workbench: {
    modelConfigId: model.config_id, clarity: saved.clarity, aspectRatio: saved.aspectRatio, outputFormat: saved.outputFormat,
  } } })
  const params = imageGenerationParameters(base, model.capabilities)
  return patchAssetWorkbenchConfig(undefined, {
    ...base, clarity: params.clarity, resolution: params.clarity, aspectRatio: params.aspectRatio, size: params.aspectRatio,
    outputFormat: params.outputFormat, format: params.outputFormat.toUpperCase(),
  })
}

function portableVideoSettings(config: ShotWorkbenchConfig, caps?: VideoGenerationCapabilities) {
  const options = shotGenerationOptions(config, caps)
  return {
    modelType: config.modelType, duration: options.duration, resolution: options.resolution, aspectRatio: options.aspect_ratio,
    outputFormat: options.output_format, generateAudio: options.generate_audio,
  }
}

export function rememberVideoSettings(config: ShotWorkbenchConfig, caps?: VideoGenerationCapabilities) {
  writeSettings('video', portableVideoSettings(config, caps))
}

export function newVideoSettings(models: VideoGenerationModel[], project: WorkbenchProjectConfig) {
  const saved = readSettings('video')
  const model = models.find(item => item.config_id === saved?.modelType) ?? models[0]
  if (!saved || !model) return { duration: 6 }

  const config = normalizeShotConfig({
    duration: typeof saved.duration === 'number' ? saved.duration : undefined,
    metadata: { workbench: { modelType: model.config_id, resolution: saved.resolution, aspectRatio: saved.aspectRatio,
      outputFormat: saved.outputFormat, generateAudio: saved.generateAudio } },
  }, { aspectRatio: project.aspect_ratio || '9:16', resolution: project.resolution || '720p' }, models)
  const { duration, ...workbench } = portableVideoSettings(config, model.capabilities)
  return { duration, metadata: { workbench } }
}
