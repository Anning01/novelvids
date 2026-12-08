import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import VideoPreviewDialog from './VideoPreviewDialog.vue'

describe('VideoPreviewDialog', () => {
  it.each(['light', 'dark'])('opens, plays video with controls, and closes on close button in %s', async theme => {
    document.documentElement.dataset.appTheme = theme
    const wrapper = mount(VideoPreviewDialog, {
      attachTo: document.body,
      props: { open: true, src: '/media/ref.mp4', title: '动作参考' },
    })
    await flushPromises()

    const screen = new DOMWrapper(document.body)
    const dialog = screen.get<HTMLDialogElement>('dialog.video-preview-dialog')
    expect(dialog.element.open).toBe(true)
    expect(dialog.attributes('aria-label')).toBe('动作参考视频预览')
    const video = screen.get<HTMLVideoElement>('dialog.video-preview-dialog video')
    expect(video.attributes('src')).toBe('/media/ref.mp4')
    expect(video.attributes('controls')).toBeDefined()

    await screen.get('[aria-label="关闭视频预览"]').trigger('click')
    await flushPromises()
    expect(dialog.element.open).toBe(false)
    expect(wrapper.emitted('close')).toHaveLength(1)

    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it('shows an error fallback when the video fails to load', async () => {
    const wrapper = mount(VideoPreviewDialog, {
      attachTo: document.body,
      props: { open: true, src: '/media/broken.mp4', title: '损坏视频' },
    })
    await flushPromises()

    const screen = new DOMWrapper(document.body)
    await screen.get('dialog.video-preview-dialog video').trigger('error')
    expect(screen.get('dialog.video-preview-dialog [role="status"]').text()).toContain('视频加载失败')

    wrapper.unmount()
  })
})
