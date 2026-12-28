import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import BillingPriceTag from './BillingPriceTag.vue'
import { estimateVideoCost } from '@/shared/modelPricing'
import type { ModelPricing } from '@/types'

describe('BillingPriceTag + estimateVideoCost', () => {
  const basePricing: ModelPricing = {
    type: 'video',
    currency: 'CNY',
    billing_unit: 'second',
    reference_video_rounding: 'nearest_second',
    prices: { '720p': 0.18, '1080p': 0.36 },
    video_reference_prices: { '720p': 0.18, '1080p': 0.36 },
    input_image: { first_free: 2, price_per_image: 0.2 },
  }

  it('renders exact 1.0x price without double multiplication (15s * 0.18 = ¥2.70)', () => {
    const pricing: ModelPricing = { ...basePricing, discount: 1 }
    const cost = estimateVideoCost(pricing, '720p', 15, false, 0, 2)
    const wrapper = mount(BillingPriceTag, { props: { cost, pricing } })
    expect(wrapper.find('.billing-price-tag__original').exists()).toBe(false)
    expect(wrapper.get('.billing-price-tag__final').text()).toBe('¥2.70')
  })

  it('applies 1.2x markup multiplier ONLY ONCE (15s * 0.18 * 1.2 = ¥3.24, never ¥3.89)', () => {
    const pricing: ModelPricing = { ...basePricing, discount: 1.2 }
    const cost = estimateVideoCost(pricing, '720p', 15, false, 0, 2)
    const wrapper = mount(BillingPriceTag, { props: { cost, pricing } })
    expect(wrapper.find('.billing-price-tag__original').exists()).toBe(false)
    expect(wrapper.get('.billing-price-tag__final').text()).toBe('¥3.24')
  })

  it('includes reference video + excess paid images and applies 1.2x multiplier once', () => {
    const pricing: ModelPricing = { ...basePricing, discount: 1.2 }
    // (15*0.18 + 5*0.18 + (5-2)*0.20) * 1.2 = (2.70 + 0.90 + 0.60) * 1.2 = 5.04
    const cost = estimateVideoCost(pricing, '720P', 15, true, 4.6, 5)
    const wrapper = mount(BillingPriceTag, { props: { cost, pricing } })
    expect(wrapper.get('.billing-price-tag__final').text()).toBe('¥5.04')
  })

  it('displays true undiscounted original price and 0.8x discounted price without squaring discount', () => {
    const pricing: ModelPricing = { ...basePricing, discount: 0.8, discount_description: '限时8折' }
    // 15 * 0.18 = 2.70 -> 0.8x = 2.16
    const cost = estimateVideoCost(pricing, '720p', 15, false, 0, 1)
    const wrapper = mount(BillingPriceTag, { props: { cost, pricing } })
    expect(wrapper.get('.billing-price-tag__original').text()).toBe('¥2.70')
    expect(wrapper.get('.billing-price-tag__final').text()).toBe('¥2.16')
  })
})
