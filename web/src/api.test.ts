import { afterEach, expect, it, vi } from 'vitest'
import { api, persistedMediaRef } from './api'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('saves a model reference locally when the upload policy disables direct storage', async () => {
  const reference = { filename: 'reference.png', type: 'image', url: '/media/video-references/reference.png' }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({ code: 0, data: { direct: false } }))
    .mockResolvedValueOnce(Response.json({ code: 0, data: reference }))
  vi.stubGlobal('fetch', fetchMock)
  const file = new File(['reference'], reference.filename, { type: 'image/png' })

  expect(await api.uploadVideoReference(file, 12)).toEqual(reference)
  const policy = new URL(fetchMock.mock.calls[0]![0], 'http://localhost')
  expect(policy.pathname).toBe('/api/file/upload-policy')
  expect(policy.searchParams.get('model_config_id')).toBe('12')
  const [path, options] = fetchMock.mock.calls[1]!
  expect(path).toBe('/api/video/reference/upload')
  expect(options.body.get('file')).toBe(file)
  expect(options.body.get('model_config_id')).toBe('12')
  expect(persistedMediaRef({ filename: reference.filename })).toBe('/media/reference.png')
})

it('uploads the avatar as multipart file data while preserving authentication headers', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ code: 0, message: 'ok', data: { id: 1, avatar_url: '/media/avatar.png' } }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  localStorage.setItem('novelvids_token', 'avatar-test-token')
  localStorage.setItem('novelvids_active_team', '7')
  try {
    const file = new File(['avatar-image'], 'avatar.png', { type: 'image/png' })
    await api.uploadAvatar(file)
    const [url, options] = fetchMock.mock.calls[0]!
    expect(url).toBe('/api/auth/avatar')
    expect(options.method).toBe('POST')
    expect(options.headers).toEqual({ Authorization: 'Bearer avatar-test-token', 'X-Team-Id': '7' })
    expect(options.body).toBeInstanceOf(FormData)
    expect((options.body.get('file') as File).name).toBe('avatar.png')
    expect(options.body.get('file').size).toBe(file.size)
  } finally {
    localStorage.removeItem('novelvids_token')
    localStorage.removeItem('novelvids_active_team')
  }
})

it('loads the workbench capability contract from its dedicated endpoint', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: {
      upload_media: true,
      generate_asset: true,
      generate_video: true,
      apply_watermark: false,
      compose_video: false,
    },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  const method = (api as unknown as {
    workbenchCapabilities?: () => Promise<unknown>
  }).workbenchCapabilities

  expect(method).toBeTypeOf('function')
  if (!method) return
  await method()

  expect(fetchMock).toHaveBeenCalledWith('/api/workbench/capabilities', {
    headers: { 'Content-Type': 'application/json' },
  })
})

it('patches a chapter name without replacing the chapter', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: {
      id: 2162,
      novel_id: 9,
      number: 2,
      name: '新画布名',
      created_at: '2026-07-25T00:00:00.000Z',
      updated_at: '2026-07-25T00:00:00.000Z',
    },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  const method = (api as unknown as {
    updateChapter?: (id: number, patch: { name: string }) => Promise<unknown>
  }).updateChapter

  expect(method).toBeTypeOf('function')
  if (!method) return
  await method(2162, { name: '新画布名' })

  expect(fetchMock).toHaveBeenCalledWith('/api/chapter/2162', {
    headers: { 'Content-Type': 'application/json' },
    method: 'PATCH',
    body: JSON.stringify({ name: '新画布名' }),
  })
})

it('loads every chapter page instead of truncating projects at 100 chapters', async () => {
  const chapter = (id: number) => ({
    id,
    novel_id: 9,
    number: id,
    name: `第 ${id} 章`,
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  })
  const fetchMock = vi.fn(async (url: string) => {
    const page = Number(new URL(url, 'http://test').searchParams.get('page'))
    const items = page === 1
      ? Array.from({ length: 100 }, (_, index) => chapter(index + 1))
      : page === 2
        ? Array.from({ length: 100 }, (_, index) => chapter(index + 101))
        : Array.from({ length: 5 }, (_, index) => chapter(index + 201))
    return new Response(JSON.stringify({
      code: 0,
      message: 'ok',
      data: { items, pagination: { total: 205, page, page_size: 100, pages: 3 } },
    }), { status: 200 })
  })
  vi.stubGlobal('fetch', fetchMock)

  const response = await api.chapters(9)

  expect(response.data.items).toHaveLength(205)
  expect(response.data.items.at(-1)?.number).toBe(205)
  expect(fetchMock).toHaveBeenCalledTimes(3)
})

it('requests only assets associated with the selected chapter when chapterId is provided', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  await api.assets(9, 1, 100, 2162)

  expect(fetchMock).toHaveBeenCalledWith(
    '/api/asset?novel_id=9&page=1&page_size=100&chapter_id=2162',
    { headers: { 'Content-Type': 'application/json' } },
  )
})

it('loads newest uploaded voices first so refresh keeps the new item visible', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  await api.audioReferences(1)

  expect(fetchMock).toHaveBeenCalledWith(
    '/api/media-library/audio-references?page=1&page_size=24&sort=-id',
    { headers: { 'Content-Type': 'application/json' } },
  )
})

it('scopes audio library requests to the current project', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  await api.audioReferences(1, '', {}, 17)

  expect(fetchMock).toHaveBeenCalledWith(
    '/api/media-library/audio-references?page=1&page_size=24&sort=-id&novel_id=17',
    { headers: { 'Content-Type': 'application/json' } },
  )
})

it('creates a trimmed audio reference copy inside the current project', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: {},
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  await api.trimAudioReference(9, 2.5, 14, 17)

  expect(fetchMock).toHaveBeenCalledWith('/api/media-library/audio-references/9/trim', {
    headers: { 'Content-Type': 'application/json' },
    method: 'POST',
    body: JSON.stringify({ start: 2.5, end: 14, novel_id: 17 }),
  })
})

it('preserves max context characters in configuration create and update requests', async () => {
  const fetchMock = vi.fn().mockImplementation(() => new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: {},
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  const payload = { max_context_characters: 120000 }

  await api.createConfig(payload)
  await api.updateConfig(21, payload)

  expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/config', {
    headers: { 'Content-Type': 'application/json' },
    method: 'POST',
    body: JSON.stringify(payload),
  })
  expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/config/21', {
    headers: { 'Content-Type': 'application/json' },
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
})

it('parses authenticated remake progress SSE snapshots', async () => {
  const snapshot = {
    novel_id: 28,
    name: '重制项目',
    aggregate_status: 'processing',
    terminal: false,
    overall_progress: 42,
    source_summary: { total: 1, queued: 0, processing: 1, completed: 0, failed: 0 },
    sources: [],
    entry_path: '/create/short-drama/manual/28',
    updated_at: '2026-08-29T08:00:00+08:00',
  }
  const fetchMock = vi.fn().mockResolvedValue(new Response(
    `event: progress\ndata: ${JSON.stringify(snapshot)}\n\n`,
    { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
  ))
  vi.stubGlobal('fetch', fetchMock)
  const controller = new AbortController()
  const received = vi.fn()

  await api.streamRemakeProjectProgress(28, received, controller.signal)

  expect(received).toHaveBeenCalledWith(snapshot)
  expect(fetchMock).toHaveBeenCalledWith('/api/remake/projects/28/events', {
    headers: { Accept: 'text/event-stream' },
    cache: 'no-store',
    signal: controller.signal,
  })
})

it('reuses the generation request ID after a lost response and clears it after success', async () => {
  const fetchMock = vi.fn().mockRejectedValueOnce(new TypeError('Network disconnected'))
    .mockImplementation(async () => new Response(JSON.stringify({ code: 0, data: { id: 12 } })))
  vi.stubGlobal('fetch', fetchMock)
  await expect(api.generateVideo(713, 2)).rejects.toThrow('Network disconnected')
  await api.generateVideo(713, 2)
  await api.generateVideo(713, 2)
  const ids = fetchMock.mock.calls.map(call => (call[1] as RequestInit).headers as Record<string, string>)
    .map(headers => headers['X-Creation-Request-Id'])
  expect(ids[0]).toBeTruthy()
  expect(ids[1]).toBe(ids[0])
  expect(ids[2]).not.toBe(ids[0])
})

it('reuses the whole batch submission identity after a lost response', async () => {
  localStorage.clear()
  const payload = { novel_id: 9, asset_ids: [1, 2, 3, 4, 5], model_config_id: 7,
    clarity: '1.5K', aspect_ratio: '16:9', output_format: 'png' }
  const fetchMock = vi.fn()
    .mockRejectedValueOnce(new TypeError('Connection lost'))
    .mockResolvedValueOnce(new Response(JSON.stringify({ code: 0, data: { tasks: [], skipped_asset_ids: [] } })))
  vi.stubGlobal('fetch', fetchMock)
  await expect(api.generateAssetBatch(payload)).rejects.toThrow('Connection lost')
  await api.generateAssetBatch(payload)
  const first = fetchMock.mock.calls[0]?.[1] as RequestInit
  const second = fetchMock.mock.calls[1]?.[1] as RequestInit
  const requestId = new Headers(first.headers).get('X-Creation-Request-Id')
  expect(requestId).toBeTruthy()
  expect(new Headers(second.headers).get('X-Creation-Request-Id')).toBe(requestId)
  expect(fetchMock.mock.calls.map(call => call[0])).toEqual(['/api/asset/reference-batch', '/api/asset/reference-batch'])
  expect(JSON.parse(String(first.body)).asset_ids).toEqual([1, 2, 3, 4, 5])
})

it('reuses the video batch identity after a lost response', async () => {
  localStorage.clear()
  const payload = [{ scene_id: 11, model_config_id: 7, return_last_frame: false }]
  const fetchMock = vi.fn().mockRejectedValueOnce(new TypeError('Connection lost'))
    .mockResolvedValueOnce(new Response(JSON.stringify({ code: 0, data: { id: 'batch', status: 6 } })))
  vi.stubGlobal('fetch', fetchMock)
  await expect(api.generateVideoBatch(payload)).rejects.toThrow('Connection lost')
  await api.generateVideoBatch(payload)
  const first = new Headers((fetchMock.mock.calls[0]?.[1] as RequestInit).headers).get('X-Creation-Request-Id')
  expect(first).toBeTruthy()
  expect(new Headers((fetchMock.mock.calls[1]?.[1] as RequestInit).headers).get('X-Creation-Request-Id')).toBe(first)
})

it('coalesces concurrent api.task polls into a single GET /api/task/batch request and isolates aborts and 404s', async () => {
  const ids = Array.from({ length: 16 }, (_, idx) => `00000000-0000-4000-8000-${String(idx + 1).padStart(12, '0')}`)
  const missingId = '00000000-0000-4000-8000-999999999999'
  const abortedId = '00000000-0000-4000-8000-888888888888'
  const batchPayload: Record<string, { id: string; task_type: number; status: number; created_at: string }> = {}
  for (const id of ids) {
    batchPayload[id] = { id, task_type: 2, status: 2, created_at: '2026-12-21T00:00:00Z' }
  }

  const fetchMock = vi.fn().mockImplementation(async (url: string) => new Response(JSON.stringify({
    code: 0,
    message: 'ok',
    data: url.startsWith('/api/task/batch?') ? batchPayload : batchPayload[ids[0]!],
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)

  const abortCtrl = new AbortController()
  const validPromises = ids.map(id => api.task(id))
  const missingPromise = api.task(missingId)
  const abortedPromise = api.task(abortedId, abortCtrl.signal)
  abortCtrl.abort()

  await expect(abortedPromise).rejects.toMatchObject({ name: 'AbortError' })
  await expect(missingPromise).rejects.toMatchObject({ code: 404 })
  const resolved = await Promise.all(validPromises)

  expect(fetchMock).toHaveBeenCalledTimes(1)
  const requestedUrl = String(fetchMock.mock.calls[0]?.[0])
  expect(requestedUrl).toContain('/api/task/batch?ids=')
  expect(requestedUrl).not.toContain(abortedId)
  expect(resolved.map(item => item.data.id)).toEqual(ids)

  // Single non-concurrent api.task call still uses classic /api/task/{id}
  await api.task(ids[0]!)
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(fetchMock.mock.calls[1]?.[0]).toBe(`/api/task/${ids[0]}`)
})

it('aligns staggered waitForTaskPollSlot callers onto one shared wakeup tick', async () => {
  vi.useFakeTimers()
  try {
    const { waitForTaskPollSlot } = await import('./api')
    const wokeAt: number[] = []
    const waiters: Promise<void>[] = []
    for (let i = 0; i < 8; i += 1) {
      waiters.push(waitForTaskPollSlot(2000).then(() => { wokeAt.push(Date.now()) }))
      await vi.advanceTimersByTimeAsync(100)
    }
    expect(wokeAt).toEqual([])
    await vi.advanceTimersByTimeAsync(1200)
    await Promise.all(waiters)
    expect(wokeAt).toHaveLength(8)
    expect(new Set(wokeAt).size).toBe(1)
  } finally {
    vi.useRealTimers()
  }
})
