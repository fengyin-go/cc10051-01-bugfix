import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  ClaimResponse,
  CompleteResponse,
  EntryRow,
  OverviewResult,
  PageResult,
  ReceiptRow,
  VerifyReport,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---- 记录抽取作业：游标领取回执、断线续办、幂等完成确认 ----

export async function claimExtractInterval(
  id: number,
  rangeFrom?: number,
  rangeTo?: number,
): Promise<ClaimResponse> {
  const response = await request(`/api/record_extract/${id}/claim`, {
    method: 'POST',
    body: JSON.stringify({ range_from: rangeFrom ?? null, range_to: rangeTo ?? null }),
  })
  return await response.json()
}

export async function resumeExtract(id: number): Promise<ClaimResponse> {
  const response = await request(`/api/record_extract/${id}/resume`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  return await response.json()
}

export async function disconnectExtract(
  id: number,
  reason = '提交前连接中断',
): Promise<{ ok: boolean; message: string; pending_ranges: unknown[] }> {
  const response = await request(`/api/record_extract/${id}/disconnect`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
  return await response.json()
}

export async function completeExtract(
  id: number,
  recordCount: number,
  receiptNo?: string,
): Promise<CompleteResponse> {
  const response = await request(`/api/record_extract/${id}/complete`, {
    method: 'POST',
    body: JSON.stringify({ record_count: recordCount, receipt_no: receiptNo ?? null }),
  })
  return await response.json()
}

export async function listReceipts(id: number): Promise<{ items: ReceiptRow[] }> {
  const response = await request(`/api/record_extract/${id}/receipts`)
  if (!response.ok) throw new Error('游标回执读取失败')
  return await response.json()
}

// ---- 同步游标：进度核对与迟到回执处置 ----

export async function verifyCursor(id: number): Promise<VerifyReport> {
  const response = await request(`/api/sync_cursor/${id}/verify`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  if (!response.ok) throw new Error('游标进度核对失败')
  return await response.json()
}

export async function settleCursorReceipt(
  id: number,
  receiptNo: string,
  decision: 'discard' | 'requeue',
): Promise<{ ok: boolean; message: string; receipt: ReceiptRow }> {
  const response = await request(`/api/sync_cursor/${id}/settle`, {
    method: 'POST',
    body: JSON.stringify({ receipt_no: receiptNo, decision }),
  })
  return await response.json()
}
