import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import SceneBlockingMapAction from './SceneBlockingMapAction.vue'
import { api } from '@/api'
import type { Scene } from '@/types'

vi.mock('@/api', () => ({
  api: {
    generateBlockingMap: vi.fn(),
    task: vi.fn(),
    scene: vi.fn(),
  },
  sleep: vi.fn(),
}))

const baseScene: Scene = {
  id: 7,
  sequence: 1,
  prompt: '方平在教室回神',
  created_at: '',
  updated_at: '',
}

const sceneWithBlocking: Scene = {
  ...baseScene,
  blocking_reference: {
    type: 'image',
    url: '/api/scene/7/blocking-map.svg',
    mention_url: 'novelvids:blocking-map',
    name: '空间定位图',
    rules: {},
  },
}

beforeEach(() => {
  vi.clearAllMocks()
})

it('generates a blocking map for an existing shot after flushing pending edits', async () => {
  const beforeGenerate = vi.fn().mockResolvedValue(undefined)
  vi.mocked(api.generateBlockingMap).mockResolvedValue({
    code: 0,
    message: '',
    data: { id: 'blocking-job', task_type: 3, status: 1, created_at: '' },
  })
  vi.mocked(api.task).mockResolvedValue({
    code: 0,
    message: '',
    data: { id: 'blocking-job', task_type: 3, status: 3, response_data: { scene_ids: [7], blocking_maps: 1 }, created_at: '' },
  })
  vi.mocked(api.scene).mockResolvedValue({ code: 0, message: '', data: sceneWithBlocking })

  const wrapper = mount(SceneBlockingMapAction, {
    props: { scene: baseScene, assistantModelConfigId: 33, beforeGenerate },
  })
  const button = wrapper.get('[aria-label="生成空间定位图"]')
  expect(button.text()).toContain('生成定位图')

  await button.trigger('click')
  await flushPromises()

  expect(beforeGenerate).toHaveBeenCalledTimes(1)
  expect(api.generateBlockingMap).toHaveBeenCalledWith(7, 33, false)
  expect(wrapper.emitted('submitted')?.[0]).toEqual(['blocking-job'])
  expect(wrapper.emitted('updated')?.[0]).toEqual([sceneWithBlocking])

  await wrapper.setProps({ scene: sceneWithBlocking })
  expect(wrapper.get('[aria-label="重新生成空间定位图"]').text()).toContain('重新生成定位图')
  wrapper.unmount()
})

it('shows the failure alert and retries with restart enabled', async () => {
  vi.mocked(api.generateBlockingMap)
    .mockResolvedValueOnce({ code: 0, message: '', data: { id: 'job-1', task_type: 3, status: 1, created_at: '' } })
    .mockResolvedValueOnce({ code: 0, message: '', data: { id: 'job-2', task_type: 3, status: 1, created_at: '' } })
  vi.mocked(api.task)
    .mockResolvedValueOnce({ code: 0, message: '', data: { id: 'job-1', task_type: 3, status: 4, error_message: '模型响应超时', created_at: '' } })
    .mockResolvedValueOnce({ code: 0, message: '', data: { id: 'job-2', task_type: 3, status: 3, created_at: '' } })
  vi.mocked(api.scene).mockResolvedValue({ code: 0, message: '', data: sceneWithBlocking })

  const wrapper = mount(SceneBlockingMapAction, { props: { scene: baseScene } })
  await wrapper.get('[aria-label="生成空间定位图"]').trigger('click')
  await flushPromises()

  expect(wrapper.get('[role="alert"]').text()).toContain('模型响应超时')
  const retryButton = wrapper.get('[aria-label="重试生成空间定位图"]')
  await retryButton.trigger('click')
  await flushPromises()

  expect(api.generateBlockingMap).toHaveBeenNthCalledWith(2, 7, undefined, true)
  expect(wrapper.emitted('updated')?.at(-1)).toEqual([sceneWithBlocking])
  wrapper.unmount()
})
