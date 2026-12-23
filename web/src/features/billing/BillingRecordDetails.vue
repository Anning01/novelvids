<script setup lang="ts">
import { tr } from '@/i18n'

import { onBeforeUnmount, ref, watch } from 'vue'
import { api } from '@/api'
import AppButton from '@/components/AppButton.vue'
import type { BillingRecord } from '@/types'
import { costSourceLabel, money, recordCost, recordStatus, recordStatusHint, usageLabel } from './recordDisplay'

const props = defineProps<{ recordId: number; novelId: number; showSource: boolean; settlementRevision?: number }>()
const records = ref<BillingRecord[]>([])
const loading = ref(false)
const error = ref('')
const page = ref(1)
const pages = ref(1)
const total = ref(0)
let epoch = 0
async function load(next = 1, background = false) {
  const current = ++epoch
  if (!background) loading.value = true
  error.value = ''
  try {
    const response = await api.billingRecordDetails(props.recordId, { novel_id: props.novelId, page: next, page_size: 20 })
    if (current !== epoch) return
    records.value = response.data.items
    page.value = response.data.pagination.page
    pages.value = response.data.pagination.pages
    total.value = response.data.pagination.total
  } catch (reason) {
    if (current === epoch && !background) error.value = reason instanceof Error ? reason.message : tr('费用明细加载失败')
  } finally {
    if (current === epoch) loading.value = false
  }
}
watch(() => [props.recordId, props.novelId], () => { records.value = []; void load() }, { immediate: true })
watch(() => props.settlementRevision, () => {
  if (!loading.value && records.value.some(record => record.settlement_status === 'pending' || record.settlement_status === 'review')) {
    void load(page.value, true)
  }
})
onBeforeUnmount(() => { epoch += 1 })
</script>

<template>
  <section class="billing-record-details" :aria-label="tr('会话费用明细')" :aria-busy="loading">
    <p>{{ tr('按原始计费记录检查，包含各轮模型调用与摘要消耗。') }}</p>
    <p v-if="loading" role="status">{{ tr('正在读取明细…') }}</p>
    <p v-else-if="error" role="alert">{{ error }} <AppButton size="xs" @click="load(page)">{{ tr('重试') }}</AppButton></p>
    <template v-else>
      <p v-if="records.some(record => record.status === 4)">{{ tr('该会话有部分步骤未完成，不代表所有调用失败。展开记录可查看各次状态和实际用量。') }}</p>
      <table><thead><tr><th>{{ tr('时间') }}</th><th>{{ tr('模型 / 用量') }}</th><th>{{ tr('状态') }}</th><th v-if="showSource">{{ tr('来源') }}</th><th class="is-num">{{ tr('成本') }}</th></tr></thead>
        <tbody><tr v-for="record in records" :key="record.id">
          <td>{{ record.created_at }}</td><td>{{ record.model_name || record.model }}<small>{{ usageLabel(record) }}</small></td>
          <td :title="recordStatusHint(record)" class="detail-status-cell">
            <span>{{ recordStatus(record) }}</span>
            <small v-if="record.error_message" class="detail-sub-error" :title="record.error_message">{{ record.error_message }}</small>
          </td>
          <td v-if="showSource">{{ costSourceLabel(record.cost_source) }}</td>
          <td class="is-num">{{ recordCost(record) }}<small v-if="record.balance_after != null">{{ tr('扣后余额') }} {{ money(Number(record.balance_after), record.currency) }}</small></td>
        </tr></tbody>
      </table>
      <footer><span>{{ tr('共') }} {{ total }} {{ tr('条原始记录') }}</span><div v-if="pages > 1">
        <AppButton size="xs" :disabled="page <= 1" @click="load(page - 1)">{{ tr('上一页明细') }}</AppButton>
        <span>{{ page }} / {{ pages }}</span><AppButton size="xs" :disabled="page >= pages" @click="load(page + 1)">{{ tr('下一页明细') }}</AppButton>
      </div></footer>
    </template>
  </section>
</template>

<style scoped>
.billing-record-details { padding: 12px 20px; color: var(--app-text-secondary); background: var(--app-surface-muted); }
p { margin: 0 0 10px; font-size: 11px; }
table { width: 100%; border-collapse: collapse; font-size: 11px; }
th, td { padding: 7px 10px; text-align: left; border-bottom: 1px solid var(--app-border); white-space: nowrap; }
th { color: var(--app-text-muted); font-weight: 500; }small { display: block; margin-top: 3px; color: var(--app-text-muted); }
.detail-status-cell { max-width: 280px; white-space: normal; }
.detail-sub-error { color: var(--app-danger, #dc2626); overflow-wrap: anywhere; line-height: 1.4; }
:root[data-app-theme='dark'] .detail-sub-error { color: #fca5a5; }
.is-num { text-align: right; font-variant-numeric: tabular-nums; } footer, footer > div { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
footer { margin-top: 8px; font-size: 11px; }
</style>
