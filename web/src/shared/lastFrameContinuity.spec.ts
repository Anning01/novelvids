import { describe, expect, it } from 'vitest'
import {
  hasLastFrameContinuity,
  injectLastFrameContinuityInstruction,
  isPreviousSceneTailReference,
  rebaseLastFrameContinuity,
  stripLastFrameContinuityInstruction,
  transitionTailFrameBetweenModes,
} from './lastFrameContinuity'
import { readVideoReferenceMedia } from './scenePromptReferences'

it('requires a stored tail frame and confirmed injection into the selected next scene', () => {
  const metadata = { last_frame_url: '/media/tail.png', last_frame_source: 'provider',
    last_frame_injected_scene_id: 2, last_frame_reference: { type: 'image', url: '/media/tail.png' },
    last_frame_prompt_instruction: '首帧衔接' }
  expect(hasLastFrameContinuity({ metadata }, 2)).toBe(true)
  expect(hasLastFrameContinuity({ metadata }, 3)).toBe(false)
  expect(hasLastFrameContinuity({ metadata })).toBe(true)
  expect(hasLastFrameContinuity({ metadata: {} }, 2)).toBe(false)
  expect(hasLastFrameContinuity({ metadata: { ...metadata, last_frame_reference: undefined } }, 2)).toBe(false)
  expect(hasLastFrameContinuity({ metadata: { ...metadata, last_frame_extraction_error: 'failed' } }, 2)).toBe(false)
  expect(hasLastFrameContinuity({ metadata: { ...metadata, last_frame_propagation_error: 'failed' } }, 2)).toBe(false)
})

describe('injectLastFrameContinuityInstruction', () => {
  const first = '【首帧衔接】\n@{参考图片:%2Fmedia%2Flast-1.png} 作为本镜头首帧。'
  const replacement = '【首帧衔接】\n@{参考图片:%2Fmedia%2Flast-2.png} 作为本镜头首帧。'

  it('在当前草稿前注入首帧用途并保持幂等', () => {
    const injected = injectLastFrameContinuityInstruction('【镜头描述】\n人物起身', first)
    expect(injected).toBe(`${first}\n\n【镜头描述】\n人物起身`)
    expect(injectLastFrameContinuityInstruction(injected, first)).toBe(injected)
  })

  it('替换旧尾帧指令且保留用户当前草稿', () => {
    const current = `${first}\n\n【镜头描述】\n用户刚修改的动作`
    expect(injectLastFrameContinuityInstruction(current, replacement)).toBe(
      `${replacement}\n\n【镜头描述】\n用户刚修改的动作`,
    )
  })
})

it('replaces an English continuity instruction without duplicating the section', () => {
  const first = '[First-frame continuity]\nImage 1 is the opening frame.\n\nAlex: Stay here.'
  const instruction = '[First-frame continuity]\nImage 2 is the opening frame.'
  const result = injectLastFrameContinuityInstruction(first, instruction)
  expect(result).toBe(instruction + '\n\nAlex: Stay here.')
})

it.each(['【首帧衔接】\n首帧参考：@{参考图片:new}', '[First-frame continuity]\nFirst-frame reference: @{参考图片:new}'])(
  'reconciles the saved prefix while keeping unsaved local changes (%s)', instruction => {
    const base = 'Original action'
    const saved = `${instruction}\n\nOriginal action`
    expect(rebaseLastFrameContinuity(base, 'Local edited action', saved, instruction)).toEqual({
      basePrompt: saved, prompt: `${instruction}\n\nLocal edited action`,
    })
    expect(rebaseLastFrameContinuity(base, 'Local edited action', `${instruction}\n\nSomeone else changed the action`, instruction)).toBeNull()
    expect(rebaseLastFrameContinuity(base, 'Local edited action', base, 'unrecognized instruction')).toBeNull()
  },
)

it('reconciles a legacy protocol prefix without retaining the old JSON in either version', () => {
  const base = '{"first_frame_reference": "@{参考图片:old}"}\n\nOriginal action'
  const instruction = '【首帧衔接】\n首帧参考：@{参考图片:new}'
  expect(rebaseLastFrameContinuity(base, base.replace('Original action', 'Local action'), `${instruction}\n\nOriginal action`, instruction)).toEqual({
    basePrompt: `${instruction}\n\nOriginal action`, prompt: `${instruction}\n\nLocal action`,
  })
})

describe('transitionTailFrameBetweenModes & readVideoReferenceMedia', () => {
  it('preserves source metadata in readVideoReferenceMedia and recognizes legacy tail frames', () => {
    const parsed = readVideoReferenceMedia([{
      type: 'image',
      url: '/media/tail.png',
      name: '分镜1生成尾帧.png',
      source: 'previous_scene_last_frame',
      source_scene_id: 109,
      source_video_id: 37,
    }])
    expect(parsed[0]).toMatchObject({
      source: 'previous_scene_last_frame',
      source_scene_id: 109,
      source_video_id: 37,
    })
    expect(isPreviousSceneTailReference(parsed[0])).toBe(true)
    expect(isPreviousSceneTailReference({ type: 'image', url: '/media/videos/last-frames/last-frame-9.png' })).toBe(true)
    expect(isPreviousSceneTailReference({ type: 'image', url: '/media/other.png', name: '分镜2生成尾帧.png' })).toBe(true)
    expect(isPreviousSceneTailReference({ type: 'image', url: '/media/prop.png', name: '宝剑.png' })).toBe(false)
  })

  it('round-trips tail frame between reference bar and keyframes firstFrameUrl without loss or duplication', () => {
    const tail = {
      type: 'image' as const,
      url: '/media/tail-1.png',
      name: '分镜1生成尾帧.png',
      source: 'previous_scene_last_frame',
      source_scene_id: 1,
    }
    const userImage = { type: 'image' as const, url: '/media/user.png', name: '道具.png' }
    const initialPrompt = '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Ftail-1.png}\n\n人物推门而入'

    const toKeyframes = transitionTailFrameBetweenModes({
      targetMode: 'keyframes',
      prompt: initialPrompt,
      firstFrameUrl: '',
      firstFrameSource: null,
      referenceMedia: [tail, userImage],
    })
    expect(toKeyframes.firstFrameUrl).toBe('/media/tail-1.png')
    expect(toKeyframes.firstFrameSource).toBe('previous_scene_last_frame')
    expect(toKeyframes.referenceMedia).toEqual([userImage])
    expect(toKeyframes.prompt).toBe('人物推门而入')
    expect(toKeyframes.previousSceneTailFrame).toEqual(tail)

    const backToReference = transitionTailFrameBetweenModes({
      targetMode: 'reference',
      prompt: toKeyframes.prompt,
      firstFrameUrl: toKeyframes.firstFrameUrl,
      firstFrameSource: toKeyframes.firstFrameSource,
      referenceMedia: toKeyframes.referenceMedia,
      previousSceneTailFrame: toKeyframes.previousSceneTailFrame,
      promptInstruction: toKeyframes.previousSceneTailInstruction,
    })
    expect(backToReference.firstFrameUrl).toBe('')
    expect(backToReference.firstFrameSource).toBeNull()
    expect(backToReference.referenceMedia).toEqual([tail, userImage])
    expect(backToReference.prompt).toBe(initialPrompt)

    const toKeyframesAgain = transitionTailFrameBetweenModes({
      targetMode: 'keyframes',
      prompt: backToReference.prompt,
      firstFrameUrl: backToReference.firstFrameUrl,
      firstFrameSource: backToReference.firstFrameSource,
      referenceMedia: backToReference.referenceMedia,
      previousSceneTailFrame: backToReference.previousSceneTailFrame,
      promptInstruction: backToReference.previousSceneTailInstruction,
    })
    expect(toKeyframesAgain).toEqual(toKeyframes)
  })

  it('preserves manually uploaded custom firstFrameUrl across mode switches', () => {
    const tail = {
      type: 'image' as const,
      url: '/media/tail-1.png',
      name: '分镜1生成尾帧.png',
      source: 'previous_scene_last_frame',
    }
    const stripped = stripLastFrameContinuityInstruction('【首帧衔接】\n首帧参考：@{参考图片:x}\n\n正文')
    expect(stripped).toBe('正文')

    const toReference = transitionTailFrameBetweenModes({
      targetMode: 'reference',
      prompt: '正文',
      firstFrameUrl: '/media/custom-first.png',
      firstFrameSource: 'manual',
      referenceMedia: [],
      previousSceneTailFrame: tail,
    })
    expect(toReference.firstFrameUrl).toBe('/media/custom-first.png')
    expect(toReference.firstFrameSource).toBe('manual')
    expect(toReference.referenceMedia).toEqual([tail])
    expect(toReference.prompt).toContain('【首帧衔接】')

    const backToKeyframes = transitionTailFrameBetweenModes({
      targetMode: 'keyframes',
      prompt: toReference.prompt,
      firstFrameUrl: toReference.firstFrameUrl,
      firstFrameSource: toReference.firstFrameSource,
      referenceMedia: toReference.referenceMedia,
      previousSceneTailFrame: toReference.previousSceneTailFrame,
    })
    expect(backToKeyframes.firstFrameUrl).toBe('/media/custom-first.png')
    expect(backToKeyframes.firstFrameSource).toBe('manual')
    expect(backToKeyframes.referenceMedia).toEqual([])
    expect(backToKeyframes.prompt).toBe('正文')
  })
})
