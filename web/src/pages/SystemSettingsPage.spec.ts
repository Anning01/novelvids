import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import SystemSettingsPage from './SystemSettingsPage.vue'
import { api } from '@/api'
import { notice } from '@/shared/notice'

vi.mock('@/shared/notice', () => ({ notice: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

describe('SystemSettingsPage 6-tab Cat API-style system configuration', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('loads 6 configuration tabs, preserves masked secrets, edits HTML email templates, and guards *.r2.dev domains', async () => {
    vi.spyOn(api, 'adminSystemSettings').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        site_name: '猫影短剧',
        site_short_name: '猫影',
        site_subtitle: 'NOVEL STUDIO',
        page_title: '猫影短剧 | AI 短剧创作工作台',
        site_url: 'http://localhost:3000',
        api_endpoint: 'http://localhost:9000',
        contact_info: '客服 QQ：864399407',
        prompt_language: 'zh',
        login_agreement_enabled: true,
        login_agreement_mode: 'checkbox',
        login_agreements: [{ id: 'terms', title: '用户服务协议', content_md: '# 服务协议' }],
        registration_enabled: true,
        email_verify_enabled: true,
        wechat_login_enabled: true,
        wechat_app_secret_configured: true,
        linuxdo_oauth_enabled: true,
        github_oauth_enabled: true,
        google_oauth_enabled: true,
        smtp_host: 'smtp.qq.com',
        smtp_port: 465,
        smtp_password_configured: true,
        payment_enabled: true,
        wxpay_enabled: true,
        wxpay_app_id: 'wx-demo-appid-001',
        wxpay_mch_id: 'mch-demo-example',
        wxpay_serial_no: '78C02EED0000DEMO',
        wxpay_api_v3_key_configured: true,
        wxpay_private_key_configured: true,
        alipay_enabled: true,
        storage_driver: 'hybrid',
        oss_bucket: 'dramas-x',
        oss_access_key_secret_configured: true,
        s3_bucket: 'cat-media',
        s3_public_base_url: 'https://cdn.example.com',
        release_banner_enabled: true,
      },
    })

    const releaseSpy = vi.spyOn(api, 'releaseStatus').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        installed: '2.2.0',
        installed_summary: '工作台 2.2.0',
        has_update: false,
        busy: false,
        runtime: { mode: 'source', branch: 'feat/sub2api-grouped-models', commit: '6ff74094' },
        latest: {
          version: '2.2.0',
          required: [],
          online: true,
          summary: '工作台 2.2.0，包含本次合并的功能与修复。',
          summary_en: 'Studio 2.2.0',
          html_url: 'https://github.com/Anning01/novelvids/releases/tag/v2.2.0',
        },
        updater: null,
      },
    })

    vi.spyOn(api, 'emailTemplates').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [
          {
            event: 'verify_code',
            title: '注册 / 登录邮箱验证码',
            category: '认证安全',
            description: '发送注册验证码',
            placeholders: ['site_name', 'verification_code', 'expires_in_minutes'],
            subject: '【{{site_name}}】验证码：{{verification_code}}',
            html: '<div><h1>{{verification_code}}</h1></div>',
            is_custom: false,
            updated_at: '',
            preview: {
              subject: '【猫影短剧】验证码：682941',
              html: '<div><h1>682941</h1></div>',
            },
          },
        ],
      },
    })

    const updateSpy = vi.spyOn(api, 'updateAdminSystemSettings').mockImplementation(async (settings) => ({
      code: 0,
      message: 'ok',
      data: { ...settings, smtp_password_configured: true },
    }))
    const revealSpy = vi.spyOn(api, 'revealAdminSystemSecret').mockImplementation(async (field) => ({
      code: 0,
      message: 'ok',
      data: { field, value: `revealed-${field}-secret` },
    }))
    const saveTplSpy = vi.spyOn(api, 'saveEmailTemplate').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [
          {
            event: 'verify_code',
            title: '注册 / 登录邮箱验证码',
            category: '认证安全',
            description: '发送注册验证码',
            placeholders: ['site_name', 'verification_code', 'expires_in_minutes'],
            subject: '【猫影】新主题 {{verification_code}}',
            html: '<div><h1>{{verification_code}}</h1></div>',
            is_custom: true,
            updated_at: '2026-12-13 15:30:00',
            preview: {
              subject: '【猫影】新主题 682941',
              html: '<div><h1>682941</h1></div>',
            },
          },
        ],
      },
    })

    const wrapper = mount(SystemSettingsPage, { global: { plugins: [createPinia()] } })
    await flushPromises()

    // Verify all 7 tabs render including 版本与更新, and zero native <select> or <input type="checkbox"> elements exist
    expect(wrapper.findAll('select')).toHaveLength(0)
    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0)
    expect(wrapper.findAll('[role="switch"]').length).toBeGreaterThanOrEqual(13)
    expect(wrapper.get('[aria-label="默认界面与提示词语言"][aria-haspopup="listbox"]').text()).toContain('简体中文（zh-CN）')
    const tabLabels = wrapper.findAll('[role="tab"]').map(btn => btn.text())
    expect(tabLabels).toEqual(['通用设置', '登录条款', '注册与认证', '邮件配置', '支付配置', '存储配置', '版本与更新'])
    expect(wrapper.get('[data-test="sys-header-version-pill"]').text()).toContain('v2.2.0')
    expect(wrapper.get('[data-test="sys-header-version-pill"]').text()).toContain('已是最新')

    // General tab exposes team custom model toggle and top release banner toggle
    const teamModelSwitch = wrapper.get('[data-test="toggle-team-model-config"]')
    expect(teamModelSwitch.attributes('aria-checked')).toBe('true')
    await teamModelSwitch.trigger('click')
    expect(teamModelSwitch.attributes('aria-checked')).toBe('false')

    // Switch to Version & Updates tab -> verify v2.2.0 up-to-date status, AppSwitch toggle, & manual update check
    await wrapper.get('[data-test="sys-header-version-pill"]').trigger('click')
    expect(wrapper.text()).toContain('当前已是最新版本 (v2.2.0)')
    const bannerSwitch = wrapper.get('[data-test="toggle-release-banner"]')
    expect(bannerSwitch.attributes('role')).toBe('switch')
    expect(bannerSwitch.attributes('aria-checked')).toBe('true')
    await bannerSwitch.trigger('click')
    expect(bannerSwitch.attributes('aria-checked')).toBe('false')
    await bannerSwitch.trigger('click')
    expect(bannerSwitch.attributes('aria-checked')).toBe('true')
    await wrapper.get('[data-test="check-release-btn"]').trigger('click')
    await flushPromises()
    expect(releaseSpy).toHaveBeenCalledWith(true)
    expect(notice.success).toHaveBeenCalledWith('当前已是最新版本 v2.2.0')

    // Switch to Email tab -> verify masked SMTP password dots & live iframe preview
    await wrapper.get('[data-test="sys-tab-email"]').trigger('click')
    expect(wrapper.text()).toContain('【猫影短剧】验证码：682941')
    await wrapper.get('[data-test="save-email-template"]').trigger('click')
    await flushPromises()
    expect(saveTplSpy).toHaveBeenCalledOnce()
    expect(wrapper.text()).toContain('已自定义模板')

    // Switch to Payment tab -> verify all sensitive credentials are masked with dots by default and only revealed on click
    await wrapper.get('[data-test="sys-tab-payment"]').trigger('click')
    expect(wrapper.text()).toContain('码支付（MaPay）')
    expect(wrapper.get('input[aria-label="易支付网关地址（API Base）"]').attributes('type')).toBe('url')
    expect(wrapper.get('[aria-label="下单交互模式"][aria-haspopup="listbox"]').text()).toContain('mapi.php')
    expect(wrapper.get('[data-test="toggle-mapay-refund"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('input[aria-label="码支付商户密钥（KEY）"]').attributes('type')).toBe('password')
    expect(wrapper.get('input[aria-label="码支付异步通知地址"]').attributes('type')).toBe('url')
    const appIdInput = wrapper.get('input[aria-label="应用 AppID"]')
    expect(appIdInput.attributes('type')).toBe('password')
    expect((appIdInput.element as HTMLInputElement).value).toBe('wx-demo-appid-001')

    const appIdToggle = appIdInput.element.parentElement!.querySelector<HTMLButtonElement>('[data-test="secret-field-toggle"]')!
    appIdToggle.click()
    await flushPromises()
    expect(appIdInput.attributes('type')).toBe('text')
    appIdToggle.click()
    await flushPromises()
    expect(appIdInput.attributes('type')).toBe('password')

    // Server-configured secret (APIv3 key) shows masked dots by default, reveals via API on Eye click, and hides back cleanly
    const v3Input = wrapper.get('input[aria-label="APIv3 密钥（32 位）"]')
    expect(v3Input.attributes('type')).toBe('password')
    expect((v3Input.element as HTMLInputElement).value).toContain('••••')
    const v3Toggle = v3Input.element.parentElement!.querySelector<HTMLButtonElement>('[data-test="secret-field-toggle"]')!
    v3Toggle.click()
    await flushPromises()
    expect(revealSpy).toHaveBeenCalledWith('wxpay_api_v3_key')
    expect(v3Input.attributes('type')).toBe('text')
    expect((v3Input.element as HTMLInputElement).value).toBe('revealed-wxpay_api_v3_key-secret')
    v3Toggle.click()
    await flushPromises()
    expect(v3Input.attributes('type')).toBe('password')

    // Multiline PEM private key also renders masked dots by default
    const pemTextarea = wrapper.get('textarea[aria-label="商户 API 私钥（apiclient_key.pem 内容）"]')
    expect(pemTextarea.classes()).toContain('is-masked')
    expect((pemTextarea.element as HTMLTextAreaElement).value).toContain('••••')

    // Switch to Storage tab -> verify *.r2.dev mainland China guardrail blocks save, plus direct redirect & OSS internal/CDN auth controls
    await wrapper.get('[data-test="sys-tab-storage"]').trigger('click')
    expect(wrapper.get('[data-test="toggle-media-direct-redirect"]').attributes('aria-checked')).toBe('true')
    const cdnAuthSwitch = wrapper.get('[data-test="toggle-oss-cdn-auth"]')
    expect(cdnAuthSwitch.attributes('aria-checked')).toBe('false')
    await cdnAuthSwitch.trigger('click')
    expect(cdnAuthSwitch.attributes('aria-checked')).toBe('true')
    expect(wrapper.get('input[aria-label="CDN URL 鉴权主密钥（Auth Key）"]').attributes('type')).toBe('password')
    await cdnAuthSwitch.trigger('click')
    expect(cdnAuthSwitch.attributes('aria-checked')).toBe('false')

    const pubUrlInput = wrapper.findAll('input').find(inp => inp.element.value === 'https://cdn.example.com')!
    await pubUrlInput.setValue('https://pub-demo.r2.dev')
    expect(wrapper.text()).toContain('*.r2.dev')
    expect(wrapper.get('[data-test="save-system-settings"]').attributes('disabled')).toBeDefined()

    // Fix CDN domain and save system settings
    await pubUrlInput.setValue('https://cdn.catshadow.cn')
    expect(wrapper.get('[data-test="save-system-settings"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-test="save-system-settings"]').trigger('click')
    await flushPromises()

    expect(updateSpy).toHaveBeenCalledOnce()
    expect(updateSpy.mock.calls[0]?.[0]).toMatchObject({ team_model_config_enabled: false })
    expect(notice.success).toHaveBeenCalledWith('系统设置已保存并立即生效')
    wrapper.unmount()
  })
})
