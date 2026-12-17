import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import VideoTaskIdentity from './VideoTaskIdentity.vue'
import { TaskStatusEnum, type Video, type VideoGenerationModel } from '@/types'

const video: Video = {
  id: 157,
  scene_id: 704,
  model_type: 1,
  status: TaskStatusEnum.QUEUED,
  external_task_id: 'provider-task-9f5c',
  created_at: '2026-12-17T07:15:11.298277+00:00',
  updated_at: '2026-12-17T07:16:00+00:00',
  metadata: {
    model_name: '光影 B2 · 2.5 满血 1',
    model: 'local-sd25-b2',
    model_config_id: 406,
    group_name: '本地余额 B',
    api_protocol: 'guangying',
    agent_run_id: 'e799eeb8-eac4-44fd-9785-9ab714ac092a',
  },
}

it('shows the channel, model, task ids and submitted time for a screenshot', () => {
  const wrapper = mount(VideoTaskIdentity, { props: { video } })
  expect(wrapper.text()).toContain('光影 B2 · 2.5 满血 1')
  expect(wrapper.text()).toContain('local-sd25-b2 · #406')
  expect(wrapper.text()).toContain('本地余额 B · guangying')
  expect(wrapper.text()).toContain('e799eeb8-eac4-44fd-9785-9ab714ac092a')
  expect(wrapper.text()).toContain('#157')
  expect(wrapper.text()).toContain('provider-task-9f5c')
  expect(wrapper.text()).toContain('发起时间')
  expect(wrapper.get('time').attributes('datetime')).toBe(video.created_at)
  expect(wrapper.get('time').text()).not.toBe('')
})

it('falls back to the current model list for older records without channel metadata', () => {
  const legacy = {
    ...video,
    metadata: { model_config_id: 406, agent_run_id: video.metadata?.agent_run_id },
  }
  const models = [{
    config_id: 406,
    name: '光影 B2 · 2.5 满血 1',
    model: 'local-sd25-b2',
    group_name: '本地余额 B',
  }] as unknown as VideoGenerationModel[]
  const wrapper = mount(VideoTaskIdentity, { props: { video: legacy, models } })
  expect(wrapper.text()).toContain('光影 B2 · 2.5 满血 1')
  expect(wrapper.text()).toContain('本地余额 B')
  expect(wrapper.text()).toContain('local-sd25-b2')
})

it('shows 未记录 instead of inventing missing identifiers and hides itself without a video', () => {
  const wrapper = mount(VideoTaskIdentity, { props: { video: { ...video, external_task_id: undefined, metadata: {} } } })
  expect(wrapper.text()).toContain('未记录')
  expect(wrapper.text()).not.toContain('provider-task-9f5c')
  wrapper.unmount()
  expect(mount(VideoTaskIdentity).find('.video-task-identity').exists()).toBe(false)
})
