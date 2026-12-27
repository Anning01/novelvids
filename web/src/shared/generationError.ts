import { tr } from '@/i18n'

export interface FriendlyGenerationError {
  /** 简短中文标题，用于错误横幅/卡片抬头 */
  title: string
  /** 一句话中文摘要，用于卡片、历史列表行与 toast */
  summary: string
  /** 详细中文说明与可操作建议，用于详情横幅 */
  detail: string
  /** 去除技术尾巴后的干净原因文本 */
  cleanMessage: string
  /** 原始报错原文 */
  raw: string
  errorCode?: string
  requestId?: string
  httpStatus?: number
  /** 是否存在值得折叠展示的技术信息 */
  hasTechnicalDetails: boolean
}

function stripTechnicalFields(raw: string): {
  clean: string
  errorCode?: string
  requestId?: string
  httpStatus?: number
} {
  let message = raw.trim()
  let errorCode: string | undefined
  let requestId: string | undefined
  let httpStatus: number | undefined

  const boundary = message.lastIndexOf('\n\n')
  const trailer = boundary >= 0 ? message.slice(boundary + 2) : ''
  if (
    trailer
    && trailer
      .split('\n')
      .every(line => /^(?:(?:error_code|request_id)=[\w.-]+|param=[\w.[\]-]+|HTTP [45]\d\d)$/u.test(line))
  ) {
    message = message.slice(0, boundary).trimEnd()
    errorCode = /^error_code=([\w.-]+)$/mu.exec(trailer)?.[1]
    requestId = /^request_id=([\w.-]+)$/mu.exec(trailer)?.[1]
    const status = /^HTTP ([45]\d\d)$/mu.exec(trailer)?.[1]
    httpStatus = status ? Number(status) : undefined
  } else {
    const http = /[（(]HTTP\s+([45]\d\d)(?:[，,]\s*request_id=([\w.-]+))?[）)]$/iu.exec(message)
    if (http) {
      httpStatus = Number(http[1])
      requestId = http[2]
      message = message.slice(0, http.index).trimEnd()
    }
    const code = /(?:（([\w.-]+)）|\s*\(([\w.-]+)\))$/u.exec(message)
    if (code) {
      errorCode = code[1] ?? code[2]
      if (http || /Request id:\s*[\w.-]+\s*$/iu.test(message.slice(0, code.index))) {
        message = message.slice(0, code.index).trimEnd()
      }
    }
    const trace = /(?:^|\s)[.。]?\s*Request\s*id\s*[:：=]\s*([\w.-]+)\.?$/iu.exec(message)
    if (trace) {
      requestId ??= trace[1]
      message = message.slice(0, trace.index).trimEnd()
    }
  }

  // 再兜底清除残留的 Request id 片段（可能位于句中或末尾）
  const inlineTrace = /\s*Request\s*id\s*[:：=]\s*([\w.-]+)\.?/iu.exec(message)
  if (inlineTrace) {
    requestId ??= inlineTrace[1]
    message = `${message.slice(0, inlineTrace.index)} ${message.slice(inlineTrace.index + inlineTrace[0].length)}`.trim()
  }

  message = message
    .replace(/^(?:视频|图片|图像)?供应商(?:请求)?失败[：:]\s*/u, '')
    .replace(/^(?:图片|图像|视频)生成失败[：:]\s*/u, '')
    .trim()

  return { clean: message, errorCode, requestId, httpStatus }
}

interface PatternRule {
  test: (haystack: string, httpStatus?: number) => boolean
  title: () => string
  summary: () => string
  detail: () => string
}

const RULES: PatternRule[] = [
  {
    test: text =>
      /input\s*text\s*(?:may\s*)?contain\s*sensitive|InputTextSensitiveContentDetected|text.*sensitive|sensitive.*input\s*text/i.test(text),
    title: () => tr('提示词未通过安全审核'),
    summary: () => tr('提示词触发安全审核，请调整描述后重试'),
    detail: () => tr('当前描述中可能包含敏感词（如死亡、丧亲、血腥、暴力或隐私相关措辞），建议弱化或替换后再重新生成。'),
  },
  {
    test: text =>
      /input\s*image.*(?:sensitive|real\s*person|privacy)|InputImageSensitiveContentDetected/i.test(text),
    title: () => tr('参考图未通过安全审核'),
    summary: () => tr('参考图触发安全审核，请更换参考图后重试'),
    detail: () => tr('上传或引用的参考图可能包含敏感内容或真人隐私，请更换参考图后再试。'),
  },
  {
    test: text =>
      /output\s*(?:image|video)?.*sensitive|Output(?:Image|Video)SensitiveContentDetected|(?:the\s+)?image\s+we\s+created.*(?:violat|guardrail)|generated\s+(?:image|video).*(?:violat|guardrail)|生成的(?:图片|画面|视频).*(?:违规|违反|政策|策略)/i.test(text),
    title: () => tr('生成结果未通过安全审核'),
    summary: () => tr('生成画面未通过安全审核，请调整描述后重试'),
    detail: () => tr('模型生成的画面触发了内容安全拦截，建议换一种更温和的画面描述后重试。'),
  },
  {
    test: text =>
      /sensitive\s*information|content\s*(?:policy|moderation|filter|safety)|content_policy|safety\s*(?:system|check|filter)|guardrails?|unsafe\s*content|nsfw|内容政策|内容安全|安全策略|违规|敏感信息|内容审核/i.test(text),
    title: () => tr('内容未通过安全审核'),
    summary: () => tr('内容触发安全审核，请调整描述或参考图后重试'),
    detail: () => tr('当前提示词或参考图触发了平台安全审核，请适当修改措辞或更换素材后重新生成。'),
  },
  {
    test: (text, status) =>
      status === 429 || /rate\s*limit|too\s*many\s*requests|throttl|频率|并发超限|限流/i.test(text),
    title: () => tr('请求过于频繁'),
    summary: () => tr('模型请求过于频繁，请稍等片刻后重试'),
    detail: () => tr('当前模型调用频率达到上限，请等待几秒后重新提交。'),
  },
  {
    test: (text, status) =>
      status === 402 || /insufficient|quota\s*exceeded|balance|billing|余额不足|额度不足|欠费/i.test(text),
    title: () => tr('账户额度不足'),
    summary: () => tr('账户余额或模型额度不足，请检查后重试'),
    detail: () => tr('当前账户余额或该模型配额不足，请充值或切换到其他可用模型后再试。'),
  },
  {
    test: (text, status) =>
      status === 504 || status === 502 || status === 503 || /timeout|timed\s*out|deadline\s*exceeded|network|connection\s*(?:reset|refused|closed)|服务繁忙|超时/i.test(text),
    title: () => tr('模型服务响应超时'),
    summary: () => tr('模型服务暂时繁忙或超时，请稍后重试'),
    detail: () => tr('上游模型服务暂时繁忙或网络波动，内容未被修改，请稍后点击重新生成。'),
  },
  {
    test: (text, status) =>
      status === 401 || status === 403 || /unauthorized|invalid\s*api\s*key|authentication|鉴权失败|密钥无效/i.test(text),
    title: () => tr('模型鉴权失败'),
    summary: () => tr('模型密钥无效或已过期，请检查模型配置'),
    detail: () => tr('当前模型配置的密钥或授权未能通过校验，请在设置中检查模型配置后再试。'),
  },
]

export function parseGenerationError(rawError: string, fallbackTitle?: string): FriendlyGenerationError {
  const raw = (rawError || '').trim()
  const { clean, errorCode, requestId, httpStatus } = stripTechnicalFields(raw)
  const haystack = `${clean} ${errorCode || ''}`

  for (const rule of RULES) {
    if (rule.test(haystack, httpStatus)) {
      const detail = rule.detail()
      return {
        title: rule.title(),
        summary: rule.summary(),
        detail,
        cleanMessage: clean,
        raw,
        errorCode,
        requestId,
        httpStatus,
        hasTechnicalDetails: Boolean(raw && (requestId || errorCode || httpStatus || raw !== detail)),
      }
    }
  }

  const title = fallbackTitle || tr('生成失败')
  const display = clean || tr('图片生成失败，请检查提示词或模型参数后重试')
  return {
    title,
    summary: display,
    detail: display,
    cleanMessage: clean,
    raw,
    errorCode,
    requestId,
    httpStatus,
    hasTechnicalDetails: Boolean(requestId || errorCode || httpStatus || (raw && raw !== display)),
  }
}
