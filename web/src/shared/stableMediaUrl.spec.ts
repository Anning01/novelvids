import { nextTick, ref } from 'vue'
import { describe, expect, it } from 'vitest'
import { canonicalMediaIdentity, useStableMediaUrl } from './stableMediaUrl'

describe('stableMediaUrl', () => {
  it('strips volatile Aliyun OSS and S3/R2 presign query parameters while keeping real object identity', () => {
    const ossPoll1 = 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139.mp4?OSSAccessKeyId=ak&Expires=1797330001&Signature=sigA'
    const ossPoll2 = 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139.mp4?OSSAccessKeyId=ak&Expires=1797330004&Signature=sigB'
    expect(canonicalMediaIdentity(ossPoll1)).toBe(
      'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139.mp4',
    )
    expect(canonicalMediaIdentity(ossPoll1)).toBe(canonicalMediaIdentity(ossPoll2))

    const r2Poll1 = 'https://acc.r2.cloudflarestorage.com/bucket/uploads/139.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=cred&X-Amz-Date=20261215T090001Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host&X-Amz-Signature=111'
    const r2Poll2 = 'https://acc.r2.cloudflarestorage.com/bucket/uploads/139.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=cred&X-Amz-Date=20261215T090004Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host&X-Amz-Signature=222'
    expect(canonicalMediaIdentity(r2Poll1)).toBe(canonicalMediaIdentity(r2Poll2))

    // Non-signature business query parameters are preserved
    expect(canonicalMediaIdentity('/api/drama-dubbing/tasks/1/download?artifact=video')).toBe(
      '/api/drama-dubbing/tasks/1/download?artifact=video',
    )
    expect(canonicalMediaIdentity('/api/drama-dubbing/tasks/1/download?artifact=audio')).not.toBe(
      canonicalMediaIdentity('/api/drama-dubbing/tasks/1/download?artifact=video'),
    )
  })

  it('locks the active URL across presigned query rotations and updates when the underlying media file changes', async () => {
    const raw = ref('https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139.mp4?OSSAccessKeyId=ak&Expires=100&Signature=s1')
    const stable = useStableMediaUrl(() => raw.value)

    expect(stable.value).toBe('https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139.mp4?OSSAccessKeyId=ak&Expires=100&Signature=s1')

    // Simulated 2.5s poll returning new presign params for the exact same file: must NOT change src
    raw.value = 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139.mp4?OSSAccessKeyId=ak&Expires=103&Signature=s2'
    await nextTick()
    expect(stable.value).toBe('https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139.mp4?OSSAccessKeyId=ak&Expires=100&Signature=s1')

    // Switching to dubbed result video: must update immediately
    raw.value = 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139-en-video.mp4?OSSAccessKeyId=ak&Expires=106&Signature=s3'
    await nextTick()
    expect(stable.value).toBe('https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/139-en-video.mp4?OSSAccessKeyId=ak&Expires=106&Signature=s3')
  })
})
