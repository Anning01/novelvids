import { describe, expect, it } from 'vitest'
import {
  buildVoiceReferenceMappings,
  injectEditableVoiceReferenceInstruction,
  renderVoiceReferenceInstruction,
} from './voiceReferencePrompt'

describe('可编辑音色参考 Prompt', () => {
  it('uses separate voice identities for simultaneous forms without matching sibling references', () => {
    const forms = [
      { assetId: 1, variantId: null, name: '苏玄', aliases: [], referenceId: 1 },
      { assetId: 1, variantId: 11, name: '苏玄#少年', aliases: ['苏玄'], referenceId: 2 },
      { assetId: 1, variantId: 12, name: '苏玄#婴儿', aliases: ['苏玄'], referenceId: 3 },
    ]
    expect(buildVoiceReferenceMappings({ prompt: '@{苏玄#婴儿}与@{苏玄#少年}', assets: forms }).map(mapping => mapping.referenceId)).toEqual([3, 2])
    expect(buildVoiceReferenceMappings({ prompt: '@{苏玄}', assets: forms }).map(mapping => mapping.referenceId)).toEqual([1, 2, 3])
  })
  const assets = [
    { assetId: 10, name: '总工程师', aliases: ['工程师'], referenceId: 21 },
    { assetId: 11, name: '林冲', aliases: [], referenceId: 22 },
  ]

  it('按旁白和角色在镜头中的引用顺序生成音频映射', () => {
    const mappings = buildVoiceReferenceMappings({
      prompt: '@林冲看向@总工程师。',
      promptParams: { narration: ['0.0s-1.0s: 旁白：清晨降临。'] },
      narratorReferenceId: 20,
      assets,
    })

    expect(mappings).toEqual([
      { referenceId: 20, kind: 'narrator', subjects: ['旁白'] },
      { referenceId: 22, kind: 'character', subjects: ['林冲'] },
      { referenceId: 21, kind: 'character', subjects: ['总工程师'] },
    ])
    expect(renderVoiceReferenceInstruction(mappings)).toContain('角色音色参考：')
    expect(renderVoiceReferenceInstruction(mappings)).toContain('@音频1 对应旁白')
    expect(renderVoiceReferenceInstruction(mappings)).toContain('@音频2 对应角色 @{林冲}')
    expect(renderVoiceReferenceInstruction(mappings)).toContain('该音频仅用于参考对应角色的音色')
    expect(renderVoiceReferenceInstruction(mappings)).toContain('不得复述样本原话')
  })

  it('角色缺少 @ 标注但存在台词时仍生成音色说明', () => {
    const mappings = buildVoiceReferenceMappings({
      prompt: '总工程师（低声）：开始执行。',
      assets,
    })

    expect(mappings).toEqual([
      { referenceId: 21, kind: 'character', subjects: ['总工程师'] },
    ])
  })

  it('注入到角色参考之后，不放在提示词末尾', () => {
    const mappings = [{
      referenceId: 21,
      kind: 'character' as const,
      subjects: ['总工程师'],
    }]
    const injected = injectEditableVoiceReferenceInstruction(
      '【角色 / 道具 / 场景引用】\n角色参考：@总工程师\n角色设定图：@总工程师\n\n【镜头描述】\n人物开口',
      mappings,
    )
    expect(injected).toContain('角色参考：@总工程师\n角色音色参考：\n@音频1 对应角色 @{总工程师}')
    expect(injected.indexOf('角色音色参考：')).toBeLessThan(injected.indexOf('【镜头描述】'))

    const adjusted = injected.replace('音域、语速和说话质感', '声音更低沉，语速更慢')
    expect(injectEditableVoiceReferenceInstruction(adjusted, mappings)).toBe(adjusted)
  })

  it('将旧版末尾音色段迁移到角色引用区', () => {
    const prompt = '【角色 / 道具 / 场景引用】\n角色参考：@林冲\n\n【镜头描述】\n林冲开口\n\n【音色参考】\n[音频1] 旧说明'
    const migrated = injectEditableVoiceReferenceInstruction(prompt, [{
      referenceId: 22,
      kind: 'character',
      subjects: ['林冲'],
    }])

    expect(migrated).not.toContain('【音色参考】')
    expect(migrated).toContain('角色参考：@林冲\n角色音色参考：\n@音频1 对应角色 @{林冲}')
  })

  it('将已有的方括号音频引用升级为 @ 引用并补齐角色映射', () => {
    const prompt = '【角色 / 道具 / 场景引用】\n角色参考：@{林冲}\n角色音色参考：\n[音频1] 仅用于参考角色“林冲”的音色。'
    const migrated = injectEditableVoiceReferenceInstruction(prompt, [{
      referenceId: 22,
      kind: 'character',
      subjects: ['林冲'],
    }])

    expect(migrated).toContain('@音频1 对应角色 @{林冲}；该音频仅用于参考对应角色的音色。')
    expect(migrated).not.toContain('[音频1]')
  })

  it('在分镜解析 1.5 的 ### 素材引用 区块内原位注入角色音色参考', () => {
    const directorPrompt = [
      '画风: 电影感',
      '',
      '### 素材引用',
      '【人物】',
      '@{苏玄}对应苏玄，只采用外貌、发型和服装。',
      '【场景】',
      '@{杂役峰山脚}参考杂役峰山脚，只采用空间布局、建筑和光线，不采用图中人物。',
      '',
      '### 画面描写',
      '',
      '[画面美学风格]：Shot on ARRI Alexa 65',
    ].join('\n')
    const injected = injectEditableVoiceReferenceInstruction(directorPrompt, [{
      referenceId: 31,
      kind: 'character',
      subjects: ['苏玄'],
    }])
    expect(injected).not.toContain('【角色 / 道具 / 场景引用】')
    expect(injected.indexOf('角色音色参考：')).toBeGreaterThan(injected.indexOf('### 素材引用'))
    expect(injected.indexOf('角色音色参考：')).toBeLessThan(injected.indexOf('### 画面描写'))
  })
})

it('recognizes English narrator and names with spaces from structured tracks', () => {
  const mappings = buildVoiceReferenceMappings({
    prompt: 'A quiet room.',
    promptParams: {
      narration: ['0s-1s: Narrator (calm): It was late.'],
      dialogue: ['1s-3s: @{Alex Reed} (quiet): Stay here.'],
    },
    narratorReferenceId: 9,
    assets: [{ assetId: 1, name: 'Alex Reed', aliases: [], referenceId: 10 }],
  })
  expect(mappings.map(item => [item.referenceId, item.kind])).toEqual([[9, 'narrator'], [10, 'character']])
})
