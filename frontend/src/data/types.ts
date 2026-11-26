/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type ReceiptRow = {
  受理编号: string
  源系统: string
  实体编码: string
  区间起: number
  区间止: number
  领取区间: string
  领取时游标: number
  记录数: number
  回执状态: string
  领取时间: string
  确认时间: string
  未提交原因: string
  游标是否推进: boolean
  确认后游标?: string
  处置建议?: string
  处置说明?: string
  作业id?: number
  作业名称?: string
}

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean | null | object
}

export type ClaimResponse = {
  ok: boolean
  message: string
  receipt_no: string
  receipt: ReceiptRow
  cursor: string
  from: number
  to: number
  entry?: EntryRow
}

export type CompleteResponse = {
  ok: boolean
  message: string
  receipt_no?: string
  write_effective?: boolean
  idempotent_replay?: boolean
  pending_review?: boolean
  records?: number
  cursor?: string
  reason?: string
  receipt?: ReceiptRow
}

export type VerifyReport = {
  ok: boolean
  源系统: string
  实体编码: string
  当前游标值: number
  已确认写入区间: Array<{ 受理编号: string; 区间: string; 作业id: number; 记录数: number }>
  待核对回执: Array<{
    受理编号: string
    区间: string
    作业id: number
    未提交原因: string
    处置建议: string
  }>
  未结束回执: Array<{ 受理编号: string; 区间: string; 作业id: number; 回执状态: string }>
  下一次可领取位置: number
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
