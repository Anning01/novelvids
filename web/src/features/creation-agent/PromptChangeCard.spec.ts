import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import PromptChangeCard from './PromptChangeCard.vue'
import type { AgentChange } from './types'

const change: AgentChange = { id: 1, task_id: 'run', created_at: '', reverted_at: null,
  changes: [{ kind: 'scene', target_id: 5, target_label: '雨夜空镜', operation: 'delete',
    before: { description: '空站台', prompt: '完整雨夜画面' }, after: {}, after_version: 'version' }] }

it('shows deleted content and undo without linking to a hidden object', async () => {
  const wrapper = mount(PromptChangeCard, { props: { change, canUndo: true } })
  await wrapper.get('button[aria-expanded="false"]').trigger('click')
  expect(wrapper.text()).toContain('已移除')
  expect(wrapper.text()).toContain('完整雨夜画面')
  expect(wrapper.findAll('button').some(button => button.text() === '雨夜空镜')).toBe(false)
  await wrapper.get('button[aria-label="撤销这次修改"]').trigger('click')
  expect(wrapper.emitted('undo')).toEqual([[1]])
  await wrapper.setProps({ change: { ...change, reverted_at: '2026-09-10' } })
  await wrapper.findAll('button').find(button => button.text() === '雨夜空镜')!.trigger('click')
  expect(wrapper.emitted('locate')).toEqual([[change.changes[0]]])
})

it('renders setting field changes and preserves legacy prompt history', async () => {
  const wrapper = mount(PromptChangeCard, { props: { canUndo: true, change: { ...change, changes: [{
    kind: 'asset', target_id: 8, before: { description: '原描述', base_traits: '原提示词' },
    after: { description: '新描述', base_traits: '新提示词' }, after_version: 'version',
  }] } } })
  await wrapper.get('button[aria-expanded="false"]').trigger('click')
  expect(wrapper.text()).toContain('已保存')
  expect(wrapper.text()).toContain('原描述')
  expect(wrapper.text()).toContain('新提示词')
})

it('renders newly created episode screenplay and project profile changes', async () => {
  const wrapper = mount(PromptChangeCard, {
    props: {
      canUndo: true,
      change: {
        ...change,
        changes: [
          {
            kind: 'project',
            target_id: 111,
            target_label: '项目设定 · 天裂东京',
            operation: 'update',
            before: { story_outline: '' },
            after: { story_outline: '苍穹裂开，巨兽降临东京。', project_setting: '现代都市特摄' },
            after_version: 'v1',
          },
          {
            kind: 'chapter',
            target_id: 8501,
            chapter_id: 8501,
            target_label: '第 1 集 · 天裂东京',
            operation: 'create',
            before: {},
            after: { name: '天裂东京', screenplay: '1-1 涩谷十字路口 外 正午' },
            after_version: 'v1',
          },
        ],
      },
    },
  })
  await wrapper.get('button[aria-expanded="false"]').trigger('click')
  expect(wrapper.text()).toContain('故事大纲')
  expect(wrapper.text()).toContain('苍穹裂开，巨兽降临东京。')
  expect(wrapper.text()).toContain('导演剧本')
  expect(wrapper.text()).toContain('1-1 涩谷十字路口 外 正午')
})
