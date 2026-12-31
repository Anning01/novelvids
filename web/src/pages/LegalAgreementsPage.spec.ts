import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import AppButton from '@/components/AppButton.vue'
import LegalAgreementsPage from './LegalAgreementsPage.vue'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'

const MOCK_LEGAL_PAYLOAD = {
  software: {
    site_name: '猫影短剧',
    site_short_name: '猫影',
    site_subtitle: 'NOVEL STUDIO',
    product_type: 'AI 漫剧与短剧全流程创作生产软件',
    capabilities: '故事与剧本改编、角色/场景资产设定、分镜设计、AI 图像生成、AI 配音音效与视频成片合成',
    ip_ownership_summary: '在法律法规规定允许的范围内，用户（制作者）使用 猫影短剧 提交的输入内容及制作生成的全部漫剧、短剧成片的全部知识产权及财产权益均归属于制作者所有。',
    version: '3.9.0',
    site_url: 'https://novelvids.xiazq.com',
    site_logo: '/studio-logo.webp',
    contact_info: '客服 QQ：864399407',
    icp_beian: '',
    updated_at: '2026-12-31',
  },
  documents: [
    {
      id: 'terms',
      title: '用户服务协议',
      public_url: '/api/auth/legal/terms',
      content_md: [
        '# 猫影短剧用户服务协议',
        '',
        '## 1. 导言与适用范围',
        '',
        '1.1 本协议由您（制作者）与猫影短剧运营方订立。',
        '',
        '## 9. 知识产权',
        '',
        '9.1 **软件开源许可与平台知识产权**：猫影短剧（NovelVids）采用 **MIT 开源许可证（MIT License）** 发布。',
        '',
        '9.2 **输入内容与生成内容的权属归属（归制作者所有）**：在法律法规规定允许的范围内，您使用猫影短剧的**输入内容**、**生成内容**及发布的信息内容的全部知识产权及产生的其他财产权益（如有）均归属于您（即实际制作者）所有。',
      ].join('\n'),
    },
    {
      id: 'ip-ownership',
      title: 'AI 生成内容知识产权与权属协议',
      public_url: '/api/auth/legal/ip-ownership',
      content_md: [
        '# 猫影短剧 AI 生成内容知识产权与权属协议',
        '',
        '## 2. 软件与用户创作成果的知识产权归属',
        '',
        '2.2 **制作生成内容权属明文归您（制作者）所有**：全部漫剧、短剧成片著作权归制作者所有。',
      ].join('\n'),
    },
    {
      id: 'privacy',
      title: '隐私政策',
      public_url: '/api/auth/legal/privacy',
      content_md: '# 猫影短剧隐私政策\n\n## 4. 账号与数据申请及联系方式\n\n4.1 您可随时导出或删除创作项目。',
    },
  ],
}

describe('LegalAgreementsPage software identity & creator IP ownership', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it.each(['light', 'dark'] as const)(
    'simultaneously displays AI software product info, creator identity, and highlighted Article 9 IP ownership in %s theme',
    async theme => {
      document.documentElement.dataset.theme = theme
      try {
        const pinia = createPinia()
        setActivePinia(pinia)
        const auth = useAuthStore(pinia)
        auth.$patch({
          enabled: true,
          token: 'tok',
          user: { id: 7, username: 'creator01', nickname: '漫剧导演阿宁', avatar_url: '', is_super_admin: false },
          memberships: [{ team_id: 1, team_name: '星河漫剧工作室', role: 'admin', status: 1, team_status: 1 }],
          activeTeamId: 1,
        })

        vi.spyOn(api, 'publicLegalDocuments').mockResolvedValue({
          code: 0,
          message: 'ok',
          data: MOCK_LEGAL_PAYLOAD,
        })

        const router = createRouter({
          history: createMemoryHistory(),
          routes: [{ path: '/legal', component: LegalAgreementsPage }],
        })
        await router.push('/legal')

        const wrapper = mount(LegalAgreementsPage, {
          attachTo: document.body,
          global: { plugins: [pinia, router], components: { AppButton } },
        })
        await flushPromises()

        // Software product info + creator identity
        expect(wrapper.get('.legal-software-card').text()).toContain('猫影短剧')
        expect(wrapper.get('.legal-software-card').text()).toContain('AI 漫剧与短剧全流程创作生产软件')
        expect(wrapper.get('.legal-software-card').text()).toContain('v3.9.0')
        expect(wrapper.get('.legal-software-card').text()).toContain('漫剧导演阿宁 (@creator01)')
        expect(wrapper.get('.legal-software-card').text()).toContain('星河漫剧工作室')

        // Highlighted Article 9 simultaneously carries software tag + 9.1 / 9.2 clauses without raw ** markdown
        const ipSection = wrapper.get('#ip-ownership.is-ip-highlight')
        expect(ipSection.get('.legal-section__software-tag').text()).toBe('猫影短剧 · AI 漫剧与短剧创作软件 · v3.9.0')
        expect(ipSection.text()).toContain('9. 知识产权')
        expect(wrapper.get('.legal-software-card').text()).toContain('MIT License')
        expect(wrapper.get('.legal-software-card').text()).toContain('MIT 开源许可')
        expect(ipSection.text()).toContain('9.1 软件开源许可与平台知识产权')
        expect(ipSection.text()).toContain('MIT 开源许可证')
        expect(ipSection.text()).toContain('9.2 输入内容与生成内容的权属归属（归制作者所有）')
        expect(ipSection.text()).toContain('归属于您（即实际制作者）所有')
        expect(ipSection.text()).not.toContain('**')

        // Switch to standalone IP ownership tab
        await wrapper.get('[data-test="legal-tab-ip-ownership"]').trigger('click')
        await flushPromises()
        expect(wrapper.get('[data-test="open-standalone-legal"]').attributes('href')).toBe('/api/auth/legal/ip-ownership')
        expect(wrapper.text()).toContain('全部漫剧、短剧成片著作权归制作者所有')

        wrapper.unmount()
      } finally {
        delete document.documentElement.dataset.theme
      }
    },
  )

  it('handles load failure gracefully and recovers on retry', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const spy = vi.spyOn(api, 'publicLegalDocuments')
      .mockRejectedValueOnce(new Error('网络连接中断'))
      .mockResolvedValueOnce({ code: 0, message: 'ok', data: MOCK_LEGAL_PAYLOAD })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/legal', component: LegalAgreementsPage }],
    })
    await router.push('/legal')

    const wrapper = mount(LegalAgreementsPage, {
      global: { plugins: [pinia, router], components: { AppButton } },
    })
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('网络连接中断')
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()

    expect(spy).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('猫影短剧用户服务协议')
    wrapper.unmount()
  })
})
