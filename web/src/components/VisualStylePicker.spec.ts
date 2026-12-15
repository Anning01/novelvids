import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import VisualStylePicker from './VisualStylePicker.vue'
import { api } from '@/api'
import { createFallbackVisualStyles } from '@/shared/visualStylesCatalog'
import type { VisualStyleItem } from '@/types'

vi.mock('@/shared/notice', () => ({
  notice: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}))

describe('VisualStylePicker categorized style library with 3-image hover preview & custom CRUD', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
    delete document.documentElement.dataset.appTheme
  })

  it.each(['light', 'dark'])('filters 真人 / 3D / 2D / 自定义 categories, renders 3-image hover preview, and searches in %s mode', async (theme) => {
    document.documentElement.dataset.appTheme = theme
    const styles = createFallbackVisualStyles()
    const wrapper = mount(VisualStylePicker, {
      props: {
        modelValue: 'realistic-urban',
        styles,
        ariaLabel: '视觉风格',
      },
      attachTo: document.body,
    })

    const trigger = wrapper.get('[data-test="visual-style-trigger"]')
    expect(trigger.text()).toContain('写实都市')
    expect(trigger.find('img').attributes('src')).toBe('/style-library/realistic-urban/char.webp')

    await trigger.trigger('click')
    await flushPromises()

    const popover = document.body.querySelector('[data-test="style-library-popover"]')!
    expect(popover).toBeTruthy()

    // Check category counts: 23 total = 11 realistic + 6 3d + 6 2d + 0 custom
    expect(document.body.querySelector('[data-test="style-tab-all"]')?.textContent).toContain('23')
    expect(document.body.querySelector('[data-test="style-tab-realistic"]')?.textContent).toContain('11')
    expect(document.body.querySelector('[data-test="style-tab-3d"]')?.textContent).toContain('6')
    expect(document.body.querySelector('[data-test="style-tab-2d"]')?.textContent).toContain('6')
    expect(document.body.querySelector('[data-test="style-tab-custom"]')?.textContent).toContain('0')

    // Hover over 写实都市 -> floating 3-image preview renders char + wide scene + prop
    const urbanCard = document.body.querySelector<HTMLElement>('[data-test="style-card-realistic-urban"]')!
    urbanCard.parentElement!.dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }))
    await flushPromises()

    const preview = document.body.querySelector('[data-test="style-hover-preview"]')!
    expect(preview).toBeTruthy()
    const imgs = [...preview.querySelectorAll('img')].map(img => img.getAttribute('src'))
    expect(imgs).toEqual([
      '/style-library/realistic-urban/char.webp',
      '/style-library/realistic-urban/scene.webp',
      '/style-library/realistic-urban/prop.webp',
    ])
    expect(preview.querySelectorAll('figure.is-wide')).toHaveLength(1)

    // Filter to 3D tab -> only 6 3D cards render
    document.body.querySelector<HTMLButtonElement>('[data-test="style-tab-3d"]')!.click()
    await flushPromises()
    expect(document.body.querySelectorAll('[role="listbox"] [role="option"]')).toHaveLength(6)
    expect(document.body.querySelector('[data-test="style-card-xianxia-3d"]')).toBeTruthy()
    expect(document.body.querySelector('[data-test="style-card-anime-japanese"]')).toBeNull()

    // Search with no match -> shows empty state
    const searchInput = document.body.querySelector<HTMLInputElement>('.style-library-search input')!
    searchInput.value = '不存在的奇异画风XYZ'
    searchInput.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    expect(document.body.querySelector('[data-test="style-library-empty"]')).toBeTruthy()

    wrapper.unmount()
  })

  it('creates, uploads local sample images, edits, and deletes reusable team custom styles and respects disabled state', async () => {
    const uploadSpy = vi.spyOn(api, 'upload').mockResolvedValue({
      filename: '20261214_demo.webp',
      original_filename: 'demo.webp',
      content_type: 'image/webp',
      file_path: '/media/20261214_demo.webp',
      message: 'ok',
    })
    const createSpy = vi.spyOn(api, 'createCustomVisualStyle').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        id: 7,
        key: 'custom:7',
        label: '港风霓虹胶片',
        category: 'custom',
        source: 'custom',
        thumbnail_url: '/media/20261214_demo.webp',
        feature_image_urls: ['/media/20261214_demo.webp'],
        image_prompt_preview: '王家卫式抽帧霓虹胶片颗粒，墨绿与暖黄对比',
        video_prompt_preview: '手持快门拖影与慢镜头情绪特写',
      },
    })
    const updateSpy = vi.spyOn(api, 'updateCustomVisualStyle').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        id: 7,
        key: 'custom:7',
        label: '港风霓虹胶片·V2',
        category: 'custom',
        source: 'custom',
        thumbnail_url: '',
        feature_image_urls: [],
        image_prompt_preview: '升级版港风青黄胶片质感',
        video_prompt_preview: '升级版港风青黄胶片质感',
      },
    })
    const deleteSpy = vi.spyOn(api, 'deleteCustomVisualStyle').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: null,
    })

    let currentStyles: VisualStyleItem[] = createFallbackVisualStyles()
    let currentValue = 'realistic-general'

    const wrapper = mount(VisualStylePicker, {
      props: {
        modelValue: currentValue,
        styles: currentStyles,
        'onUpdate:modelValue': (val: string) => {
          currentValue = val
          void wrapper.setProps({ modelValue: val })
        },
        onStylesChange: (next: VisualStyleItem[]) => {
          currentStyles = next
          void wrapper.setProps({ styles: next })
        },
      },
      attachTo: document.body,
    })

    // Open popover and click 新建自定义风格 -> popover hides so it never overlaps the modal
    await wrapper.get('[data-test="visual-style-trigger"]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-test="open-create-custom-style"]')!.click()
    await flushPromises()
    expect(document.body.querySelector('[data-test="style-library-popover"]')).toBeNull()

    // Validation check when submitting empty form
    document.body.querySelector<HTMLButtonElement>('[data-test="submit-custom-style"]')!.click()
    await flushPromises()
    expect(document.body.querySelector('[role="alert"]')).toBeTruthy()
    expect(createSpy).not.toHaveBeenCalled()

    // Fill & upload a local sample image to slot 0 (no URL textarea exists)
    expect(document.body.querySelector('[data-test="custom-style-sample-urls"]')).toBeNull()
    expect(document.body.querySelector('[data-test="custom-style-sample-uploader"]')).toBeTruthy()
    const fileInput = document.body.querySelector<HTMLInputElement>('[data-test="custom-sample-input-0"]')!
    const sampleFile = new File(['webp'], 'demo.webp', { type: 'image/webp' })
    Object.defineProperty(fileInput, 'files', { configurable: true, value: [sampleFile] })
    fileInput.dispatchEvent(new Event('change'))
    await flushPromises()
    expect(uploadSpy).toHaveBeenCalledWith(sampleFile)

    const nameInput = document.body.querySelector<HTMLInputElement>('[data-test="custom-style-name-input"]')!
    nameInput.value = '港风霓虹胶片'
    nameInput.dispatchEvent(new Event('input'))
    const promptInput = document.body.querySelector<HTMLTextAreaElement>('[data-test="custom-style-image-prompt"]')!
    promptInput.value = '王家卫式抽帧霓虹胶片颗粒，墨绿与暖黄对比'
    promptInput.dispatchEvent(new Event('input'))
    await flushPromises()

    document.body.querySelector<HTMLFormElement>('form.app-modal-card')!.dispatchEvent(new Event('submit', { cancelable: true }))
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      name: '港风霓虹胶片',
      cover_url: '/media/20261214_demo.webp',
      feature_image_urls: ['/media/20261214_demo.webp'],
    }))
    expect(currentValue).toBe('custom:7')
    expect(currentStyles.some(s => s.key === 'custom:7')).toBe(true)

    // Reopen popover, switch to 自定义 tab -> count is 1, edit and then delete
    await wrapper.get('[data-test="visual-style-trigger"]').trigger('click')
    await flushPromises()
    const customTab = document.body.querySelector<HTMLButtonElement>('[data-test="style-tab-custom"]')!
    expect(customTab.textContent).toContain('1')
    customTab.click()
    await flushPromises()

    document.body.querySelector<HTMLButtonElement>('[data-test="edit-custom-style-7"]')!.click()
    await flushPromises()
    const editName = document.body.querySelector<HTMLInputElement>('[data-test="custom-style-name-input"]')!
    editName.value = '港风霓虹胶片·V2'
    editName.dispatchEvent(new Event('input'))
    await flushPromises()
    document.body.querySelector<HTMLFormElement>('form.app-modal-card')!.dispatchEvent(new Event('submit', { cancelable: true }))
    await flushPromises()
    expect(updateSpy).toHaveBeenCalledOnce()

    // Delete custom style -> confirms and falls back to first builtin style
    document.body.querySelector<HTMLButtonElement>('[data-test="delete-custom-style-7"]')!.click()
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-test="confirm-delete-custom-style"]')!.click()
    await flushPromises()
    expect(deleteSpy).toHaveBeenCalledWith(7)
    expect(currentValue).toBe('realistic-general')

    // Disabled state blocks opening
    await wrapper.setProps({ disabled: true })
    closeIfOpen: {
      if (document.body.querySelector('[data-test="style-library-popover"]')) {
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        await flushPromises()
      }
      break closeIfOpen
    }
    await wrapper.get('[data-test="visual-style-trigger"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-test="style-library-popover"]')).toBeNull()

    wrapper.unmount()
  })
})
