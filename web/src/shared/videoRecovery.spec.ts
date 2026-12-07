import { expect, it } from 'vitest'
import { TaskStatusEnum } from '@/types'
import { videoRecoveryLabel } from './videoRecovery'

it('shows delivery problems separately from confirmed generation outcomes across the canvas', () => {
  expect(videoRecoveryLabel({ status: TaskStatusEnum.PROCESSING, metadata: { cloud_generation_status: 'completed' } })).toBe('云端已生成，正在同步')
  expect(videoRecoveryLabel({ status: TaskStatusEnum.PENDING, metadata: { sync_state: 'checking' } })).toBe('正在核对原任务')
  expect(videoRecoveryLabel({ status: TaskStatusEnum.FAILED, metadata: { recovery_expired: true } })).toBe('同步已停止')
  expect(videoRecoveryLabel({ status: TaskStatusEnum.COMPLETED, metadata: { cloud_generation_status: 'completed' } })).toBeUndefined()
  expect(videoRecoveryLabel({ status: TaskStatusEnum.FAILED, metadata: {} })).toBeUndefined()
})
