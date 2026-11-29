import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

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
  extra: Record<string, unknown> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...extra }),
  })
  return await response.json()
}

export type VerificationRecord = {
  id: number
  status: string
  核验状态: string
  回执编号: string
  批次ID: number
  批次编号: string
  票号: string
  入场入口: string
  提交标识: string
  安保单: number | null
  扫码时间: string
  入场时间: string
  发布票额: number
  批次快照: string
  处理说明: string
  撤回时间?: string
}

export type BatchSnapshot = {
  批次ID: number
  批次编号: string
  票种类型: string
  关联场地: string
  入场入口: string
  发布票额: number
  发行数量: number
}

export type BatchVerificationSummary = BatchSnapshot & {
  status: string
  revoked: boolean
  admitted_count: number
  pending_count: number
  revoked_count: number
  blocked_count: number
  remaining: number
  unused_count: number
  verifications: VerificationRecord[]
  revocation: { 撤回时间: string; 撤回原因: string; 撤回结果: string }
}

export type BatchActionDetail = {
  batch: BatchSnapshot | null
  published_quota?: number
  admitted_count?: number
  admitted?: VerificationRecord[]
  settled_pending?: VerificationRecord[]
  unused_count?: number
  unused_ticket_numbers?: string[]
  decision?: string
  idempotent?: boolean
}

export type EntryActionResult = ActionResult & {
  detail?: BatchActionDetail
  receipt?: VerificationRecord | null
  idempotent?: boolean
}

export async function publishBatchQuota(
  ticketId: number,
  gate: string,
  quota?: number,
): Promise<EntryActionResult> {
  const response = await request(`/api/entry/batches/${ticketId}/publish`, {
    method: 'POST',
    body: JSON.stringify({ gate, quota }),
  })
  if (!response.ok) throw new Error('发布票额失败')
  const payload = await response.json()
  return { ok: payload.ok, message: payload.message, detail: payload.batch, ...payload }
}

export async function revokeBatch(
  ticketId: number,
  reason: string,
): Promise<EntryActionResult> {
  const response = await request(`/api/entry/batches/${ticketId}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
  if (!response.ok) throw new Error('撤回批次失败')
  const payload = await response.json()
  return { ok: payload.ok, message: payload.message, detail: payload.batch, ...payload }
}

export async function loadBatchVerification(
  ticketId: number,
): Promise<BatchVerificationSummary> {
  const response = await request(`/api/entry/batches/${ticketId}`)
  if (!response.ok) throw new Error('批次核验记录读取失败')
  return await response.json()
}

export type EntryVerifyPayload = {
  ticket_no: string
  gate: string
  request_id?: string
  security_id?: number
  batch_id?: number
  stage?: 'scan' | 'confirm'
}

export async function verifyEntry(
  payload: EntryVerifyPayload,
): Promise<EntryActionResult> {
  const response = await request('/api/entry/verify', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error('入场核验失败')
  const result = await response.json()
  return { ...result, ok: Boolean(result.ok), message: String(result.message ?? '') }
}

export async function confirmEntry(
  verificationId: number,
): Promise<EntryActionResult> {
  const response = await request(`/api/entry/verifications/${verificationId}/confirm`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  if (!response.ok) throw new Error('确认入场失败')
  const result = await response.json()
  return { ...result, ok: Boolean(result.ok), message: String(result.message ?? '') }
}

export async function loadSecurityVerification(
  securityId: number,
): Promise<{ admitted_count: number; verifications: VerificationRecord[] }> {
  const response = await request(`/api/entry/security/${securityId}`)
  if (!response.ok) throw new Error('入口核验记录读取失败')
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

export async function fetchCrossModuleSnapshot(): Promise<any> {
  const response = await request('/api/_cross/snapshot')
  if (!response.ok) throw new Error('跨模块快照读取失败')
  return await response.json()
}

export async function executeDataFlow(
  flowName: string,
  params: string | null = null,
): Promise<any> {
  const response = await request('/api/_cross/dataflow', {
    method: 'POST',
    body: JSON.stringify({ action: flowName, remark: params || '' }),
  })
  return await response.json()
}
