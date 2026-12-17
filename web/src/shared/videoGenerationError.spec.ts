import { describe, expect, it } from 'vitest'
import { formatVideoGenerationError } from './videoGenerationError'

describe('formatVideoGenerationError', () => {
  it.each([
    ['invalid_inputs', '参考音频合计 16.44 秒，最多 15 秒。'],
    ['ReferenceMediaTotalSizeExceeded', '参考素材共 54.3 MB，当前上限为 50 MB。'],
    ['OutputVideoSensitiveContentDetected', 'This specific shot failed the final review.'],
    ['UnexpectedValidatorV7', '字段 (duration) 校验失败。\n实际为 17 秒（最大 15 秒）。'],
  ])('shows the business message verbatim for %s', (code, message) => {
    const raw = message + '\n\nerror_code=' + code + '\nrequest_id=req-123\nparam=audios[1]\nHTTP 422'
    expect(formatVideoGenerationError(raw)).toMatchObject({
      message, raw, errorCode:code, requestId:'req-123', param:'audios[1]', httpStatus:422,
    })
  })

  it.each([
    ["input image 'content[2]' may contain real person Request id: upstream-123（InputImageSensitiveContentDetected.PrivacyInformation）", 2, 'InputImageSensitiveContentDetected.PrivacyInformation'],
    ['resource download failed: content[1].image_uri Request id: upstream-123（InvalidParameterValue）', 1, 'InvalidParameterValue'],
    ['resource download failed: content[1].video_url（InvalidParameter）（HTTP 400，request_id=upstream-123）', undefined, 'InvalidParameter'],
    ['output video may contain sensitive information Request id: upstream-123（OutputVideoSensitiveContentDetected）', undefined, 'OutputVideoSensitiveContentDetected'],
  ])('keeps technical fields for historical records', (raw, index, code) => {
    const detail = formatVideoGenerationError(String(raw))
    expect(detail.referenceImageNumber).toBe(index)
    expect(detail.errorCode).toBe(code)
    expect(detail.requestId).toBe('upstream-123')
    expect(detail.message).not.toContain('Request id:')
  })

  it('does not remove parenthesized business text or normalize whitespace', () => {
    const message = '图片大小 (max) 不符合要求。\n按  50 MiB 校验。'
    expect(formatVideoGenerationError(message).message).toBe(message)
  })

  it('shows the transport cause without exposing a provider address', () => {
    const raw = '接口网络请求失败：连接接口超时（ConnectTimeout）；timed out'
    const detail = formatVideoGenerationError(raw)
    expect(detail.message).toBe(raw)
    expect(detail.message).toContain('连接接口超时')
    expect(detail.message).not.toMatch(/https?:\/\//)
  })
})
