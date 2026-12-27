import { describe, expect, it } from 'vitest'
import { parseGenerationError } from './generationError'

describe('parseGenerationError', () => {
  it('translates sensitive input text errors and extracts request id into technical details', () => {
    const raw = 'The request failed because the input text may contain sensitive information. Request id: 021798012329859165bc15045f54b6c23df9ed30a576e'
    const parsed = parseGenerationError(raw)
    expect(parsed.title).toBe('提示词未通过安全审核')
    expect(parsed.summary).toBe('提示词触发安全审核，请调整描述后重试')
    expect(parsed.detail).toContain('敏感词')
    expect(parsed.requestId).toBe('021798012329859165bc15045f54b6c23df9ed30a576e')
    expect(parsed.hasTechnicalDetails).toBe(true)
    expect(parsed.raw).toBe(raw)
  })

  it('handles reference image privacy/sensitive errors', () => {
    const raw = 'The request failed because the input image may contain real person. Request id: req-456 (InputImageSensitiveContentDetected.PrivacyInformation)（HTTP 400，request_id=req-456）'
    const parsed = parseGenerationError(raw)
    expect(parsed.title).toBe('参考图未通过安全审核')
    expect(parsed.requestId).toBe('req-456')
    expect(parsed.httpStatus).toBe(400)
    expect(parsed.errorCode).toBe('InputImageSensitiveContentDetected.PrivacyInformation')
  })

  it('handles rate limit and quota errors', () => {
    expect(parseGenerationError('Too many requests, rate limit exceeded').title).toBe('请求过于频繁')
    expect(parseGenerationError('Insufficient quota balance（HTTP 402）').title).toBe('账户额度不足')
  })

  it('strips request id from unknown errors without losing the core message', () => {
    const parsed = parseGenerationError('图片供应商请求失败：分辨率组合暂不支持 Request id: abc-999')
    expect(parsed.title).toBe('生成失败')
    expect(parsed.summary).toBe('分辨率组合暂不支持')
    expect(parsed.requestId).toBe('abc-999')
    expect(parsed.hasTechnicalDetails).toBe(true)
  })

  it('classifies gpt-image output guardrail and Chinese content policy rejections cleanly', () => {
    const outGuardrail = parseGenerationError(
      '生图供应商请求失败：We’re so sorry, but the image we created may violate our guardrails around violence. If you think we got it wrong, please retry or edit your prompt.（HTTP 400）',
    )
    expect(outGuardrail.title).toBe('生成结果未通过安全审核')
    expect(outGuardrail.httpStatus).toBe(400)

    const policyZh = parseGenerationError(
      '生图供应商请求失败：非常抱歉，该提示可能违反了我们的内容政策。如果你认为此判断有误，请重试或修改提示语。（HTTP 400）',
    )
    expect(policyZh.title).toBe('内容未通过安全审核')
    expect(policyZh.httpStatus).toBe(400)
  })
})
