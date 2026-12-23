import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'

afterEach(() => vi.unstubAllGlobals())

it.each([
  [413, '<html>Request Entity Too Large</html>', '视频超过上传服务的大小限制'],
  [502, '<html>Bad Gateway</html>', '服务暂不可用，请稍后重试'],
  [400, '{"code":400,"message":"视频时长超过限制"}', '视频时长超过限制'],
])('shows a readable upload error for HTTP %i', async (status, responseText, message) => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({code:0,data:{direct:false}})))
  vi.stubGlobal('XMLHttpRequest', class {
    status = status
    responseText = responseText
    upload = {}
    onload = () => {}
    open() {}
    setRequestHeader() {}
    send() { this.onload() }
  })
  await expect(api.uploadRemakeVideo(new File(['video'], 'test.mp4'))).rejects.toThrow(message)
})

it('uploads directly via FormData POST for Aliyun OSS and presigned PUT binary for Cloudflare R2', async () => {
  const xhrCalls: Array<{ method: string; url: string; headers: Record<string, string>; body: unknown }> = []
  vi.stubGlobal('XMLHttpRequest', class {
    status = 200
    responseText = ''
    upload: { onprogress?: (e: ProgressEvent) => void; onload?: () => void } = {}
    onload = () => {}
    private method = ''
    private url = ''
    private headers: Record<string, string> = {}
    open(method: string, url: string) {
      this.method = method
      this.url = url
    }
    setRequestHeader(name: string, value: string) {
      this.headers[name] = value
    }
    send(body: unknown) {
      xhrCalls.push({ method: this.method, url: this.url, headers: { ...this.headers }, body })
      this.upload.onload?.()
      this.onload()
    }
  })

  const finalizedRecord = {
    upload_token: 'tok-1',
    storage_provider: 's3',
    object_key: 'remake/sources/0/1/ep01.mp4',
    original_filename: 'ep01.mp4',
    size_bytes: 5,
    duration_seconds: 10,
    width: 1080,
    height: 1920,
    container_format: 'mp4',
    checksum: 'a'.repeat(64),
    status: 'ready',
    expires_at: '2026-12-22T01:00:00Z',
  }

  // 1) Aliyun OSS: FormData POST
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({
      code: 0,
      data: {
        direct: true,
        provider: 'aliyun',
        method: 'POST',
        object_key: 'remake/sources/0/1/ep01.mp4',
        upload_url: 'https://bucket.oss-cn-beijing.aliyuncs.com',
        fields: { key: 'remake/sources/0/1/ep01.mp4', OSSAccessKeyId: 'ak', policy: 'p', signature: 's' },
      },
    }))
    .mockResolvedValueOnce(Response.json({ code: 0, data: { ...finalizedRecord, storage_provider: 'aliyun' } }))
    // 2) Cloudflare R2: Presigned PUT binary
    .mockResolvedValueOnce(Response.json({
      code: 0,
      data: {
        direct: true,
        provider: 's3',
        method: 'PUT',
        object_key: 'remake/sources/0/1/ep02.mp4',
        upload_url: 'https://acct.r2.cloudflarestorage.com/bucket/remake/sources/0/1/ep02.mp4?X-Amz-Signature=sig',
        headers: { 'Content-Type': 'video/mp4' },
        fields: {},
      },
    }))
    .mockResolvedValueOnce(Response.json({ code: 0, data: { ...finalizedRecord, object_key: 'remake/sources/0/1/ep02.mp4' } }))
  vi.stubGlobal('fetch', fetchMock)

  const file1 = new File(['video1'], 'ep01.mp4', { type: 'video/mp4' })
  const ossOut = await api.uploadRemakeVideo(file1)
  expect(ossOut.storage_provider).toBe('aliyun')
  expect(xhrCalls[0]!.method).toBe('POST')
  expect(xhrCalls[0]!.body).toBeInstanceOf(FormData)
  expect((xhrCalls[0]!.body as FormData).get('OSSAccessKeyId')).toBe('ak')
  expect((xhrCalls[0]!.body as FormData).get('file')).toBe(file1)

  const file2 = new File(['video2'], 'ep02.mp4', { type: 'video/mp4' })
  const r2Out = await api.uploadRemakeVideo(file2)
  expect(r2Out.storage_provider).toBe('s3')
  expect(xhrCalls[1]!.method).toBe('PUT')
  expect(xhrCalls[1]!.headers).toEqual({ 'Content-Type': 'video/mp4' })
  expect(xhrCalls[1]!.body).toBe(file2)
})
