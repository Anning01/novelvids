export type SceneReferenceLayout = 'scene_four_view' | 'scene_single_view'

export const SCENE_FOUR_VIEW: SceneReferenceLayout = 'scene_four_view'
export const SCENE_SINGLE_VIEW: SceneReferenceLayout = 'scene_single_view'

const SCENE_TEMPLATES = {
  zh: {
    heading: '场景描述:',
    scene_four_view: {
      task: (aspectRatio: string) =>
        `生成四宫格画面，展示同一个空场景的四个环境机位，画幅 ${aspectRatio}。左上平视正面，右上高位俯瞰整体布局，左下移到空间另一端朝相反方向回看，右下从侧面呈现纵深。四格均使用透视，保持建筑、固定陈设、材料和尺度一致。只绘制静态环境，四格均无人物、动物、群像或临时道具。禁止生成任何文字、标签、Logo 或水印。`,
      suffix: '四格都是空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。',
    },
    scene_single_view: {
      task: (aspectRatio: string) =>
        `生成单幅空场景画面，画幅 ${aspectRatio}。只绘制静态环境，画面无人物、动物、群像或临时道具。禁止生成任何文字、标签、Logo 或水印。`,
      suffix: '空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。',
    },
  },
  en: {
    heading: 'Scene description:',
    scene_four_view: {
      task: (aspectRatio: string) =>
        `Create a four-panel environment reference sheet of the same unoccupied location in a ${aspectRatio} frame. Top left: eye-level establishing view. Top right: high-angle overview of the layout. Bottom left: move to the opposite end of the space and look back. Bottom right: a side view showing depth. Use perspective in all four panels. Keep architecture, fixed furnishings, materials and scale consistent. Show only the static environment, without people, animals, crowds or movable story props. No text, labels, logos or watermarks.`,
      suffix:
        'All four views are unoccupied environment plates with fixed furnishings only. Keep people, animals, silhouettes and character reflections out of every view, including the distance, doorways, windows and reflective surfaces.',
    },
    scene_single_view: {
      task: (aspectRatio: string) =>
        `Create a single-frame unoccupied environment image in a ${aspectRatio} frame. Show only the static environment, without people, animals, crowds or movable story props. No text, labels, logos or watermarks.`,
      suffix:
        'Unoccupied environment plate with fixed furnishings only. Keep people, animals, silhouettes and character reflections out of the frame, including the distance, doorways, windows and reflective surfaces.',
    },
  },
} as const

const SCENE_TASK_PREFIXES = [
  '生成四宫格画面',
  '生成单幅空场景画面',
  '生成单幅完整空场景',
  'Create a four-panel environment reference sheet',
  'Create a single-frame unoccupied environment',
] as const

const SCENE_HEADING_RE = /^(?:场景描述\s*[:：]|Scene description\s*:)\s*/i
const SCENE_INLINE_HEADING_SPLIT_RE = /\n\s*(?:场景描述\s*[:：]|Scene description\s*:)\s*/i
const SCENE_SUFFIX_RE =
  /\n*\s*(?:四格都是空场景\s*[:：][^\n]*|空场景\s*[:：]\s*只保留环境与固定陈设[^\n]*|All four views are unoccupied environment plates[\s\S]*$|Unoccupied environment plate with fixed furnishings only[\s\S]*$)\s*$/i
const ASPECT_RATIO_RE = /(?:画幅\s*|in a\s+)(\d+:\d+)(?:\s+frame)?/i

export function isSceneReferenceLayout(value: unknown): value is SceneReferenceLayout {
  return value === SCENE_FOUR_VIEW || value === SCENE_SINGLE_VIEW
}

export function detectSceneReferenceLayout(
  value?: string | null,
  metadata?: Record<string, unknown> | null,
): SceneReferenceLayout {
  const text = (value || '').trim()
  if (
    text.startsWith('生成单幅空场景画面')
    || text.startsWith('生成单幅完整空场景')
    || text.startsWith('Create a single-frame unoccupied environment')
  ) {
    return SCENE_SINGLE_VIEW
  }
  if (
    text.includes('生成四宫格画面')
    || text.includes('Create a four-panel environment reference sheet')
    || text.includes('四格都是空场景')
  ) {
    return SCENE_FOUR_VIEW
  }
  const stored = metadata?.reference_layout
  if (isSceneReferenceLayout(stored)) return stored
  return SCENE_FOUR_VIEW
}

function detectSceneLanguage(text: string, defaultLanguage: 'zh' | 'en' = 'zh'): 'zh' | 'en' {
  if (
    text.includes('Scene description:')
    || text.startsWith('Create a four-panel environment')
    || text.startsWith('Create a single-frame unoccupied environment')
    || text.includes('All four views are unoccupied environment plates')
  ) {
    return 'en'
  }
  if (text.includes('场景描述') || text.startsWith('生成四宫格画面') || text.startsWith('生成单幅')) {
    return 'zh'
  }
  return defaultLanguage === 'en' ? 'en' : 'zh'
}

export function extractSceneCoreDescription(value?: string | null): string {
  let text = (value || '').trim()
  if (!text) return ''
  if (SCENE_TASK_PREFIXES.some(prefix => text.startsWith(prefix))) {
    const headingIndex = text.search(SCENE_INLINE_HEADING_SPLIT_RE)
    if (headingIndex >= 0) {
      const matched = text.slice(headingIndex).match(SCENE_INLINE_HEADING_SPLIT_RE)
      text = text.slice(headingIndex + (matched?.[0].length || 0)).trim()
    } else {
      const splitIndex = text.search(/\n\s*\n/)
      if (splitIndex >= 0) {
        const matched = text.slice(splitIndex).match(/\n\s*\n/)
        text = text.slice(splitIndex + (matched?.[0].length || 0)).trim()
      } else {
        const inline = text.match(/^(?:生成四宫格画面[^：:\n]*|生成单幅[^：:\n]*)[：:]\s*([\s\S]+)$/)
        text = inline?.[1]?.trim() || ''
      }
    }
  }
  text = text.replace(SCENE_HEADING_RE, '').trim()
  text = text.replace(SCENE_SUFFIX_RE, '').trim()
  return text
}

export function applySceneReferenceLayout(
  value: string | null | undefined,
  layout: SceneReferenceLayout,
  aspectRatio?: string | null,
  defaultLanguage: 'zh' | 'en' = 'zh',
): string {
  const raw = (value || '').trim()
  if (!raw) return ''
  const targetLayout: SceneReferenceLayout = layout === SCENE_SINGLE_VIEW ? SCENE_SINGLE_VIEW : SCENE_FOUR_VIEW
  const lang = detectSceneLanguage(raw, defaultLanguage)
  const ratioMatch = raw.match(ASPECT_RATIO_RE)
  const effectiveRatio = (aspectRatio || ratioMatch?.[1] || '16:9').trim()
  const core = extractSceneCoreDescription(raw)
  if (!core) return raw
  const langPack = SCENE_TEMPLATES[lang]
  const tpl = langPack[targetLayout]
  return `${tpl.task(effectiveRatio)}\n\n${langPack.heading}\n\n${core}\n\n${tpl.suffix}`
}
