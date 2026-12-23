import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { extractVideoErrorText } from './videoGenerationError'
import BillingMediaDetailModal from '@/features/billing/BillingMediaDetailModal.vue'
import type { BillingRecord } from '@/types'

it('extracts readable video error messages from strings, structured error dicts, and fallbacks', () => {
  expect(
    extractVideoErrorText({
      error: '***.wav 时长为 1.16s, audio 需在 2–45.2s 之间, 请裁剪后重新提交',
    }),
  ).toBe('***.wav 时长为 1.16s, audio 需在 2–45.2s 之间, 请裁剪后重新提交')

  expect(
    extractVideoErrorText({
      error: {
        code: 'InvalidAudioDuration',
        message: 'audio 需在 2–45.2s 之间',
      },
    }),
  ).toBe('audio 需在 2–45.2s 之间（InvalidAudioDuration）')

  expect(extractVideoErrorText({}, '默认失败提示')).toBe('默认失败提示')
})

it('renders failure reason details card and copies error message in BillingMediaDetailModal', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.assign(navigator, { clipboard: { writeText } })
  const errorText = '***.wav 时长为 1.16s, audio 需在 2–45.2s 之间, 请裁剪后重新提交'
  const failedRecord: BillingRecord = {
    id: 42,
    novel_id: 1,
    task_type: 4,
    billing_type: 'video',
    model: 'happywan-jm',
    model_name: 'HappyWan-JM',
    cost: 0,
    currency: 'CNY',
    usage: {},
    status: 4,
    error_message: errorText,
    created_at: '2026-12-22T18:03:28Z',
    updated_at: '2026-12-22T18:04:00Z',
  }
  const wrapper = mount(BillingMediaDetailModal, {
    props: {
      record: failedRecord,
      projectName: '测试短剧',
    },
    global: {
      stubs: {
        teleport: true,
      },
    },
  })
  expect(wrapper.text()).toContain('失败原因详情')
  expect(wrapper.text()).toContain('错误消息')
  expect(wrapper.text()).toContain(errorText)

  await wrapper.get('button[aria-label="复制错误信息"]').trigger('click')
  await flushPromises()
  expect(writeText).toHaveBeenCalledWith(errorText)
  wrapper.unmount()
})
