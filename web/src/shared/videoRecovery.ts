import { tr } from '@/i18n'
import { TaskStatusEnum, type Video } from '@/types'

export function videoRecoveryLabel(video?: Pick<Video, 'status' | 'metadata'> | null): string | undefined {
  if (video?.metadata?.recovery_expired) return tr('同步已停止')
  if (!video || ![TaskStatusEnum.PENDING, TaskStatusEnum.PROCESSING, TaskStatusEnum.QUEUED].includes(video.status)) return
  if (video.metadata?.cloud_generation_status === 'completed') return tr('云端已生成，正在同步')
  if (video.metadata?.sync_state === 'checking') return tr('正在核对原任务')
}
