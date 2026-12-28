<script setup lang="ts">
import { tr } from '@/i18n'

import { computed } from 'vue'
import { BadgePercent } from 'lucide-vue-next'
import { pricingDiscount, pricingDiscountDescription } from '@/shared/modelPricing'
import type { ModelPricing } from '@/types'

const props = withDefaults(defineProps<{
  cost: number
  pricing?: ModelPricing | null
  prefix?: string
  compact?: boolean
  showEstimateState?: boolean
}>(), {
  get prefix() { return tr('约') },
})

// `props.cost` 由 `estimateVideoCost` / `estimateAssetImageCost` 计算，已包含一次 `pricing.discount` 倍率；
// 此处严禁再次乘以 `discount`（避免 1.2x 倍率被平方成 1.44x，或 0.8 折被折上折成 0.64 折）。
const discount = computed(() => pricingDiscount(props.pricing))
const isDiscounted = computed(() => props.cost > 0 && discount.value > 0 && discount.value < 1)
const final = computed(() => props.cost)
const original = computed(() => (isDiscounted.value ? props.cost / discount.value : props.cost))
const description = computed(() => pricingDiscountDescription(props.pricing))
</script>

<template>
  <span v-if="Number.isFinite(cost) && (cost > 0 || (showEstimateState && cost === 0))" class="billing-price-tag" :title="isDiscounted ? `¥${original.toFixed(2)} → ¥${final.toFixed(2)}` : undefined">
    {{ prefix }}
    <s v-if="isDiscounted && !compact" class="billing-price-tag__original">¥{{ original.toFixed(2) }}</s>
    <span class="billing-price-tag__final">¥{{ final.toFixed(2) }}</span>
    <span v-if="isDiscounted" class="billing-price-tag__badge" :title="description || undefined" :aria-label="tr('优惠')"><BadgePercent :size="14" /></span>
  </span>
  <span v-else-if="showEstimateState" class="billing-price-tag">{{ tr('暂未报价') }}</span>
</template>

<style scoped>
.billing-price-tag {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  white-space: nowrap;
}
.billing-price-tag__original {
  color: var(--app-text-muted, #9398a8);
  text-decoration: line-through;
  font-weight: 500;
}
.billing-price-tag__final {
  font-weight: 600;
}
.billing-price-tag__badge {
  display: inline-flex;
  align-items: center;
  align-self: center;
  flex: 0 0 auto;
  color: #ef4444;
}
</style>
