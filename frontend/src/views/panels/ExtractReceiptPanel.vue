<template>
  <div class="receipt-panel" data-testid="extract-receipt-panel">
    <div class="panel-head">
      <strong>游标回执（来源 / 实体 / 实际领取区间）</strong>
      <button class="btn small" type="button" data-testid="refresh-receipts" @click="loadReceipts">
        刷新回执
      </button>
    </div>

    <p v-if="infoMessage" class="panel-info" data-testid="panel-info">{{ infoMessage }}</p>

    <div class="panel-actions">
      <label class="mini-field">
        <span>区间起</span>
        <input v-model="rangeFrom" data-testid="claim-from" type="number" placeholder="留空按已确认游标" />
      </label>
      <label class="mini-field">
        <span>区间止</span>
        <input v-model="rangeTo" data-testid="claim-to" type="number" placeholder="留空按默认批量" />
      </label>
      <button class="btn small primary" type="button" data-testid="claim-interval" @click="onClaim">
        领取区间/启动
      </button>
      <button class="btn small" type="button" data-testid="resume-job" @click="onResume">续办断线区间</button>
      <button class="btn small danger" type="button" data-testid="mark-disconnect" @click="onDisconnect">
        登记断线
      </button>
    </div>

    <div class="panel-actions">
      <label class="mini-field">
        <span>完成确认受理编号</span>
        <select v-model="receiptNo" data-testid="complete-receipt-select">
          <option value="">最新待确认回执</option>
          <option v-for="r in receipts" :key="r.受理编号" :value="r.受理编号">
            {{ r.受理编号 }}（{{ r.领取区间 }} · {{ r.回执状态 }}）
          </option>
        </select>
      </label>
      <label class="mini-field">
        <span>提交记录数</span>
        <input v-model.number="recordCount" data-testid="complete-count" type="number" min="0" />
      </label>
      <button class="btn small primary" type="button" data-testid="complete-extract" @click="onComplete">
        完成确认
      </button>
    </div>

    <table class="receipt-table">
      <thead>
        <tr>
          <th>受理编号</th>
          <th>来源/实体</th>
          <th>领取区间</th>
          <th>领取时游标</th>
          <th>记录数</th>
          <th>回执状态</th>
          <th>游标推进</th>
          <th>未提交原因 / 处置说明</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in receipts" :key="r.受理编号" :data-testid="`receipt-${r.受理编号}`">
          <td>{{ r.受理编号 }}</td>
          <td>{{ r.源系统 }} / {{ r.实体编码 }}</td>
          <td>{{ r.领取区间 }}</td>
          <td>{{ r.领取时游标 }}</td>
          <td>{{ r.记录数 }}</td>
          <td>
            <span class="badge" :class="badgeClass(r.回执状态)">{{ r.回执状态 }}</span>
          </td>
          <td>{{ r.游标是否推进 ? '是' : '否' }}</td>
          <td class="reason-cell">{{ r.未提交原因 || r.处置说明 || '—' }}</td>
        </tr>
        <tr v-if="!receipts.length">
          <td colspan="8" class="empty-state">暂无领取回执，先领取一段抽取区间</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'

import {
  claimExtractInterval,
  completeExtract,
  disconnectExtract,
  listReceipts,
  resumeExtract,
} from '@/api/backend-service'
import type { EntryRow, ReceiptRow } from '@/data/types'

const props = defineProps<{ row: EntryRow }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const receipts = ref<ReceiptRow[]>([])
const rangeFrom = ref<number | null>(null)
const rangeTo = ref<number | null>(null)
const recordCount = ref<number>(4)
const receiptNo = ref('')
const infoMessage = ref('')

function badgeClass(status: string): string {
  if (status === '已确认') return 'badge-ok'
  if (status === '待核对') return 'badge-warn'
  if (status === '已作废') return 'badge-dead'
  if (status === '已断线') return 'badge-dead'
  return 'badge-open'
}

async function loadReceipts() {
  try {
    const payload = await listReceipts(Number(props.row.id))
    receipts.value = payload.items
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '回执读取失败'
  }
}

async function onClaim() {
  infoMessage.value = ''
  try {
    const result = await claimExtractInterval(
      Number(props.row.id),
      rangeFrom.value ?? undefined,
      rangeTo.value ?? undefined,
    )
    infoMessage.value = result.ok
      ? `${result.receipt_no} 已领取 ${result.receipt.领取区间}（${result.receipt.源系统}/${result.receipt.实体编码}）`
      : result.message
    if (result.ok) {
      rangeFrom.value = null
      rangeTo.value = null
      await loadReceipts()
      emit('changed')
    }
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '领取失败'
  }
}

async function onResume() {
  infoMessage.value = ''
  try {
    const result = await resumeExtract(Number(props.row.id))
    infoMessage.value = result.ok
      ? `已找回待补区间并重新领取 ${result.receipt_no}：${result.receipt.领取区间}`
      : result.message
    if (result.ok) {
      await loadReceipts()
      emit('changed')
    }
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '续办失败'
  }
}

async function onDisconnect() {
  infoMessage.value = ''
  try {
    const result = await disconnectExtract(Number(props.row.id))
    infoMessage.value = result.ok
      ? `已登记断线，待补区间 ${result.pending_ranges.length} 段，可续办找回`
      : result.message
    if (result.ok) {
      await loadReceipts()
      emit('changed')
    }
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '断线登记失败'
  }
}

async function onComplete() {
  infoMessage.value = ''
  try {
    const result = await completeExtract(Number(props.row.id), Number(recordCount.value) || 0, receiptNo.value || undefined)
    if (result.idempotent_replay) {
      infoMessage.value = `${result.receipt_no} 已确认过，返回原结果，游标未重复推进（当前 ${result.cursor}）`
    } else if (result.ok) {
      infoMessage.value = `${result.receipt_no} 确认有效，写入生效，游标推进至 ${result.cursor}`
    } else {
      infoMessage.value = `${result.receipt_no} 未通过核对：${result.reason ?? result.message}，游标保持 ${result.cursor}`
    }
    receiptNo.value = ''
    await loadReceipts()
    emit('changed')
  } catch (error) {
    infoMessage.value = error instanceof Error ? error.message : '完成确认失败'
  }
}

watch(() => props.row.id, loadReceipts, { immediate: true })
</script>
