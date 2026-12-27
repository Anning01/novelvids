import { describe, expect, it } from 'vitest'
import { extractMentionedReferenceNames } from './referenceMediaNaming'

describe('extractMentionedReferenceNames', () => {
  it('binds bare ordinal names when the prompt has no @ mentions', () => {
    const names = ['图片1', '图片2', '音频1']
    expect(extractMentionedReferenceNames('图片1是男主，图片2是小牛，音频1只参考音色。', names)).toEqual(names)
    expect(extractMentionedReferenceNames('图片10里的场景', ['图片1'])).toEqual([])
  })

  it('keeps strict @ semantics once any @ mention is used', () => {
    const prompt = '使用 @{图片10}，人物说：“图片1没有变化。”'
    expect(extractMentionedReferenceNames(prompt, ['图片1', '图片10'])).toEqual(['图片10'])
  })

  it('never binds non-ordinal custom names without @', () => {
    expect(extractMentionedReferenceNames('造型图放左边', ['造型图'])).toEqual([])
    expect(extractMentionedReferenceNames('用@造型图', ['造型图'])).toEqual(['造型图'])
  })
})
