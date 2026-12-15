import { describe, expect, it } from 'vitest'
import {
  SCENE_FOUR_VIEW,
  SCENE_SINGLE_VIEW,
  applySceneReferenceLayout,
  detectSceneReferenceLayout,
  extractSceneCoreDescription,
} from './sceneReferenceLayout'

describe('sceneReferenceLayout', () => {
  it('losslessly converts Chinese four-view scene prompt to single-scene and back', () => {
    const core = '天衍宗宫殿内部是一处宽阔而幽静的东方修真宗门上位者寝殿，空间开阔、纵深感强，层高约六米。'
    const fourView = applySceneReferenceLayout(core, SCENE_FOUR_VIEW, '16:9', 'zh')
    expect(fourView).toContain('生成四宫格画面，展示同一个空场景的四个环境机位，画幅 16:9。')
    expect(fourView).toContain(core)
    expect(detectSceneReferenceLayout(fourView)).toBe(SCENE_FOUR_VIEW)

    const singleView = applySceneReferenceLayout(fourView, SCENE_SINGLE_VIEW, '16:9', 'zh')
    expect(singleView.startsWith('生成单幅空场景画面，画幅 16:9。')).toBe(true)
    expect(singleView).not.toContain('四宫格')
    expect(singleView).not.toContain('四格')
    expect(singleView).toContain(core)
    expect(extractSceneCoreDescription(singleView)).toBe(core)
    expect(detectSceneReferenceLayout(singleView)).toBe(SCENE_SINGLE_VIEW)

    const backToFour = applySceneReferenceLayout(singleView, SCENE_FOUR_VIEW, '16:9', 'zh')
    expect(backToFour).toBe(fourView)
  })

  it('losslessly converts English scene prompts and prioritizes explicit wrapper over stale metadata', () => {
    const core = 'Misty mountain stone courtyard at dawn, weathered lantern posts and pine needles.'
    const fourEn = applySceneReferenceLayout(core, SCENE_FOUR_VIEW, '9:16', 'en')
    const singleEn = applySceneReferenceLayout(fourEn, SCENE_SINGLE_VIEW, '9:16', 'en')
    expect(singleEn.startsWith('Create a single-frame unoccupied environment image in a 9:16 frame.')).toBe(true)
    expect(singleEn).not.toContain('four-panel')
    expect(extractSceneCoreDescription(singleEn)).toBe(core)
    expect(detectSceneReferenceLayout(fourEn, { reference_layout: SCENE_SINGLE_VIEW })).toBe(SCENE_FOUR_VIEW)
    expect(detectSceneReferenceLayout(singleEn, { reference_layout: SCENE_FOUR_VIEW })).toBe(SCENE_SINGLE_VIEW)
    expect(detectSceneReferenceLayout('Plain scene text', { reference_layout: SCENE_SINGLE_VIEW })).toBe(SCENE_SINGLE_VIEW)
  })
})
