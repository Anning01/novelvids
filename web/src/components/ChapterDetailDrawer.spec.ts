import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import ChapterDetailDrawer from './ChapterDetailDrawer.vue'

afterEach(() => {
  document.body.innerHTML = ''
  document.body.style.overflow = ''
})

describe('ChapterDetailDrawer', () => {
  it('shows editable chapter details and emits the saved values', async () => {
    const wrapper = mount(ChapterDetailDrawer, {
      props: {
        open: true,
        chapterNumber: 3,
        title: '风雪夜归人',
        content: '原始章节内容',
      },
      attachTo: document.body,
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.get('[role="dialog"]').text()).toContain('第 3 集 · 章节详情')
    await wrapper.get('input').setValue('新的章节标题')
    await wrapper.get('textarea').setValue('新的章节内容')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('save')).toEqual([[{
      name: '新的章节标题',
      content: '新的章节内容',
    }]])
  })

  it('closes with Escape and locks background scrolling while open', async () => {
    const wrapper = mount(ChapterDetailDrawer, {
      props: { open: true, chapterNumber: 1, title: '章节', content: '' },
      attachTo: document.body,
      global: { stubs: { Teleport: true } },
    })

    expect(document.body.style.overflow).toBe('hidden')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('separates source text and director screenplay tabs and emits regenerate with edited source text', async () => {
    const wrapper = mount(ChapterDetailDrawer, {
      props: {
        open: true,
        chapterNumber: 1,
        title: '初入山门',
        content: '旧章节原文',
        screenplay: '1-1 山门 外 日\n△ 少年踏上石阶。',
        canRegenerateScreenplay: true,
      },
      attachTo: document.body,
      global: { stubs: { Teleport: true } },
    })

    const tabs = wrapper.findAll('.chapter-detail-drawer__tabs button')
    expect(tabs.map(t => t.text())).toEqual(['原文', '导演剧本'])
    // Switch to source tab, edit source text, and click "重新生成导演剧本"
    await tabs[0]!.trigger('click')
    await wrapper.get('textarea[aria-label="章节原文"]').setValue('新章节原文：少年推开山门。')
    const regenBtn = wrapper.get('.chapter-detail-drawer__regenerate')
    expect(regenBtn.text()).toBe('重新生成导演剧本')
    await regenBtn.trigger('click')

    expect(wrapper.emitted('regenerate')).toEqual([[{
      name: '初入山门',
      content: '新章节原文：少年推开山门。',
    }]])
  })
})
