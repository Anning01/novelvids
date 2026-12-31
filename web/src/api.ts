import type { SheetHistory } from '@/shared/storyboardSheetHistory'
import { generationRequest, finishGenerationRequest } from '@/shared/generationRequests'

import { tr } from '@/i18n'
import type { BillingQueryFilters, EmailTemplateItem, ModelPricing, ProjectEpisodesOverview, ProjectOverview, PublicLegalDocumentsPayload, PublicSystemSettings, RegisterInput, StudioReleaseStatus } from './types'
import type { BillingStatement, BillingStatementFilters, BillingStatementParties } from './types'
import { diagnosticScope, recordRequestFailure, diagnosticReport, type DiagnosticEntry } from '@/shared/diagnostics'
import { downloadFile, saveBlob } from '@/shared/downloadFile'
import { waitForTaskPollSlot } from '@/shared/taskPollScheduler'
import type { AiModelConfig, AiTask, AllEnums, Asset, AssetActiveGeneration, AssetGenerationRecord, AssetMergeResult, AssetReferencePromptPreview, AssetVariant, AudioAgentCapabilities, AudioAgentMessage, AudioAgentStreamEvent, AudioAgentTurnPayload, AudioDraftPatchPayload, AudioPromptOptimizeEvent, AudioPromptOptimizePayload, AudioReference, AudioTaskStartPayload, AuthMe, AuthStatus, BillingProject, BillingProjectDetail, BillingRecord, BillingSummary, Chapter, CustomVisualStylePayload, DigitalHuman, ErasureCapabilities, ErasureHistoryEpisode, ErasureHistoryProject, ErasureKind, ErasureTaskCreatePayload, ErasureTaskItem, ErasureUploadResult, GeneralConfig, GenerationCapabilities, ImageGenerationModel, InviteItem, MemberItem, Novel, NovelMeta, PaginationResponse, RechargeOrder, RechargeOrderDetail, RechargeOrderItem, RemakeCapabilities, RemakeHistoryEpisode, RemakeHistoryProject, RemakeProgressSnapshot, RemakeProjectCreate, RemakeProjectCreateResult, RemakeUpload, Scene, SingleResponse, StoryboardStrategy, TeamItem, TeamRole, UploadPolicy, UploadResult, UserItem, UserStats, Video, VideoGenerationModel, VideoGenerationOptions, VideoMergeResult, VideoReferenceMedia, VisualStyleItem, WorkbenchBootstrap, WorkbenchCapabilities } from './types'

// API 基地址：默认同源相对路径；分离部署时打包传入 VITE_API_BASE（后端根地址，不含 /api）
// 例：VITE_API_BASE=https://api.example.com npm run build
export const API_BASE = ((import.meta.env.VITE_API_BASE ?? '') as string).replace(/\/+$/, '') + '/api'
const BASE = API_BASE

/** 媒体地址解析：设置了 VITE_API_BASE 时，把后端返回的相对 /media 路径前缀为后端域名。 */
export function mediaUrl(path: string | null | undefined): string {
  if (!path) return ''
  if (!path.startsWith('/media')) return path
  const base = ((import.meta.env.VITE_API_BASE ?? '') as string).replace(/\/+$/, '')
  if (!base) return path
  return `${base}${path}`
}

/** 落库媒体引用：OSS 直传时优先存对象 key（读取时由后端重新签发），
 *  避免把有效期有限的签名 URL 持久化；本地模式回退到 /media 路径。 */
export function persistedMediaRef(uploaded: { key?: string; url?: string; filename: string }): string {
  return uploaded.key || uploaded.url || `/media/${uploaded.filename}`
}
export const AUTH_TOKEN_KEY = 'novelvids_token'
export const ACTIVE_TEAM_KEY = 'novelvids_active_team'

export function getAuthToken(): string | null {
  return localStorage.getItem(AUTH_TOKEN_KEY)
}
export function setAuthToken(token: string): void {
  localStorage.setItem(AUTH_TOKEN_KEY, token)
}
export function clearAuthToken(): void {
  localStorage.removeItem(AUTH_TOKEN_KEY)
}
export function redirectToLogin(): void {
  if (window.location.hash !== '#/login') window.location.hash = '#/login'
}
export function getActiveTeamId(): number | null {
  const raw = localStorage.getItem(ACTIVE_TEAM_KEY)
  const value = raw ? Number(raw) : NaN
  return Number.isFinite(value) && value > 0 ? value : null
}
export function setActiveTeamId(teamId: number | null): void {
  if (teamId === null) localStorage.removeItem(ACTIVE_TEAM_KEY)
  else localStorage.setItem(ACTIVE_TEAM_KEY, String(teamId))
}

/** 鉴权请求头（不含 Content-Type）：JSON 请求额外补 Content-Type，FormData 上传不设。 */
export function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = {}
  const token = getAuthToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const teamId = getActiveTeamId()
  if (teamId !== null) headers['X-Team-Id'] = String(teamId)
  return headers
}

const isGenerationRequest = (url: string) => /^\/(?:asset\/(?:reference\/\d+|reference-batch)|chapter\/extract\/\d+|novel\/\d+\/(?:analyze|cover)|scene\/(?:generate\/|chapter\/\d+\/optimize-prompts|\d+\/storyboard-sheet)|video\/(?:generate\/|batch|merge|exports(?:\/\d+\/enhance|\/video\/\d+)?))(?:\?|$)/.test(url)

export class ApiRequestError extends Error {
  constructor(
    message: string,
    readonly code: number,
    readonly httpStatus: number,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(message)
  }
}

export function retryableStatusError(error: unknown) {
  if (error instanceof ApiRequestError) return error.code === 408 || error.code === 429 || error.code >= 500
  return error instanceof TypeError || error instanceof SyntaxError || error instanceof DOMException && error.name === 'TimeoutError'
}

function currentDiagnosticScope() {
  const scope = JSON.stringify([getAuthToken(),getActiveTeamId()])
  diagnosticScope(scope)
  return scope
}

export async function exportDiagnostics() {
  const scope = currentDiagnosticScope()
  let tasks: DiagnosticEntry[] = []
  let available = true
  try {
    tasks = (await request<SingleResponse<DiagnosticEntry[]>>('/diagnostics/recent')).data
  } catch {
    available = false
  }
  if (scope !== currentDiagnosticScope()) throw new Error(tr('登录状态已变化，请重新导出'))
  const report = diagnosticReport(scope, tasks, available)
  saveBlob(new Blob([JSON.stringify(report,null,2)], {type:'application/json'}),
    `novelvids-diagnostics-${report.exported_at.replace(/[:.]/g,'-')}.json`)
  return available
}

export async function resetGenerationRequest(url: string, body?: BodyInit | null): Promise<void> {
  const receipt = await generationRequest(JSON.stringify([getAuthToken(), getActiveTeamId()]), url, body)
  finishGenerationRequest(receipt.key)
}

export async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const headers: Record<string, string> = options?.body instanceof FormData
    ? authHeaders()
    : { 'Content-Type': 'application/json', ...authHeaders() }
  const generation = isGenerationRequest(url)
    ? await generationRequest(JSON.stringify([getAuthToken(), getActiveTeamId()]), url, options?.body) : null
  if (generation) headers['X-Creation-Request-Id'] = generation.id
  const scope = currentDiagnosticScope()
  const method = options?.method || 'GET'
  let response: Response
  try {
    response = await fetch(BASE + url, { headers, ...options })
  } catch (error) {
    if (!options?.signal?.aborted) recordRequestFailure(scope, url, method, 0, 0)
    throw error
  }
  const payload = await response.json().catch((error: unknown) => {
    if (!(error instanceof SyntaxError)) throw error
    const code = response.ok ? 502 : response.status
    recordRequestFailure(scope, url, method, response.status, code)
    throw new ApiRequestError(response.status === 413
      ? tr('上传内容超过服务器允许的大小，请减小文件后重试')
      : tr('服务暂不可用，请稍后重试'), code, response.status)
  })
  if (!response.ok || payload.code !== 0) {
    recordRequestFailure(scope, url, method, response.status, Number(payload.code) || response.status)
    if (payload.code === 401 && getAuthToken()) {
      clearAuthToken()
      redirectToLogin()
    }
    const rawRetryAfter = response.headers?.get?.('Retry-After')?.trim()
    const parsedRetryAfter = rawRetryAfter ? Number.parseInt(rawRetryAfter, 10) : Number.NaN
    const retryAfterSeconds = Number.isFinite(parsedRetryAfter) && parsedRetryAfter > 0 ? parsedRetryAfter : null
    throw new ApiRequestError(
      payload.message || payload.detail || tr('请求失败'),
      Number(payload.code) || response.status,
      response.status,
      retryAfterSeconds,
    )
  }
  if (generation) finishGenerationRequest(generation.key)
  return payload
}
function qs(params: object) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== '') query.set(key, String(value)) })
  const value = query.toString()
  return value ? `?${value}` : ''
}

const TASK_BATCH_MAX_IDS = 100

interface TaskBatchWaiter {
  id: string
  canonicalId: string
  signal?: AbortSignal
  settled: boolean
  resolve: (value: SingleResponse<AiTask>) => void
  reject: (reason: unknown) => void
  cleanupAbort?: () => void
}

interface PendingTaskBatchBucket {
  scheduled: boolean
  waiters: TaskBatchWaiter[]
}

const pendingTaskBatchBuckets = new Map<string, PendingTaskBatchBucket>()

function makeTaskAbortError(signal?: AbortSignal): unknown {
  return signal?.reason ?? new DOMException('Aborted', 'AbortError')
}

function fetchTasksBatchDirect(ids: string[], signal?: AbortSignal): Promise<SingleResponse<Record<string, AiTask>>> {
  const unique = [...new Set(ids.map(item => String(item || '').trim()).filter(Boolean))]
  if (!unique.length) return Promise.resolve({ code: 0, message: 'ok', data: {} })
  return request<SingleResponse<Record<string, AiTask>>>(`/task/batch${qs({ ids: unique.join(',') })}`, signal ? { signal } : undefined)
}

async function flushTaskBatchChunk(waiters: TaskBatchWaiter[]): Promise<void> {
  const active = waiters.filter(item => !item.settled)
  if (!active.length) return
  const hasCallerSignal = active.some(item => Boolean(item.signal))
  const batchController = hasCallerSignal ? new AbortController() : null
  if (batchController) {
    const checkAllAborted = () => {
      if (active.every(item => item.settled) && !batchController.signal.aborted) {
        batchController.abort()
      }
    }
    for (const waiter of active) {
      if (waiter.signal) {
        const prevCleanup = waiter.cleanupAbort
        const onInFlightAbort = () => checkAllAborted()
        waiter.signal.addEventListener('abort', onInFlightAbort, { once: true })
        waiter.cleanupAbort = () => {
          prevCleanup?.()
          waiter.signal?.removeEventListener('abort', onInFlightAbort)
        }
      }
    }
  }

  const uniqueIds: string[] = []
  const seenCanonical = new Set<string>()
  for (const waiter of active) {
    if (!seenCanonical.has(waiter.canonicalId)) {
      seenCanonical.add(waiter.canonicalId)
      uniqueIds.push(waiter.id)
    }
  }

  try {
    if (uniqueIds.length === 1) {
      const single = await request<SingleResponse<AiTask>>(
        `/task/${encodeURIComponent(uniqueIds[0]!)}`,
        batchController ? { signal: batchController.signal } : undefined,
      )
      for (const waiter of active) {
        waiter.cleanupAbort?.()
        if (!waiter.settled) {
          waiter.settled = true
          waiter.resolve(single)
        }
      }
      return
    }

    const batch = await fetchTasksBatchDirect(uniqueIds, batchController?.signal)
    const byCanonical = new Map<string, AiTask>()
    for (const [key, task] of Object.entries(batch.data || {})) {
      byCanonical.set(key.toLowerCase(), task)
    }
    for (const waiter of active) {
      waiter.cleanupAbort?.()
      if (waiter.settled) continue
      waiter.settled = true
      const found = byCanonical.get(waiter.canonicalId) ?? batch.data?.[waiter.id]
      if (found) {
        waiter.resolve({ code: batch.code, message: batch.message, data: found })
      } else {
        waiter.reject(new ApiRequestError(tr('任务不存在'), 404, 404))
      }
    }
  } catch (error) {
    for (const waiter of active) {
      waiter.cleanupAbort?.()
      if (!waiter.settled) {
        waiter.settled = true
        waiter.reject(waiter.signal?.aborted ? makeTaskAbortError(waiter.signal) : error)
      }
    }
  }
}

function coalescedFetchTask(id: string, signal?: AbortSignal): Promise<SingleResponse<AiTask>> {
  if (signal?.aborted) return Promise.reject(makeTaskAbortError(signal))
  const cleanId = String(id || '').trim()
  const canonicalId = cleanId.toLowerCase()
  const scopeKey = JSON.stringify([getAuthToken(), getActiveTeamId()])
  let bucket = pendingTaskBatchBuckets.get(scopeKey)
  if (!bucket) {
    bucket = { scheduled: false, waiters: [] }
    pendingTaskBatchBuckets.set(scopeKey, bucket)
  }
  const targetBucket = bucket
  return new Promise<SingleResponse<AiTask>>((resolve, reject) => {
    const waiter: TaskBatchWaiter = {
      id: cleanId,
      canonicalId,
      signal,
      settled: false,
      resolve,
      reject,
    }
    if (signal) {
      const onAbort = () => {
        if (waiter.settled) return
        waiter.settled = true
        waiter.cleanupAbort?.()
        reject(makeTaskAbortError(signal))
      }
      signal.addEventListener('abort', onAbort, { once: true })
      waiter.cleanupAbort = () => signal.removeEventListener('abort', onAbort)
    }
    targetBucket.waiters.push(waiter)
    if (!targetBucket.scheduled) {
      targetBucket.scheduled = true
      queueMicrotask(() => {
        if (pendingTaskBatchBuckets.get(scopeKey) === targetBucket) {
          pendingTaskBatchBuckets.delete(scopeKey)
        }
        const ready = targetBucket.waiters.filter(item => !item.settled)
        if (!ready.length) return
        const waitersByCanonical = new Map<string, TaskBatchWaiter[]>()
        for (const item of ready) {
          const group = waitersByCanonical.get(item.canonicalId)
          if (group) group.push(item)
          else waitersByCanonical.set(item.canonicalId, [item])
        }
        const chunks: TaskBatchWaiter[][] = []
        let currentWaiters: TaskBatchWaiter[] = []
        let currentCount = 0
        for (const group of waitersByCanonical.values()) {
          if (currentCount >= TASK_BATCH_MAX_IDS) {
            chunks.push(currentWaiters)
            currentWaiters = []
            currentCount = 0
          }
          currentCount += 1
          currentWaiters.push(...group)
        }
        if (currentWaiters.length) chunks.push(currentWaiters)
        for (const chunk of chunks) {
          void flushTaskBatchChunk(chunk)
        }
      })
    }
  })
}

export function uploadWithProgress(
  url: string,
  body: FormData | Blob,
  headers: Record<string, string>,
  onProgress?: (percent: number) => void,
  method: 'POST' | 'PUT' = 'POST',
): Promise<{ status: number; text: string }> {
  const scope = currentDiagnosticScope()
  const modulePath = url.startsWith(BASE + '/') ? url.slice(BASE.length) : '/external-upload'
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open(method, url)
    Object.entries(headers).forEach(([name, value]) => xhr.setRequestHeader(name, value))
    xhr.upload.onprogress = event => {
      if (event.lengthComputable && event.total > 0) {
        onProgress?.(Math.round((event.loaded / event.total) * 100))
      }
    }
    xhr.upload.onload = () => onProgress?.(100)
    xhr.onerror = () => {
      recordRequestFailure(scope, modulePath, method, 0, 0)
      reject(new Error(tr('视频上传失败，请检查网络后重试')))
    }
    xhr.onabort = () => reject(new Error(tr('视频上传已取消')))
    xhr.onload = () => {
      if (xhr.status >= 400) recordRequestFailure(scope, modulePath, method, xhr.status, xhr.status)
      resolve({ status: xhr.status, text: xhr.responseText })
    }
    xhr.send(body)
  })
}

async function directFetchUpload(policy: UploadPolicy, file: File): Promise<Response> {
  if (policy.method === 'PUT') {
    const headers: Record<string, string> = {
      ...(policy.headers ?? {}),
    }
    if (!headers['Content-Type'] && !headers['content-type']) {
      headers['Content-Type'] = file.type || 'application/octet-stream'
    }
    return fetch(policy.upload_url!, { method: 'PUT', headers, body: file })
  }
  const form = new FormData()
  Object.entries(policy.fields ?? {}).forEach(([name, value]) => form.append(name, String(value)))
  form.append('file', file)
  return fetch(policy.upload_url!, { method: 'POST', body: form })
}

export async function requestAllPages<T>(urlForPage: (page: number, pageSize: number) => string, pageSize = 100): Promise<PaginationResponse<T>> {
  const first = await request<PaginationResponse<T>>(urlForPage(1, pageSize))
  const pageCount = first.data.pagination.pages
  if (pageCount <= 1) return first
  const remaining: PaginationResponse<T>[] = []
  // 有上千章节时也不一次性并发打满服务端；按小批次顺序聚合全部页。
  for (let firstPage = 2; firstPage <= pageCount; firstPage += 4) {
    const lastPage = Math.min(pageCount, firstPage + 3)
    const batch = await Promise.all(
      Array.from(
        { length: lastPage - firstPage + 1 },
        (_, index) => request<PaginationResponse<T>>(urlForPage(firstPage + index, pageSize)),
      ),
    )
    remaining.push(...batch)
  }
  const items = [first, ...remaining].flatMap(response => response.data.items)
  return {
    ...first,
    data: {
      items,
      pagination: { ...first.data.pagination, total: items.length, page: 1, page_size: items.length },
    },
  }
}

async function streamRemakeProgress(
  novelId: number,
  onSnapshot: (snapshot: RemakeProgressSnapshot) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`${BASE}/remake/projects/${novelId}/events`, {
    headers: { ...authHeaders(), Accept: 'text/event-stream' },
    cache: 'no-store',
    signal,
  })
  if (!response.ok) {
    if (response.status === 401) {
      clearAuthToken()
      redirectToLogin()
    }
    throw new Error(tr('拆解进度连接失败（{p0}）', { p0: response.status }))
  }
  if (!response.body) throw new Error(tr('浏览器无法读取拆解进度事件流'))

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const consume = (final = false) => {
    buffer += final ? decoder.decode() : ''
    const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
    buffer = blocks.pop() || ''
    for (const block of blocks) {
      const data = block
        .split('\n')
        .filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).trimStart())
        .join('\n')
      if (data) onSnapshot(JSON.parse(data) as RemakeProgressSnapshot)
    }
  }
  while (!signal.aborted) {
    const { done, value } = await reader.read()
    if (done) {
      consume(true)
      break
    }
    buffer += decoder.decode(value, { stream: true })
    consume()
  }
}

export const api = {
  applyVideoDefaults: (id: number, chapterId: number, settings: import('./types').VideoDefaults, remember: boolean) => request<SingleResponse<{ settings: import('./types').VideoDefaults; scene_count: number; remembered: boolean }>>(`/novel/${id}/video-defaults`, { method: 'POST', body: JSON.stringify({ chapter_id: chapterId, settings, remember }) }),
  projectOverview: () => request<SingleResponse<ProjectOverview>>('/novel/overview'),
  projectEpisodes: (novelId: number, signal?: AbortSignal) => request<SingleResponse<ProjectEpisodesOverview>>(`/novel/${novelId}/episodes`, signal ? { signal } : undefined),
  remakeCapabilities: (novelId?: number) => request<SingleResponse<RemakeCapabilities>>(`/remake/capabilities${qs({ novel_id: novelId })}`),
  async uploadRemakeVideo(file: File, onProgress?: (percent: number) => void): Promise<RemakeUpload> {
    const contentType = file.type || 'application/octet-stream'
    const policyResponse = await request<SingleResponse<{
      direct: boolean
      provider?: string
      upload_token?: string
      object_key?: string
      method?: 'POST' | 'PUT'
      upload_url?: string
      headers?: Record<string, string>
      fields?: Record<string, string>
    }>>(`/remake/uploads/policy${qs({
      filename: file.name,
      content_type: contentType,
      size_bytes: file.size,
    })}`)
    if (policyResponse.data.direct) {
      const policy = policyResponse.data
      if (!policy.upload_url || !policy.object_key) throw new Error(tr('对象存储上传策略不完整'))
      const isPut = policy.method === 'PUT'
      let body: FormData | Blob = file
      let directHeaders: Record<string, string> = {}
      if (isPut) {
        directHeaders = { ...(policy.headers ?? {}) }
        if (!directHeaders['Content-Type'] && !directHeaders['content-type']) {
          directHeaders['Content-Type'] = contentType
        }
      } else {
        const form = new FormData()
        Object.entries(policy.fields ?? {}).forEach(([name, value]) => form.append(name, value))
        form.append('file', file)
        body = form
      }
      const uploaded = await uploadWithProgress(policy.upload_url, body, directHeaders, onProgress, isPut ? 'PUT' : 'POST')
      if (uploaded.status < 200 || uploaded.status >= 300) throw new Error(tr('视频直传失败，请稍后重试'))
      const finalized = await request<SingleResponse<RemakeUpload>>('/remake/uploads/finalize', {
        method: 'POST',
        body: JSON.stringify({ object_key: policy.object_key, original_filename: file.name }),
      })
      return finalized.data
    }
    const form = new FormData()
    form.append('file', file)
    const uploaded = await uploadWithProgress(`${BASE}/remake/uploads`, form, authHeaders(), onProgress)
    let payload: { code: number; message?: string; detail?: string; data?: RemakeUpload } | null
    try {
      payload = JSON.parse(uploaded.text)
    } catch {
      payload = null
    }
    if (!payload || typeof payload.code !== 'number') {
      const message = uploaded.status === 413 ? tr('视频超过上传服务的大小限制') : tr('服务暂不可用，请稍后重试')
      throw new ApiRequestError(message, uploaded.status || 502, uploaded.status)
    }
    if (uploaded.status < 200 || uploaded.status >= 300 || payload.code !== 0) {
      if (payload.code === 401) {
        clearAuthToken()
        redirectToLogin()
      }
      throw new Error(payload.message || payload.detail || tr('视频上传失败'))
    }
    return payload.data as RemakeUpload
  },
  releaseRemakeUpload: (uploadToken: string) => request<SingleResponse<null>>(`/remake/uploads/${uploadToken}`, { method: 'DELETE' }),
  remakeHistoryProjects: (keyword = '', page = 1, pageSize = 20) => request<PaginationResponse<RemakeHistoryProject>>(`/remake/history/projects${qs({ keyword, page, page_size: pageSize })}`),
  remakeHistoryEpisodes: (novelId: number) => request<SingleResponse<RemakeHistoryEpisode[]>>(`/remake/history/projects/${novelId}/episodes`),
  createRemakeProject: (data: RemakeProjectCreate) => request<SingleResponse<RemakeProjectCreateResult>>('/remake/projects', { method: 'POST', body: JSON.stringify(data) }),
  remakeProjectProgress: (novelId: number) => request<SingleResponse<RemakeProgressSnapshot>>(`/remake/projects/${novelId}/progress`),
  streamRemakeProjectProgress: (novelId: number, onSnapshot: (snapshot: RemakeProgressSnapshot) => void, signal: AbortSignal) => streamRemakeProgress(novelId, onSnapshot, signal),
  retryRemakeSource: (novelId: number, sourceId: number, modelConfigId?: number) => request<SingleResponse<{ source_id: number; task_id: string; status: string | number }>>(`/remake/projects/${novelId}/sources/${sourceId}/retry`, {
    method: 'POST', body: modelConfigId === undefined ? undefined : JSON.stringify({ model_config_id: modelConfigId }),
  }),
  enums: () => request<SingleResponse<AllEnums>>('/config/enums/all'),
  visualStyles: () => request<SingleResponse<VisualStyleItem[]>>('/config/visual-styles'),
  createCustomVisualStyle: (data: CustomVisualStylePayload) => request<SingleResponse<VisualStyleItem>>('/config/visual-styles/custom', { method: 'POST', body: JSON.stringify(data) }),
  updateCustomVisualStyle: (styleId: number, data: CustomVisualStylePayload) => request<SingleResponse<VisualStyleItem>>(`/config/visual-styles/custom/${styleId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteCustomVisualStyle: (styleId: number) => request<SingleResponse<null>>(`/config/visual-styles/custom/${styleId}`, { method: 'DELETE' }),
  authStatus: () => request<SingleResponse<AuthStatus>>('/auth/status'),
  login: (username: string, password: string) => request<SingleResponse<import('./types').LoginResult>>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  register: (data: RegisterInput) => request<SingleResponse<import('./types').LoginResult>>('/auth/register', { method: 'POST', body: JSON.stringify(data) }),
  changePassword: (oldPassword: string, newPassword: string) => request<SingleResponse<null>>('/auth/change-password', { method: 'POST', body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }) }),
  resetTeamMemberPassword: (userId: number, data: { new_password: string }, teamId?: number) => request<SingleResponse<null>>(`/team/members/${userId}/reset-password${qs({ team_id: teamId })}`, { method: 'POST', body: JSON.stringify(data) }),
  createUser: (data: { username: string; password: string; nickname?: string }) => request<SingleResponse<UserItem>>('/users', { method: 'POST', body: JSON.stringify(data) }),
  qilingStart: (bind: boolean) => request<SingleResponse<import('./types').QilingAttempt>>(`/auth/qiling/${bind ? 'bind/' : ''}start`, { method: 'POST' }),
  qilingPoll: (bind: boolean, attempt: string, signal: AbortSignal) => request<SingleResponse<import('./types').QilingPoll>>(`/auth/qiling/${bind ? 'bind/' : ''}poll`, { method: 'POST', body: JSON.stringify({ attempt }), signal }),
  me: () => request<SingleResponse<AuthMe>>('/auth/me'),
  updateProfile: (nickname: string, bio?: string) => request<SingleResponse<AuthMe['user']>>('/auth/profile', {
    method: 'PATCH',
    body: JSON.stringify(bio === undefined ? { nickname } : { nickname, bio }),
  }),
  uploadAvatar: (file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<SingleResponse<AuthMe['user']>>('/auth/avatar', { method: 'POST', body })
  },
  logout: () => request<SingleResponse<null>>('/auth/logout', { method: 'POST' }),
  teamBalance: (teamId?: number) => request<SingleResponse<{ team_id: number; balance: string; last_transaction_id: number }>>(`/team/balance${qs({ team_id: teamId })}`),
  teamDeduct: (data: { team_id: number; amount: string; note: string; last_transaction_id: number }) => request<SingleResponse<{ team_id: number; balance: string; last_transaction_id: number }>>('/team/balance/deduct', { method: 'POST', body: JSON.stringify(data) }),
  archiveTeam: (teamId: number) => request<SingleResponse<null>>(`/team/teams/${teamId}`, { method: 'DELETE' }),
  teamTopUp: (data: { team_id: number; amount: number | string; note?: string; last_transaction_id?: number }) => request<SingleResponse<{ team_id: number; balance: number }>>('/team/balance/topup', { method: 'POST', body: JSON.stringify(data) }),
  createRechargeOrder: (data: { team_id: number; amount: number; payment_method?: 'wxpay' | 'alipay'; note?: string }) => request<SingleResponse<RechargeOrder>>('/team/balance/recharge', { method: 'POST', body: JSON.stringify(data) }),
  queryRechargeOrder: (outTradeNo: string) => request<SingleResponse<RechargeOrderDetail>>(`/team/balance/recharge/${encodeURIComponent(outTradeNo)}`),
  syncRechargeOrder: (outTradeNo: string) => request<SingleResponse<RechargeOrderDetail>>(`/team/balance/recharge/${encodeURIComponent(outTradeNo)}`),
  mockPayRechargeOrder: (outTradeNo: string) => request<SingleResponse<RechargeOrderDetail>>(`/team/balance/recharge/${encodeURIComponent(outTradeNo)}/mock-pay`, { method: 'POST' }),
  rechargeOrders: (params: { page?: number; page_size?: number; status?: string; search?: string; start_date?: string; end_date?: string; sort_by?: string; sort_order?: string } = {}) => request<PaginationResponse<RechargeOrderItem>>(`/team/orders${qs(params)}`),
  refundRechargeOrder: (outTradeNo: string, data?: { reason?: string }) => request<SingleResponse<RechargeOrderItem>>(`/team/orders/${encodeURIComponent(outTradeNo)}/refund`, { method: 'POST', body: JSON.stringify(data ?? {}) }),
  experienceShowcase: () => request<SingleResponse<import('./types').ShowcaseWork[]>>('/experience/showcase'),
  teamMembers: (page = 1, pageSize = 20, teamId?: number, filters?: { search?: string; role?: string; status?: number; start_date?: string; end_date?: string; sort_by?: string; sort_order?: string }) => request<PaginationResponse<MemberItem>>(`/team/members${qs({ page, page_size: pageSize, team_id: teamId, ...filters })}`),
  createTeamInvite: (role: TeamRole = 'creator', teamId?: number) => request<SingleResponse<InviteItem>>(`/team/invites${qs({ role, team_id: teamId })}`, { method: 'POST' }),
  teamInviteInfo: (token: string) => request<SingleResponse<InviteItem>>(`/team/invites/${token}`),
  joinTeamInvite: (token: string) => request<SingleResponse<InviteItem>>(`/team/invites/${token}/join`, { method: 'POST' }),
  updateTeamMember: (userId: number, data: { role?: TeamRole; status?: number }, teamId?: number) => request<SingleResponse<MemberItem>>(`/team/members/${userId}${qs({ team_id: teamId })}`, { method: 'PATCH', body: JSON.stringify(data) }),
  setTeamMemberLimit: (userId: number, costLimit: number | null, teamId?: number) => request<SingleResponse<MemberItem>>(`/team/members/${userId}/limit${qs({ team_id: teamId })}`, { method: 'PUT', body: JSON.stringify({ cost_limit: costLimit }) }),
  removeTeamMember: (userId: number, teamId?: number) => request<SingleResponse<null>>(`/team/members/${userId}${qs({ team_id: teamId })}`, { method: 'DELETE' }),
  teams: (page = 1, pageSize = 100, filters?: { search?: string; status?: number; start_date?: string; end_date?: string; sort_by?: string; sort_order?: string }) => request<PaginationResponse<TeamItem>>(`/team/teams${qs({ page, page_size: pageSize, ...filters })}`),
  createTeam: (data: { name: string; owner_user_id: number; member_limit?: number | null }) => request<SingleResponse<TeamItem>>('/team/teams', { method: 'POST', body: JSON.stringify(data) }),
  updateTeam: (id: number, data: { name?: string; status?: number; member_limit?: number | null; owner_user_id?: number }) => request<SingleResponse<TeamItem>>(`/team/teams/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  userStats: () => request<SingleResponse<UserStats>>('/users/stats'),
  users: (page = 1, pageSize = 100, search?: string, filters?: { status?: number; role?: string; start_date?: string; end_date?: string; sort_by?: string; sort_order?: string }) => request<PaginationResponse<UserItem>>(`/users${qs({ page, page_size: pageSize, search, ...filters })}`),
  updateUser: (id: number, data: { status?: number; nickname?: string }) => request<SingleResponse<UserItem>>(`/users/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteUser: (id: number, archiveTeams: number[] = []) => {
    const query = new URLSearchParams(archiveTeams.map(team => ['archive_team_id', String(team)]))
    return request<SingleResponse<null>>(`/users/${id}${query.size ? '?' + query : ''}`, { method: 'DELETE' })
  },
  novels: () => request<PaginationResponse<Novel>>('/novel?page=1&page_size=100'),
  novel: (id: number) => request<SingleResponse<Novel>>(`/novel/${id}`),
  novelMeta: (id: number) => request<SingleResponse<NovelMeta>>(`/novel/${id}/meta`),
  chaptersPage: (novelId: number, page = 1, pageSize = 30) => request<PaginationResponse<Chapter>>(`/chapter${qs({ novel_id: novelId, page, page_size: pageSize, sort: 'number' })}`),
  createNovel: (data: Partial<Novel> & { source_key?: string; source_filename?: string; source_kind?: 'novel' | 'screenplay' }) => request<SingleResponse<Novel>>('/novel', { method: 'POST', body: JSON.stringify(data) }),
  updateNovel: (id: number, data: Partial<Novel>) => request<SingleResponse<Novel>>(`/novel/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteNovel: (id: number) => request<SingleResponse<null>>(`/novel/${id}`, { method: 'DELETE' }),
  splitNovel: (id: number) => request<SingleResponse<Novel>>(`/novel/${id}/split`, { method: 'POST' }),
  generateNovelCover: (id: number, modelConfigId: number) => request<SingleResponse<AiTask>>(`/novel/${id}/cover${qs({ model_config_id: modelConfigId })}`, { method: 'POST' }),
  analyzeNovel: (id: number, coverModelConfigId?: number, assistantModelConfigId?: number, skillId?: number) => request<SingleResponse<AiTask>>(`/novel/${id}/analyze${qs({ cover_model_config_id: coverModelConfigId, assistant_model_config_id: assistantModelConfigId, skill_id: skillId })}`, { method: 'POST' }),
  novelAnalysis: (id: number) => request<SingleResponse<AiTask | null>>(`/novel/${id}/analysis`),
  chapters: (novelId: number) => requestAllPages<Chapter>(
    (page, pageSize) => `/chapter${qs({ novel_id: novelId, page, page_size: pageSize, sort: 'number' })}`,
  ),
  chapter: (id: number) => request<SingleResponse<Chapter>>(`/chapter/${id}`),
  generateScreenplay: (id: number, expectedScreenplay?: string, assistantModelConfigId?: number, skillId?: number) => request<SingleResponse<AiTask>>(`/chapter/${id}/screenplay`, {
    method: 'POST', body: JSON.stringify({ expected_screenplay: expectedScreenplay, assistant_model_config_id: assistantModelConfigId, skill_id: skillId }),
  }),
  createChapter: (data: Partial<Chapter>) => request<SingleResponse<Chapter>>('/chapter', { method: 'POST', body: JSON.stringify(data) }),
  updateChapter: (id: number, data: Partial<Chapter>) => request<SingleResponse<Chapter>>(`/chapter/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteChapter: (id: number) => request<SingleResponse<null>>(`/chapter/${id}`, { method: 'DELETE' }),
  extract: (chapterId: number, conversationId?: number, assistantModelConfigId?: number, skillId?: number) => request<SingleResponse<AiTask>>(`/chapter/extract/${chapterId}`, { method: 'POST', body: JSON.stringify({ conversation_id: conversationId, assistant_model_config_id: assistantModelConfigId, skill_id: skillId }) }),
  latestExtraction: (chapterId: number) => request<SingleResponse<AiTask | null>>(`/chapter/extract/${chapterId}/latest`),
  assets: (novelId: number, page = 1, pageSize = 100, chapterId?: number) => request<PaginationResponse<Asset>>(`/asset${qs({ novel_id: novelId, page, page_size: pageSize, chapter_id: chapterId })}`),
  referencePromptPreview: (data: Pick<Asset, 'asset_type' | 'canonical_name' | 'base_traits' | 'description' | 'metadata'> & { aspect_ratio?: string }) => request<SingleResponse<AssetReferencePromptPreview>>('/asset/reference-prompt/preview', { method: 'POST', body: JSON.stringify(data) }),
  projectAssetLibrary: (novelId: number, page = 1, search = '', pageSize = 24, assetType?: number, sourceChapters: number[] = []) => {
    const query = new URLSearchParams(qs({ novel_id: novelId, asset_type: assetType, page, page_size: pageSize, search, sort: 'canonical_name' }))
    for (const number of sourceChapters) query.append('source_chapter_number', String(number))
    return request<PaginationResponse<Asset>>(`/asset?${query}`)
  },
  publicAssetLibrary: (assetType: number, page = 1, search = '', pageSize = 24) => request<PaginationResponse<Asset>>(`/resource-library/catalog/project-assets${qs({ asset_type: assetType, page, page_size: pageSize, search })}`),
  asset: (id: number) => request<SingleResponse<Asset>>(`/asset/${id}`),
  deleteFailedAssetGeneration: (assetId: number, taskId: string) => request<SingleResponse<null>>(`/asset/${assetId}/generation-history/${taskId}`, { method: 'DELETE' }),
  assetGenerationHistory: (id: number, variantId?: number) => request<SingleResponse<AssetGenerationRecord[]>>(`/asset/${id}/generation-history${variantId !== undefined ? qs({ variant_id: variantId }) : ''}`),
  recordAssetImageEdit: (id: number, data: { image_url: string; source_image_url?: string; output_format?: string }) => request<SingleResponse<Asset>>(`/asset/${id}/generation-history/edit`, { method: 'POST', body: JSON.stringify(data) }),
  restoreAssetGeneration: (assetId: number, taskId: string) => request<SingleResponse<Asset>>(`/asset/${assetId}/generation-history/${taskId}/restore`, { method: 'POST' }),
  assetLibrary: (assetType: number, page = 1, pageSize = 24) => request<PaginationResponse<Asset>>(`/asset${qs({ asset_type: assetType, page, page_size: pageSize, sort: '-id' })}`),
  createAsset: (data: Partial<Asset> & { novel_id: number; chapter_id?: number; asset_type: number; canonical_name: string }, numberIfTaken = false) => request<SingleResponse<Asset>>(numberIfTaken ? '/asset?number_if_taken=true' : '/asset', { method: 'POST', body: JSON.stringify(data) }),
  updateAsset: (id: number, data: Partial<Asset>, expectedPrompt?: string | null) => request<SingleResponse<Asset>>(`/asset/${id}`, { method: 'PATCH', body: JSON.stringify({ ...data, expected_prompt: expectedPrompt }) }),
  archiveAsset: (id: number) => request<SingleResponse<null>>(`/asset/${id}/archive`, { method: 'POST' }),
  restoreAsset: (id: number) => request<SingleResponse<Asset>>(`/asset/${id}/restore`, { method: 'POST' }),
  deleteAsset: (id: number) => request<SingleResponse<null>>(`/asset/${id}`, { method: 'DELETE' }),
  assetDeletionImpact: (id: number, variantId?: number) => request<SingleResponse<{ chapter_number: number; sequence: number }[]>>(
    `/asset/${id}/deletion-impact${variantId === undefined ? '' : `?variant_id=${variantId}`}`,
  ),
  mergeAssets: (sourceAssetId: number, targetAssetId: number) => request<SingleResponse<AssetMergeResult>>('/asset/merge', { method: 'POST', body: JSON.stringify({ source_asset_id: sourceAssetId, target_asset_id: targetAssetId }) }),
  reuseAsset: (assetId: number, chapterId: number) => request<SingleResponse<Asset>>(`/asset/${assetId}/chapters/${chapterId}`, { method: 'POST' }),
  assetVariants: (assetId: number) => request<SingleResponse<AssetVariant[]>>(`/asset/${assetId}/variants`),
  createAssetVariant: (assetId: number, data: Partial<AssetVariant> & { name: string }) => request<SingleResponse<AssetVariant>>(`/asset/${assetId}/variants`, { method: 'POST', body: JSON.stringify(data) }),
  updateAssetVariant: (assetId: number, variantId: number, data: Partial<AssetVariant>, expectedPrompt?: string | null) => request<SingleResponse<AssetVariant>>(`/asset/${assetId}/variants/${variantId}`, { method: 'PATCH', body: JSON.stringify({ ...data, expected_prompt: expectedPrompt }) }),
  assignAssetVariantToChapter: (assetId: number, variantId: number, chapterNumber: number) => request<SingleResponse<AssetVariant[]>>(`/asset/${assetId}/variants/${variantId}/chapter`, { method: 'POST', body: JSON.stringify({ chapter_number: chapterNumber }) }),
  deleteAssetVariant: (assetId: number, variantId: number) => request<SingleResponse<null>>(`/asset/${assetId}/variants/${variantId}`, { method: 'DELETE' }),
  generateAsset: (id: number, variantId?: number, referenceImages: string[] = []) => request<SingleResponse<AiTask>>(`/asset/reference/${id}`, {
    method: 'POST',
    body: JSON.stringify({ variant_id: variantId, reference_images: referenceImages }),
  }),
  generateAssetBatch: (payload: { novel_id: number; asset_ids: number[]; variant_ids?: number[]; model_config_id: number; clarity: string; aspect_ratio: string; output_format: string; scene_reference_layout?: 'scene_four_view' | 'scene_single_view'; regenerate_existing?: boolean }) => request<SingleResponse<{ tasks: AiTask[]; skipped_asset_ids: number[]; skipped_variant_ids?: number[] }>>('/asset/reference-batch', { method: 'POST', body: JSON.stringify(payload) }),
  activeAssetGenerations: (novelId: number) => request<SingleResponse<AssetActiveGeneration[]>>(`/asset/active-generations${qs({ novel_id: novelId })}`),
  scenes: (chapterId: number, page = 1) => request<PaginationResponse<Scene>>(`/scene${qs({ chapter_id: chapterId, page, page_size: 100, sort: 'sequence' })}`),
  scene: (id: number) => request<SingleResponse<Scene>>(`/scene/${id}`),
  createScene: (data: Partial<Scene> & { chapter_id: number; sequence: number; prompt: string }) => request<SingleResponse<Scene>>('/scene/', { method: 'POST', body: JSON.stringify(data) }),
  insertSceneAfter: (sceneId: number) => request<SingleResponse<Scene>>(`/scene/${sceneId}/insert-after`, { method: 'POST' }),
  updateScene: (id: number, data: Partial<Scene>, expectedPrompt?: string | null) => request<SingleResponse<Scene>>(`/scene/${id}`, { method: 'PATCH', body: JSON.stringify({ ...data, expected_prompt: expectedPrompt }) }),
  changeSceneArchive: (chapterId: number, sceneIds: number[], action: 'archive' | 'restore') =>
    request<SingleResponse<Scene[]>>(`/scene/chapter/${chapterId}/archive-history`, {
      method: 'POST', body: JSON.stringify({ scene_ids: sceneIds, action }),
    }),
  deleteScene: (id: number) => request<SingleResponse<null>>(`/scene/${id}`, { method: 'DELETE' }),
  storyboardSheetHistory: (sceneId: number) => request<SingleResponse<SheetHistory>>(`/scene/${sceneId}/storyboard-sheet/history`),
  restoreStoryboardSheet: (sceneId: number, payload: {task_id: string; source: boolean; expected_revision: string}) => request<SingleResponse<Scene>>(`/scene/${sceneId}/storyboard-sheet/restore`, {method:'POST', body:JSON.stringify(payload)}),
  generateStoryboardSheet: async (sceneId: number, modelConfigId: number, restart = false) => {
    const url = `/scene/${sceneId}/storyboard-sheet${qs({ model_config_id: modelConfigId })}`
    if (restart) await resetGenerationRequest(url)
    return request<SingleResponse<AiTask>>(url, { method: 'POST' })
  },
  editStoryboardSheet: (sceneId: number, payload: { instruction: string; expected_revision: string; model_config_id?: number; extra_reference_urls?: string[] }) =>
    request<SingleResponse<AiTask>>(`/scene/${sceneId}/storyboard-sheet/edit`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  generateChapterSheets: (chapterId: number, modelConfigId: number) => request<SingleResponse<string[]>>(`/scene/chapter/${chapterId}/storyboard-sheets${qs({model_config_id: modelConfigId})}`, {method: 'POST'}),
  generateBlockingMap: async (sceneId: number, assistantModelConfigId?: number, restart = false) => {
    const url = `/scene/${sceneId}/blocking-map${qs({ assistant_model_config_id: assistantModelConfigId })}`
    if (restart) await resetGenerationRequest(url)
    return request<SingleResponse<AiTask>>(url, { method: 'POST' })
  },
  generateChapterBlockingMaps: async (chapterId: number, assistantModelConfigId?: number, restart = false) => {
    const url = `/scene/chapter/${chapterId}/blocking-maps${qs({ assistant_model_config_id: assistantModelConfigId })}`
    if (restart) await resetGenerationRequest(url)
    return request<SingleResponse<AiTask | null>>(url, { method: 'POST' })
  },
  generateScenes: (
    chapterId: number,
    replaceExisting = false,
    assistantModelConfigId?: number,
    sheetModelConfigId?: number,
    generateBlockingMaps = false,
    skillId?: number,
    extra?: { videoModelConfigId?: number; shotDurationMax?: number; autoOptimizeVideoPrompts?: boolean },
  ) => request<SingleResponse<AiTask>>('/scene/generate/', {
    method: 'POST',
    body: JSON.stringify({
      chapter_id: chapterId,
      skill_id: skillId,
      generate_blocking_maps: generateBlockingMaps,
      sheet_model_config_id: sheetModelConfigId,
      assistant_model_config_id: assistantModelConfigId,
      ...(extra?.videoModelConfigId ? { video_model_config_id: extra.videoModelConfigId } : {}),
      ...(extra?.shotDurationMax ? { shot_duration_max: extra.shotDurationMax } : {}),
      ...(typeof extra?.autoOptimizeVideoPrompts === 'boolean' ? { auto_optimize_video_prompts: extra.autoOptimizeVideoPrompts } : {}),
      ...(replaceExisting ? { replace_existing: true } : {}),
    }),
  }),
  storyboardStrategies: () => request<SingleResponse<StoryboardStrategy[]>>('/scene/strategies'),
  videos: (sceneId?: number) => request<PaginationResponse<Video>>(`/video${qs({ page: 1, page_size: 100, sort: '-id', scene_id: sceneId })}`),
  videoGenerationHistory: (sceneId: number) => request<SingleResponse<Video[]>>(`/video/scene/${sceneId}/generation-history`),
  selectCurrentVideo: (videoId: number) => request<SingleResponse<Video>>(`/video/${videoId}/select-current`, { method: 'POST' }),
  extractVideoLastFrame: (videoId: number) => request<SingleResponse<Video>>(`/video/${videoId}/last-frame`, { method: 'POST' }),
  audioEnhancementModels: () => request<SingleResponse<import('./types').SeedAudioModelOption[]>>('/video/audio-enhancement/models'),
  videoAudioEnhancementDraft: (videoId: number) => request<SingleResponse<import('./types').AudioEnhancementDraft>>(`/video/${videoId}/audio-enhancement/draft`),
  submitVideoAudioEnhancement: (videoId: number, data: import('./types').VideoAudioEnhancePayload) => request<SingleResponse<Video>>(`/video/${videoId}/audio-enhancement`, { method: 'POST', body: JSON.stringify(data) }),
  optimizeChapterPrompts: (chapterId: number, shots: Array<{
    scene_id: number; expected_prompt: string | null; cached_prompt?: string; model_config_id: number
    generic_prompt: string; generation_mode: 'reference' | 'keyframes'; duration: number; aspect_ratio: string
    submitted_media: { type: 'image' | 'video' | 'audio'; label: string }[]
  }>) => request<SingleResponse<AiTask>>(`/scene/chapter/${chapterId}/optimize-prompts`, {method: 'POST', body: JSON.stringify({shots})}),
  latestPromptBatch: (chapterId: number) => request<SingleResponse<AiTask | null>>(`/scene/chapter/${chapterId}/optimize-prompts/latest`),
  optimizeScenePrompt: (sceneId: number, input: {
    model_config_id: number; generic_prompt: string; generation_mode: 'reference' | 'keyframes'
    duration: number; aspect_ratio: string; submitted_media: { type: 'image' | 'video' | 'audio'; label: string }[]
  }) => request<SingleResponse<AiTask>>(`/scene/${sceneId}/optimize-prompt`, { method: 'POST', body: JSON.stringify(input) }),
  generateVideo: (sceneId: number, modelConfigId: number, options: VideoGenerationOptions = {}) => request<SingleResponse<Video>>('/video/generate/', { method: 'POST', body: JSON.stringify({ scene_id: sceneId, model_config_id: modelConfigId, ...options }) }),
  generateVideoBatch: (requests: Array<VideoGenerationOptions & { scene_id: number; model_config_id: number }>) => request<SingleResponse<AiTask>>('/video/batch', { method: 'POST', body: JSON.stringify({ requests }) }),
  latestVideoBatch: (chapterId: number) => request<SingleResponse<AiTask | null>>(`/video/batch/latest/${chapterId}`),
  async uploadVideoReference(file: File, modelConfigId: number) {
    const policyResponse = await request<SingleResponse<UploadPolicy>>(`/file/upload-policy${qs({ filename: file.name, content_type: file.type || 'application/octet-stream', size_bytes: file.size, model_config_id: modelConfigId })}`)
    if (policyResponse.data.direct) {
      const policy = policyResponse.data
      const isVideoFile = file.type.startsWith('video/') || /\.(mp4|mov)$/i.test(file.name)
      const isAudioFile = !isVideoFile && (file.type.startsWith('audio/') || /\.(mp3|wav)$/i.test(file.name))
      let probedMeta: { duration?: number; width?: number; height?: number } = {}
      if (isVideoFile) {
        const { probeLocalVideoFile } = await import('@/shared/localVideoProbe')
        const probed = await probeLocalVideoFile(file)
        URL.revokeObjectURL(probed.objectUrl)
        probedMeta = {
          duration: Number(probed.durationSeconds.toFixed(3)),
          width: probed.width,
          height: probed.height,
        }
      } else if (isAudioFile) {
        const { probeLocalAudioFile } = await import('@/shared/localVideoProbe')
        const probed = await probeLocalAudioFile(file)
        URL.revokeObjectURL(probed.objectUrl)
        probedMeta = {
          duration: Number(probed.durationSeconds.toFixed(3)),
        }
      }
      const uploadResponse = await directFetchUpload(policy, file)
      if (!uploadResponse.ok) throw new Error(tr('直传对象存储失败，请稍后重试'))
      const finalized = await request<SingleResponse<VideoReferenceMedia>>('/video/reference/oss-finalize', {
        method: 'POST',
        body: JSON.stringify({
          model_config_id: modelConfigId,
          key: policy.key,
          filename: file.name,
          size_bytes: file.size,
          ...probedMeta,
        }),
      })
      return finalized.data
    }
    const data = new FormData()
    data.append('model_config_id', String(modelConfigId))
    data.append('file', file)
    const response = await fetch(`${BASE}/video/reference/upload`, { method: 'POST', body: data, headers: authHeaders() })
    const payload = await response.json()
    if (!response.ok || payload.code !== 0) {
      if (payload.code === 401) {
        clearAuthToken()
        redirectToLogin()
      }
      throw new Error(payload.message || payload.detail || tr('参考素材上传失败'))
    }
    return payload.data as VideoReferenceMedia
  },
  queryVideo: (id: number, signal?: AbortSignal) => request<SingleResponse<Video>>(`/video/query/${id}`, signal ? { signal } : undefined),
  deleteVideo: (id: number) => request<SingleResponse<null>>(`/video/${id}`, { method: 'DELETE' }),
  deleteComposedVideo: (chapterId: number) => request<SingleResponse<null>>(`/video/merge/${chapterId}`, { method: 'DELETE' }),
  mergeChapterVideos: (chapterId: number, strict = false) => request<SingleResponse<VideoMergeResult>>('/video/merge', { method: 'POST', body: JSON.stringify({ chapter_id: chapterId, ...(strict ? { strict: true } : {}) }) }),
  audioReferences: (page = 1, search = '', filters: Record<string, string | number | undefined> = {}, novelId?: number) => request<PaginationResponse<AudioReference>>(`/media-library/audio-references${qs({ page, page_size: 24, search, sort: '-id', novel_id: novelId, ...filters })}`),
  trimAudioReference: (id: number, start: number, end: number, novelId?: number) => request<SingleResponse<AudioReference>>(`/media-library/audio-references/${id}/trim`, {
    method: 'POST',
    body: JSON.stringify({ start, end, novel_id: novelId }),
  }),
  projectVoiceVideos: (novelId: number) => request<SingleResponse<import('./types').ProjectVoiceVideoSource[]>>(`/media-library/audio-references/project-videos${qs({ novel_id: novelId })}`),
  extractAudioReferenceFromVideo: (payload: {
    novel_id: number
    video_id: number
    start: number
    end: number
    nickname: string
    gender: string
  }) => request<SingleResponse<AudioReference>>('/media-library/audio-references/extract-from-video', {
    method: 'POST',
    body: JSON.stringify(payload),
  }),
  autoDesignVoice: (payload: {
    asset_id: number
    variant_id: number | null
    expected_voice_reference_id: number | null
    expected_voice: string
  }) => request<SingleResponse<{ reference: AudioReference; metadata: Record<string, unknown> }>>('/media-library/audio-references/auto-design', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  async uploadAudioReference(file: File, nickname: string, gender: string, novelId?: number) {
    if (!['audio/mpeg', 'audio/mp3', 'audio/wav', 'audio/x-wav'].includes(file.type) && !/\.(mp3|wav)$/i.test(file.name)) {
      throw new Error(tr('参考音频仅支持 MP3 或 WAV'))
    }
    if (file.size > 15 * 1024 * 1024) throw new Error(tr('参考音频不能超过 15MB'))
    const policyResponse = await request<SingleResponse<UploadPolicy>>(`/file/upload-policy${qs({ filename: file.name, content_type: file.type || 'application/octet-stream', novel_id: novelId })}`)
    if (policyResponse.data.direct) {
      const policy = policyResponse.data
      const uploadResponse = await directFetchUpload(policy, file)
      if (!uploadResponse.ok) throw new Error(tr('直传对象存储失败，请稍后重试'))
      return request<SingleResponse<AudioReference>>('/media-library/audio-references/oss-finalize', {
        method: 'POST',
        body: JSON.stringify({ key: policy.key, filename: file.name, nickname, gender, novel_id: novelId }),
      })
    }
    const form = new FormData()
    form.append('file', file)
    form.append('nickname', nickname)
    form.append('gender', gender)
    if (novelId) form.append('novel_id', String(novelId))
    const response = await fetch(`${BASE}/media-library/audio-references/upload`, { method: 'POST', body: form, headers: authHeaders() })
    const payload = await response.json()
    if (!response.ok || payload.code !== 0) throw new Error(payload.message || payload.detail || tr('参考音频上传失败'))
    return payload as SingleResponse<AudioReference>
  },
  digitalHumans: (page = 1, search = '', filters: Record<string, string | number | undefined> = {}) => request<PaginationResponse<DigitalHuman>>(`/media-library/digital-humans${qs({ page, page_size: 24, search, sort: 'id', ...filters })}`),
  workbenchCapabilities: () => request<SingleResponse<WorkbenchCapabilities>>('/workbench/capabilities'),
  workbenchBootstrap: (novelId: number, chapterId: number, signal?: AbortSignal) => request<SingleResponse<WorkbenchBootstrap>>(`/workbench/bootstrap${qs({ novel_id: novelId, chapter_id: chapterId })}`, signal ? { signal } : undefined),
  configs: () => request<PaginationResponse<AiModelConfig>>('/config?page=1&page_size=1000'),
  platformModelSummary: () => request<SingleResponse<import('./types').PlatformModelSummary>>('/config/platform-summary'),
  studioPlatform: () => request<SingleResponse<{ connected: boolean; key_management_url?: string }>>('/config/studio-platform'),
  studioPlatformAccount: () => request<SingleResponse<{ balance: string; currency: string; recharge_url: string }>>('/config/studio-platform/account'),
  connectStudioPlatform: (key: string) => request<SingleResponse<{ synced: number; groups?: number; unsupported?: Record<string, string> }>>('/config/studio-platform', { method: 'PUT', body: JSON.stringify({ api_key: key }) }),
  startStudioPlatformAuth: (returnTo?: string, deviceLabel?: string) => {
    const payload: Record<string, string> = {}
    if (returnTo) payload.return_to = returnTo
    if (deviceLabel) payload.device_label = deviceLabel
    return request<SingleResponse<{ session_id: string; authorize_url: string; expires_in: number }>>('/config/studio-platform/authorize/start', {
      method: 'POST',
      ...(Object.keys(payload).length ? { body: JSON.stringify(payload) } : {}),
    })
  },
  pollStudioPlatformAuth: (sessionId: string) => request<SingleResponse<{ status: 'pending' | 'cancelled' | 'expired' | 'connected'; synced?: number; groups?: number; key_name?: string; unsupported?: Record<string, string> }>>('/config/studio-platform/authorize/poll', { method: 'POST', body: JSON.stringify({ session_id: sessionId }) }),
  platformImageTariff: (id: number) => request<SingleResponse<ModelPricing>>(`/config/studio-platform/image-tariff/${id}`),
  syncStudioPlatform: () => request<SingleResponse<{ synced: number; groups?: number; unsupported?: Record<string, string> }>>('/config/studio-platform/sync', { method: 'POST' }),
  imageGenerationModels: () => request<SingleResponse<ImageGenerationModel[]>>('/config/image-generation/models'),
  videoGenerationModels: () => request<SingleResponse<VideoGenerationModel[]>>('/config/video-generation/models'),
  generationCapabilities: () => request<SingleResponse<GenerationCapabilities>>('/config/generation/capabilities'),
  generalConfig: () => request<SingleResponse<GeneralConfig>>('/config/general'),
  updateGeneralConfig: (data: Pick<GeneralConfig, 'prompt_language'>) => request<SingleResponse<GeneralConfig>>('/config/general', { method: 'PUT', body: JSON.stringify(data) }),
  publicSystemSettings: () => request<SingleResponse<PublicSystemSettings>>('/system-settings/public'),
  publicLegalDocuments: () => request<SingleResponse<PublicLegalDocumentsPayload>>('/system-settings/legal-documents'),
  defaultLoginAgreements: () => request<SingleResponse<{ items: Array<{ id: string; title: string; content_md?: string }> }>>('/system-settings/default-agreements'),
  adminSystemSettings: () => request<SingleResponse<Record<string, unknown>>>('/system-settings'),
  updateAdminSystemSettings: (settings: Record<string, unknown>, clearSecrets: string[] = []) => request<SingleResponse<Record<string, unknown>>>('/system-settings', {
    method: 'PUT',
    body: JSON.stringify({ settings, clear_secrets: clearSecrets }),
  }),
  revealAdminSystemSecret: (field: string) => request<SingleResponse<{ field: string; value: string }>>('/system-settings/reveal-secret', {
    method: 'POST',
    body: JSON.stringify({ field }),
  }),
  emailTemplates: () => request<SingleResponse<{ items: EmailTemplateItem[] }>>('/system-settings/email-templates'),
  saveEmailTemplate: (event: string, data: { subject: string; html: string }) => request<SingleResponse<{ items: EmailTemplateItem[] }>>(`/system-settings/email-templates/${encodeURIComponent(event)}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  }),
  restoreEmailTemplate: (event: string) => request<SingleResponse<{ items: EmailTemplateItem[] }>>(`/system-settings/email-templates/${encodeURIComponent(event)}/restore`, {
    method: 'POST',
  }),
  previewEmailTemplate: (data: { event: string; subject: string; html: string }) => request<SingleResponse<{ subject: string; html: string }>>('/system-settings/email-templates/preview', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  testSmtpConnection: (smtp: Record<string, unknown>) => request<SingleResponse<{ ok: boolean; message: string }>>('/system-settings/email/test-connection', {
    method: 'POST',
    body: JSON.stringify({ smtp }),
  }),
  sendTestEmail: (smtp: Record<string, unknown>, recipient: string, event = 'verify_code') => request<SingleResponse<{ ok: boolean; subject: string }>>('/system-settings/email/send-test', {
    method: 'POST',
    body: JSON.stringify({ smtp, recipient, event }),
  }),
  testStorageConnection: (target: 'local' | 'aliyun_oss' | 's3', config: Record<string, unknown>) => request<SingleResponse<{ ok: boolean; message: string }>>('/system-settings/storage/test', {
    method: 'POST',
    body: JSON.stringify({ target, config }),
  }),
  releaseStatus: (force = false) => request<SingleResponse<StudioReleaseStatus>>(force ? '/release?force=true' : '/release'),
  triggerReleaseUpgrade: (version: string) => request<SingleResponse<{ phase: string; version?: string }>>('/release', {
    method: 'POST',
    body: JSON.stringify({ version }),
  }),
  sendRegistrationEmailCode: (email: string) => request<SingleResponse<{ sent: boolean; expires_in: number }>>('/auth/send-email-code', {
    method: 'POST',
    body: JSON.stringify({ email }),
  }),
  sendPasswordResetEmailCode: (email: string) => request<SingleResponse<{ sent: boolean; expires_in: number }>>('/auth/password-reset/send-code', {
    method: 'POST',
    body: JSON.stringify({ email }),
  }),
  confirmPasswordReset: (data: { email: string; email_code: string; new_password: string }) => request<SingleResponse<import('./types').LoginResult>>('/auth/password-reset/confirm', {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  resetPlatformModelPricing: (id: number) => request<SingleResponse<AiModelConfig>>(`/config/${id}/reset-platform-pricing`, { method: 'POST' }),
  createConfig: (data: Partial<AiModelConfig>) => request<SingleResponse<AiModelConfig>>('/config', { method: 'POST', body: JSON.stringify(data) }),
  updateConfig: (id: number, data: Partial<AiModelConfig>) => request<SingleResponse<AiModelConfig>>(`/config/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  activateConfig: (id: number) => request<SingleResponse<AiModelConfig>>(`/config/${id}/activate`, { method: 'POST' }),
  deactivateConfig: (id: number) => request<SingleResponse<AiModelConfig>>(`/config/${id}/deactivate`, { method: 'POST' }),
  setDefaultConfig: (id: number) => request<SingleResponse<AiModelConfig>>(`/config/${id}/set-default`, { method: 'POST' }),
  toggleConfigGroup: (groupKey: string, isActive: boolean) => request<SingleResponse<{ group_key: string; is_active: boolean; updated: number }>>(`/config/groups/${encodeURIComponent(groupKey)}/toggle`, { method: 'POST', body: JSON.stringify({ is_active: isActive }) }),
  batchToggleConfigs: (configIds: number[], isActive: boolean) => request<SingleResponse<{ is_active: boolean; updated: number; updated_ids: number[] }>>('/config/batch-toggle', { method: 'POST', body: JSON.stringify({ config_ids: configIds, is_active: isActive }) }),
  batchSetConfigDiscount: (configIds: number[], discount: number) => request<SingleResponse<{ discount: number; updated: number; updated_ids: number[] }>>('/config/batch-discount', { method: 'POST', body: JSON.stringify({ config_ids: configIds, discount }) }),
  deleteConfig: (id: number) => request<SingleResponse<null>>(`/config/${id}`, { method: 'DELETE' }),
  retryTask: (id: string) => request<SingleResponse<AiTask>>(`/task/${id}/retry`, { method: 'POST' }),
  task: (id: string, signal?: AbortSignal) => coalescedFetchTask(id, signal),
  tasksBatch: (ids: string[], signal?: AbortSignal) => fetchTasksBatchDirect(ids, signal),
  billingStatementParties: () => request<SingleResponse<BillingStatementParties>>('/billing/statements/parties'),
  billingStatements: (params: BillingStatementFilters & { page?: number; page_size?: number } = {}) => request<SingleResponse<BillingStatement>>(`/billing/statements${qs({ ...params })}`),
  exportBillingStatement: (params: BillingStatementFilters) => downloadFile(`${BASE}/billing/statements/export${qs({ ...params })}`, 'billing-statement.csv', authHeaders()),
  billingSummary: (novelIdOrParams?: number | BillingQueryFilters) => {
    const query = typeof novelIdOrParams === 'number'
      ? { novel_id: novelIdOrParams }
      : (novelIdOrParams ?? {})
    return request<SingleResponse<BillingSummary>>(`/billing/summary${qs(query)}`)
  },
  billingProjects: (page = 1, pageSize = 20) => request<PaginationResponse<BillingProject>>(`/billing/projects${qs({ page, page_size: pageSize })}`),
  billingProject: (id: number) => request<SingleResponse<BillingProjectDetail>>(`/billing/projects/${id}`),
  billingRecords: (params: BillingQueryFilters & { task_type?: number; billing_type?: string; status?: number; page?: number; page_size?: number } = {}) => request<PaginationResponse<BillingRecord>>(`/billing/records${qs(params)}`),
  exportBillingRecords: (params: BillingQueryFilters = {}) => downloadFile(`${BASE}/billing/records/export${qs({ ...params })}`, 'cost-records.csv', authHeaders()),
  billingRecordDetails: (recordId: number, params: { novel_id?: number; page?: number; page_size?: number } = {}) => request<PaginationResponse<BillingRecord>>(`/billing/records/${recordId}/details${qs(params)}`),
  erasureCapabilities: (kind: ErasureKind) => request<SingleResponse<ErasureCapabilities>>(`/video-erasure/capabilities${qs({ kind })}`),
  uploadErasureVideo: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<SingleResponse<ErasureUploadResult>>('/video-erasure/upload', { method: 'POST', body: form })
  },
  erasureTasks: (kind?: ErasureKind | 'all', page = 1, pageSize = 20) => request<PaginationResponse<ErasureTaskItem>>(`/video-erasure/tasks${qs({ kind: kind && kind !== 'all' ? kind : undefined, page, page_size: pageSize })}`),
  createErasureTask: (data: ErasureTaskCreatePayload) => request<SingleResponse<ErasureTaskItem>>('/video-erasure/tasks', { method: 'POST', body: JSON.stringify(data) }),
  erasureTask: (id: string) => request<SingleResponse<ErasureTaskItem>>(`/video-erasure/tasks/${id}`),
  erasureTaskVersions: (id: string) => request<SingleResponse<ErasureTaskItem[]>>(`/video-erasure/tasks/${id}/versions`),
  patchErasureAudioDraft: (id: string, data: AudioDraftPatchPayload) => request<SingleResponse<ErasureTaskItem>>(`/video-erasure/tasks/${id}/draft`, { method: 'PATCH', body: JSON.stringify(data) }),
  startErasureAudioTask: (id: string, data: AudioTaskStartPayload) => request<SingleResponse<ErasureTaskItem>>(`/video-erasure/tasks/${id}/start`, { method: 'POST', body: JSON.stringify(data) }),
  erasureAudioAgentCapabilities: () => request<SingleResponse<AudioAgentCapabilities>>('/video-erasure/audio-agent/capabilities'),
  erasureAudioAgentMessages: (id: string) => request<SingleResponse<AudioAgentMessage[]>>(`/video-erasure/tasks/${id}/agent/messages`),
  undoErasureAudioAgentChange: (id: string, changeId: string) => request<SingleResponse<{ prompt: string; messages: AudioAgentMessage[] }>>(`/video-erasure/tasks/${id}/agent/changes/${encodeURIComponent(changeId)}/undo`, { method: 'POST' }),
  runErasureAudioAgentTurn: async (
    id: string,
    payload: AudioAgentTurnPayload,
    onEvent: (event: AudioAgentStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> => {
    const response = await fetch(`${BASE}/video-erasure/tasks/${id}/agent/runs`, {
      method: 'POST',
      headers: {
        ...authHeaders(),
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(payload),
      cache: 'no-store',
      signal,
    })
    if (!response.ok) {
      if (response.status === 401) {
        clearAuthToken()
        redirectToLogin()
      }
      let message = tr('创作助手请求失败（{p0}）', { p0: response.status })
      try {
        const errBody = await response.json() as { message?: string; detail?: string }
        if (errBody?.message) message = errBody.message
        else if (typeof errBody?.detail === 'string') message = errBody.detail
      } catch {
        // Ignore non-JSON error body
      }
      throw new Error(message)
    }
    if (!response.body) throw new Error(tr('浏览器无法读取创作助手流式响应'))
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    const consume = (final = false) => {
      buffer += final ? decoder.decode() : ''
      const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        const data = block
          .split('\n')
          .filter(line => line.startsWith('data:'))
          .map(line => line.slice(5).trimStart())
          .join('\n')
        if (data) onEvent(JSON.parse(data) as AudioAgentStreamEvent)
      }
    }
    while (!signal?.aborted) {
      const { done, value } = await reader.read()
      if (done) {
        consume(true)
        break
      }
      buffer += decoder.decode(value, { stream: true })
      consume()
    }
  },
  deleteErasureTask: (id: string) => request<SingleResponse<null>>(`/video-erasure/tasks/${id}`, { method: 'DELETE' }),
  downloadErasureVideo: (id: string, filename: string) => downloadFile(`${BASE}/video-erasure/tasks/${id}/download`, filename, authHeaders()),
  erasureHistoryProjects: (keyword = '', page = 1, pageSize = 20) => request<PaginationResponse<ErasureHistoryProject>>(`/video-erasure/history/projects${qs({ keyword, page, page_size: pageSize })}`),
  erasureHistoryEpisodes: (novelId: number) => request<SingleResponse<ErasureHistoryEpisode[]>>(`/video-erasure/history/projects/${novelId}/episodes`),
  stageErasureHistoryEpisode: (chapterId: number) => request<SingleResponse<ErasureUploadResult>>('/video-erasure/history/stage', { method: 'POST', body: JSON.stringify({ chapter_id: chapterId }) }),
  optimizeErasureAudioPrompt: async (
    payload: AudioPromptOptimizePayload,
    onEvent: (event: AudioPromptOptimizeEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> => {
    const response = await fetch(`${BASE}/video-erasure/audio-prompt/optimize`, {
      method: 'POST',
      headers: {
        ...authHeaders(),
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(payload),
      cache: 'no-store',
      signal,
    })
    if (!response.ok) {
      if (response.status === 401) {
        clearAuthToken()
        redirectToLogin()
      }
      let message = tr('AI 提示词生成失败（{p0}）', { p0: response.status })
      try {
        const errBody = await response.json() as { message?: string; detail?: string }
        if (errBody?.message) message = errBody.message
        else if (typeof errBody?.detail === 'string') message = errBody.detail
      } catch {
        // Ignore non-JSON error body
      }
      throw new Error(message)
    }
    if (!response.body) throw new Error(tr('浏览器无法读取提示词流式响应'))
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    const consume = (final = false) => {
      buffer += final ? decoder.decode() : ''
      const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        const data = block
          .split('\n')
          .filter(line => line.startsWith('data:'))
          .map(line => line.slice(5).trimStart())
          .join('\n')
        if (data) onEvent(JSON.parse(data) as AudioPromptOptimizeEvent)
      }
    }
    while (!signal?.aborted) {
      const { done, value } = await reader.read()
      if (done) {
        consume(true)
        break
      }
      buffer += decoder.decode(value, { stream: true })
      consume()
    }
  },
  dubbingCapabilities: () => request<SingleResponse<import('./types').DubbingCapabilities>>('/drama-dubbing/capabilities'),
  uploadDubbingVideo: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<SingleResponse<ErasureUploadResult>>('/drama-dubbing/upload', { method: 'POST', body: form })
  },
  uploadDubbingSubtitle: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<SingleResponse<import('./types').SubtitleUploadResult>>('/drama-dubbing/upload-subtitle', { method: 'POST', body: form })
  },
  dubbingHistoryProjects: (keyword = '', page = 1, pageSize = 20) => request<PaginationResponse<ErasureHistoryProject>>(`/drama-dubbing/history/projects${qs({ keyword, page, page_size: pageSize })}`),
  dubbingHistoryEpisodes: (novelId: number) => request<SingleResponse<ErasureHistoryEpisode[]>>(`/drama-dubbing/history/projects/${novelId}/episodes`),
  stageDubbingHistoryEpisode: (chapterId: number) => request<SingleResponse<ErasureUploadResult>>('/drama-dubbing/history/stage', { method: 'POST', body: JSON.stringify({ chapter_id: chapterId }) }),
  dubbingTasks: (params: { target_language?: string; novel_id?: number; page?: number; page_size?: number } = {}) => request<PaginationResponse<import('./types').DubbingTaskItem>>(`/drama-dubbing/tasks${qs(params)}`),
  createDubbingBatch: (data: import('./types').DubbingBatchCreatePayload) => request<SingleResponse<import('./types').DubbingTaskItem[]>>('/drama-dubbing/tasks/batch', { method: 'POST', body: JSON.stringify(data) }),
  dubbingTask: (id: string) => request<SingleResponse<import('./types').DubbingTaskItem>>(`/drama-dubbing/tasks/${id}`),
  deleteDubbingTask: (id: string) => request<SingleResponse<null>>(`/drama-dubbing/tasks/${id}`, { method: 'DELETE' }),
  downloadDubbingArtifact: (id: string, artifact: 'video' | 'audio' | 'subtitle' | 'source_subtitle', filename: string) =>
    downloadFile(`${BASE}/drama-dubbing/tasks/${id}/download${qs({ artifact })}`, filename, authHeaders()),
  async upload(file: File, modelConfigId?: number): Promise<UploadResult> {
    const policyResponse = await request<SingleResponse<UploadPolicy>>(`/file/upload-policy${qs({ filename: file.name, content_type: file.type || 'application/octet-stream', size_bytes: file.size, model_config_id: modelConfigId })}`)
    if (policyResponse.data.direct) {
      const policy = policyResponse.data
      const uploadResponse = await directFetchUpload(policy, file)
      if (!uploadResponse.ok) throw new Error(tr('直传对象存储失败，请稍后重试'))
      // 直传成功后不再把书稿正文经浏览器中转：只回传 key，由服务端经内网读取解析。
      return {
        filename: file.name,
        original_filename: file.name,
        content_type: file.type,
        file_path: policy.public_url || '',
        url: policy.public_url || '',
        key: policy.key,
        get message() { return tr('文件上传成功') },
      }
    }
    const data = new FormData(); data.append('files', file)
    const payload = await request<SingleResponse<{files: UploadResult[]}>>('/file/upload', { method: 'POST', body: data })
    return payload.data.files[0]!
  },
}

export { waitForTaskPollSlot }
export const sleep = (ms: number, signal?: AbortSignal) => waitForTaskPollSlot(ms, signal)
export const statusLabel = (status?: number) => ({ get 1() { return tr('等待中') }, get 2() { return tr('处理中') }, get 3() { return tr('已完成') }, get 4() { return tr('失败') }, get 5() { return tr('已取消') }, get 6() { return tr('排队中') } }[status || 0] || tr('未知'))
