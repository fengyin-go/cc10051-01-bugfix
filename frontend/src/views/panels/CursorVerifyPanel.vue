<template>
  <div class="receipt-panel" data-testid="cursor-verify-panel">
    <div class="panel-head">
      <strong>同步游标进度核对（按回执确认实际写入区间）</strong>
      <button class="btn small primary" type="button" data-testid="run-verify" @click="onVerify">
        核对进度
      </button>
    </div>

    <p v-if="infoMessage" class="panel-info" data-testid="verify-info">{{ infoMessage }}</p>

    <template v-if="report">
      <div class="verify-summary">
        <span class="stat-chip">
          当前水位：<strong>{{ report.当前游标值 }}</strong>
        </span>
        <span class="stat-chip">
          下一次可领取位置：<strong data-testid="next-claim-at">{{ report.下一次可领取位置 }}</strong>
        </span>
        <span class="stat-chip">
          已确认写入：{{ report.已确认写入区间.length }} 份 · 待核对：{{ report.待核对回执.length }} 份 ·
          未结束：{{ report.未结束回执.length }} 份
        </span>
      </div>

      <h4 class="panel-subhead">已确认写入区间（有效写入）</h4>
      <table class="receipt-table">
        <thead>
          <tr>
            <th>受理编号</th>
            <th>区间</th>
            <th>来源作业</th>
            <th>记录数</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in report.已确认写入区间" :key="item.受理编号" data-testid="confirmed-row">
            <td>{{ item.受理编号 }}</td>
            <td>{{ item.区间 }}</td>
            <td>#{{ item.作业id }}</td>
            <td>{{ item.记录数 }}</td>
          </tr>
          <tr v-if="!report.已确认写入区间.length">
            <td colspan="4" class="empty-state">暂无已确认写入</td>
          </tr>
        </tbody>
      </table>

      <h4 class="panel-subhead">待核对回执（迟到/不合格结果，记录未提交原因）</h4>
      <table class="receipt-table">
        <thead>
          <tr>
            <th>受理编号</th>
            <th>区间</th>
            <th>来源作业</th>
            <th>未提交原因</th>
            <th>处置建议</th>
            <th>处置</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in report.待核对回执" :key="item.受理编号" data-testid="pending-review-row">
            <td>{{ item.受理编号 }}</td>
            <td>{{ item.区间 }}</td>
            <td>#{{ item.作业id }}</td>
            <td class="reason-cell">{{ item.未提交原因 }}</td>
            <td>{{ item.处置建议 }}</td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :data-testid="`settle-discard-${item.受理编号}`"
                @click="onSettle(item.受理编号, 'discard')"
              >
                作废
              </button>
              <button
                class="link"
                type="button"
                :data-testid="`settle-requeue-${item.受理编号}`"
                @click="onSettle(item.受理编号, 'requeue')"
              >
                退回重领
              </button>
            </td>
          </tr>
          <tr v-if="!report.待核对回执.length">
            <td colspan="6" class="empty-state">没有待核对的迟到结果</td>
          </tr>
        </tbody>
      </table>

      <h4 class="panel-subhead">未结束回执（断线待补区间）</h4>
      <table class="receipt-table">
        <thead>
          <tr>
            <th>受理编号</th>
            <th>区间</th>
            <th>来源作业</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in report.未结束回执" :key="item.受理编号">
            <td>{{ item.受理编号 }}</td>
            <td>{{ item.区间 }}</td>
            <td>#{{ item.作业id }}</td>
            <td>{{ item.回执状态 }}</td>
          </tr>
          <tr v-if="!report.未结束回执.length">
            <td colspan="4" class="empty-state">暂无断线待补区间</td>
          </tr>
        </tbody>
      </table>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'

import { settleCursorReceipt, verifyCursor } from '@/api/backend-service'
import type { EntryRow, VerifyReport } from '@/data/types'

const props = defineProps<{ row: EntryRow }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const report = ref<VerifyReport | null>(null)
const infoMessage = ref('')

async function onVerify() {
  infoMessage.value = ''
  try {
    report.value = await verifyCursor(Number(props.row.id))
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '进度核对失败'
  }
}

async function onSettle(receiptNo: string, decision: 'discard' | 'requeue') {
  infoMessage.value = ''
  try {
    const result = await settleCursorReceipt(Number(props.row.id), receiptNo, decision)
    infoMessage.value = result.ok
      ? `${receiptNo} 已${decision === 'discard' ? '作废' : '退回作业重新领取'}，游标未重复推进`
      : result.message
    if (result.ok) {
      await onVerify()
      emit('changed')
    }
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '回执处置失败'
  }
}

watch(() => props.row.id, () => {
  report.value = null
  infoMessage.value = ''
})
</script>
