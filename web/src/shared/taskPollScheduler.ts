interface SharedTaskPollBucket {
  createdAt: number
  dueAt: number
  timerFn: typeof setTimeout
  timer: ReturnType<typeof setTimeout>
  waiters: Set<() => void>
}

const sharedTaskPollBuckets = new Set<SharedTaskPollBucket>()

function abortReason(signal?: AbortSignal): unknown {
  return signal?.reason ?? new DOMException('Aborted', 'AbortError')
}

/**
 * Align concurrent task-polling loops onto a shared wakeup tick so microtask
 * coalescing in `api.task` merges 15–20 independent task reads into a single
 * `GET /api/task/batch` request without exceeding each caller's `intervalMs`.
 */
export function waitForTaskPollSlot(intervalMs: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.reject(abortReason(signal))
  const now = Date.now()
  for (const existing of sharedTaskPollBuckets) {
    if (existing.timerFn !== setTimeout || existing.dueAt <= now || existing.createdAt > now) {
      sharedTaskPollBuckets.delete(existing)
    }
  }
  const safeInterval = Math.max(0, intervalMs)
  const minDue = now + Math.max(250, Math.floor(safeInterval * 0.5))
  const maxDue = now + safeInterval
  let chosen: SharedTaskPollBucket | undefined
  for (const candidate of sharedTaskPollBuckets) {
    if (candidate.dueAt >= minDue && candidate.dueAt <= maxDue) {
      chosen = candidate
      break
    }
  }
  if (!chosen) {
    const waiters = new Set<() => void>()
    const bucket: SharedTaskPollBucket = {
      createdAt: now,
      dueAt: maxDue,
      timerFn: setTimeout,
      waiters,
      timer: setTimeout(() => {
        sharedTaskPollBuckets.delete(bucket)
        const callbacks = [...waiters]
        waiters.clear()
        for (const cb of callbacks) cb()
      }, safeInterval),
    }
    sharedTaskPollBuckets.add(bucket)
    chosen = bucket
  }
  const activeBucket = chosen
  return new Promise<void>((resolve, reject) => {
    const onFire = () => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }
    const onAbort = () => {
      activeBucket.waiters.delete(onFire)
      if (activeBucket.waiters.size === 0) {
        clearTimeout(activeBucket.timer)
        sharedTaskPollBuckets.delete(activeBucket)
      }
      reject(abortReason(signal))
    }
    activeBucket.waiters.add(onFire)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}
