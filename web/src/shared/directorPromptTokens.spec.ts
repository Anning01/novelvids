import { describe, expect, it } from 'vitest'
import {
  findPlainDirectorCutDuration,
  splitDirectorDialogueLine,
  stripTrailingTotalDurationLine,
  sumDirectorSubcutDurations,
  sumPromptSegmentDurations,
  syncStoryboardSegmentTimeRanges,
} from './directorPromptTokens'

describe('directorPromptTokens', () => {
  it('无损拆分 1.5 台词行并忽略无对白占位', () => {
    expect(splitDirectorDialogueLine('台词：无对白')).toBeNull()
    expect(splitDirectorDialogueLine('台词：无')).toBeNull()
    expect(splitDirectorDialogueLine('Dialogue: None')).toBeNull()
    expect(splitDirectorDialogueLine('音效：玉盒闭合的清响')).toBeNull()

    const onscreen = '台词：[含笑递出] @{凌清寒}: 这一枚炼气丹，算是奖励你的！'
    const split1 = splitDirectorDialogueLine(onscreen)
    expect(split1).toEqual({
      prefix: '台词：[含笑递出] @{凌清寒}: ',
      speech: '这一枚炼气丹，算是奖励你的！',
    })
    expect(split1!.prefix + split1!.speech).toBe(onscreen)

    const osLine = '台词：[语气：低沉坚定] @{苏玄#重伤}(内心OS): 记住一点：从今往后只为自己修炼。'
    const split2 = splitDirectorDialogueLine(osLine)
    expect(split2).toEqual({
      prefix: '台词：[语气：低沉坚定] @{苏玄#重伤}(内心OS): ',
      speech: '记住一点：从今往后只为自己修炼。',
    })
    expect(split2!.prefix + split2!.speech).toBe(osLine)
  })

  it('识别 1.5 镜号行第 4 列纯秒数（含半角/全角竖线）并在汇总总时长时兼容两种标记', () => {
    const plainLine = '镜号：6 | 场次：夜晚 | 天衍宗宫殿内殿 | 2.5s | 近景 | 平视 | 固定 | 动作 | 备注：无'
    const matched = findPlainDirectorCutDuration(plainLine)
    expect(matched).toEqual({
      index: plainLine.indexOf('2.5s'),
      length: 4,
      seconds: 2.5,
      raw: '2.5s',
    })
    const fullwidthLine = '镜号：8 ｜ 场次：夜晚 ｜ 天衍宗宫殿内殿 ｜ 3.5s ｜ 中近景 ｜ 过肩镜头 ｜ 固定 ｜ 动作 ｜ 备注：无'
    expect(findPlainDirectorCutDuration(fullwidthLine)?.seconds).toBe(3.5)
    expect(
      findPlainDirectorCutDuration('镜号：6 | 场次：夜晚 | @{天衍宗宫殿内殿} | @{镜头时长:2.5s} | 近景 | 平视 | 固定 | 动作 | 备注：无'),
    ).toBeNull()

    const mixedPrompt = [
      '镜号：1 | 场次：夜晚 | @{天衍宗宫殿内殿} | @{镜头时长:2.5s} | 近景 | 平视 | 固定 | 动作 | 备注：无',
      '镜号：2 ｜ 场次：夜晚 ｜ @{天衍宗宫殿内殿} ｜ 3.5s ｜ 中景 ｜ 平视 ｜ 固定 ｜ 动作 ｜ 备注：无',
      'Shot: 3 | Scene: Night | @{Palace} | @{镜头时长:1.5s} | Close shot | Eye level | Static | Action | Note: None',
    ].join('\n')
    expect(sumDirectorSubcutDurations(mixedPrompt)).toBe(7.5)
    expect(sumDirectorSubcutDurations('普通 1.0 提示词 @{镜头时长:6s}')).toBeNull()
  })

  it('汇总 1.0 多分段与单段时长、同步重算时间范围，并清理遗留底部总时长尾行', () => {
    const legacy10 = [
      '【镜头描述】',
      '【镜头1 · @{镜头时长:3.5s} · 近景 · 递出玉盒】',
      '时间范围：0s-2s',
      '初始画面：玉盒打开',
      '【镜头2 · @{镜头时长:4.5s} · 中景 · 收盒转身】',
      '时间范围：2s-6s',
      '初始画面：转身走向殿门',
      '',
      '【特效规范】',
      '禁止：无',
      '允许：自然光',
      '',
      '总时长：@{镜头时长:6s}',
    ].join('\n')

    const stripped = stripTrailingTotalDurationLine(legacy10)
    expect(stripped).not.toContain('总时长：')
    const synced = syncStoryboardSegmentTimeRanges(stripped)
    expect(synced).toContain('时间范围：0s-3.5s')
    expect(synced).toContain('时间范围：3.5s-8s')
    expect(sumPromptSegmentDurations(synced)).toBe(8)

    expect(sumPromptSegmentDurations('【镜头1 · @{镜头时长:9s} · 中景 · 单段画面】')).toBe(9)
    expect(sumPromptSegmentDurations('优化稿片段一 @{镜头时长:4s}\n优化稿片段二 @{镜头时长:5s}')).toBe(9)
  })
})
