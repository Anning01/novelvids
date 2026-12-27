import { describe, expect, it } from 'vitest'
import { extractMentionedReferenceNames, inspectPromptOrdinalReferences } from './referenceMediaNaming'

describe('inspectPromptOrdinalReferences', () => {
  it('keeps extractMentionedReferenceNames strictly @-based without silent bare guessing', () => {
    expect(extractMentionedReferenceNames('图片1是男主，图片二是场景', ['图片1', '图片2'])).toEqual([])
    expect(extractMentionedReferenceNames('让@图片2中的人物按@{视频1}转身', ['图片1', '图片2', '视频1'])).toEqual(['图片2', '视频1'])
  })

  it('detects bare Arabic and Chinese ordinal mentions of uploaded media and builds explicit @{} rewrite', () => {
    const res = inspectPromptOrdinalReferences(
      '把图片一的人物放进图片 2的场景，配合@视频一的运镜与音频1的节奏。',
      ['图片1', '图片2', '视频1', '音频1'],
    )
    expect(res.missingNames).toEqual([])
    expect(res.unboundUploaded).toEqual([
      { targetName: '图片1', rawTokens: ['图片一'] },
      { targetName: '图片2', rawTokens: ['图片 2'] },
      { targetName: '视频1', rawTokens: ['@视频一'] },
      { targetName: '音频1', rawTokens: ['音频1'] },
    ])
    expect(res.rewrittenPrompt).toBe('把@{图片1}的人物放进@{图片2}的场景，配合@{视频1}的运镜与@{音频1}的节奏。')
  })

  it('does not partial-match multi-digit ordinals or touch dialogue for already @-bound assets', () => {
    const tenVsOne = inspectPromptOrdinalReferences('图片10里的远景山脉', ['图片1'])
    expect(tenVsOne.unboundUploaded).toEqual([])
    expect(tenVsOne.missingNames).toEqual(['图片10'])

    const alreadyBound = inspectPromptOrdinalReferences('参考@{图片1}，男主台词说：“图片1和图片一都没变。”', ['图片1'])
    expect(alreadyBound.unboundUploaded).toEqual([])
    expect(alreadyBound.missingNames).toEqual([])
    expect(alreadyBound.rewrittenPrompt).toBe('参考@{图片1}，男主台词说：“图片1和图片一都没变。”')
  })

  it('ignores natural-language durations, years, quantities, classifiers, and Chinese idioms', () => {
    const prose = '拍一段监控视频2026年跨年夜，构图16:9，试图一举夺冠，地图一角，屏幕播放倒计时视频10秒，桌上有图片3张，图片一只黑猫，视频一直推镜，色调与原图片一样且风格与图片一致，视频一镜到底，视频三维质感，图片四周留白，视频十分流畅。'
    const res = inspectPromptOrdinalReferences(prose, ['图片1', '视频1'])
    expect(res.unboundUploaded).toEqual([])
    expect(res.missingNames).toEqual([])
    expect(res.rewrittenPrompt).toBe(prose)
  })

  it('recognizes shorthand 图1 / 参考图1 / 图一 / 第一张图 / 音色1 aliases', () => {
    const poster = inspectPromptOrdinalReferences(
      '参考图1，生成一个和这个类似的推广兴趣班的海报',
      ['图片1'],
    )
    expect(poster.missingNames).toEqual([])
    expect(poster.unboundUploaded).toEqual([{ targetName: '图片1', rawTokens: ['图1'] }])
    expect(poster.rewrittenPrompt).toBe('参考@{图片1}，生成一个和这个类似的推广兴趣班的海报')

    const mixed = inspectPromptOrdinalReferences(
      '按第一张参考图的色调，让图二的角色用音色1说话',
      ['图片1', '图片2', '音频1'],
    )
    expect(mixed.unboundUploaded).toEqual([
      { targetName: '图片1', rawTokens: ['第一张参考图'] },
      { targetName: '图片2', rawTokens: ['图二'] },
      { targetName: '音频1', rawTokens: ['音色1'] },
    ])
    expect(mixed.rewrittenPrompt).toBe('按@{图片1}的色调，让@{图片2}的角色用@{音频1}说话')
  })

  it('reports missing ordinal references for both @ mentions and bare ordinal references', () => {
    const res = inspectPromptOrdinalReferences('图片1是男主，图片二是女主，配合@音频2的鼓点。', ['图片1'])
    expect(res.unboundUploaded).toEqual([{ targetName: '图片1', rawTokens: ['图片1'] }])
    expect(res.missingNames).toEqual(['音频2', '图片2'])
  })
})
