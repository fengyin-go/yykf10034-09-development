<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 安保：入口核验（按票务已发布票额生成回执） -->
    <div v-if="entryDialog" class="modal-backdrop" data-testid="entry-modal">
      <form class="modal" @submit.prevent="submitEntryVerification()">
        <h3>核验入场 · 安保单 {{ entryDialog.securityId }}</h3>
        <p class="page-desc">
          入场入口：{{ entryDialog.gate }}；断线重试请保持提交标识不变，同一票号只记一次入场。
        </p>
        <label class="create-field">
          <span>票号</span>
          <input v-model="entryDialog.ticketNo" data-testid="entry-ticket-no" placeholder="如 BATCH-0010-0001" required />
        </label>
        <label class="create-field">
          <span>提交标识（断线重启用同一个）</span>
          <input v-model="entryDialog.requestId" data-testid="entry-request-id" required />
        </label>
        <label class="create-field">
          <span>入场入口（设备所在入口）</span>
          <input v-model="entryDialog.gate" data-testid="entry-gate" required />
        </label>
        <p v-if="entryResult" class="flow-result" data-testid="entry-result">{{ entryResult }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="entryDialog = null">关闭</button>
          <button
            class="btn"
            type="button"
            data-testid="entry-scan"
            :disabled="entrySubmitting"
            @click="submitEntryVerification('scan')"
          >
            仅扫码（不形成入场）
          </button>
          <button class="btn primary" type="submit" data-testid="entry-confirm" :disabled="entrySubmitting">
            {{ entrySubmitting ? '核验中…' : '确认入场' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 票务：发布已发行票额 -->
    <div v-if="publishDialog" class="modal-backdrop" data-testid="publish-modal">
      <form class="modal" @submit.prevent="submitPublish">
        <h3>发布已发行票额 · 票务单 {{ publishDialog.ticketId }}</h3>
        <p class="page-desc">发行数量 {{ publishDialog.issued }} 张，发布后入口岗才能按票额核验入场。</p>
        <label class="create-field">
          <span>发布票额</span>
          <input v-model="publishDialog.quota" data-testid="publish-quota" type="number" min="1" :max="publishDialog.issued" required />
        </label>
        <label class="create-field">
          <span>入场入口</span>
          <input v-model="publishDialog.gate" data-testid="publish-gate" placeholder="东门" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="publishDialog = null">取消</button>
          <button class="btn primary" type="submit" data-testid="publish-submit" :disabled="entrySubmitting">
            {{ entrySubmitting ? '发布中…' : '发布票额' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 票务：撤回批次并读取实际核验 -->
    <div v-if="revokeDialog" class="modal-backdrop" data-testid="revoke-modal">
      <form class="modal" @submit.prevent="submitRevoke">
        <h3>撤回批次 · 票务单 {{ revokeDialog.ticketId }}</h3>
        <p class="page-desc">撤回会读取实际核验：已入场回执保留，扫码未完成和未使用的票作废。</p>
        <label class="create-field">
          <span>撤回原因</span>
          <input v-model="revokeDialog.reason" data-testid="revoke-reason" required />
        </label>
        <p v-if="entryResult" class="flow-result" data-testid="revoke-result">{{ entryResult }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="revokeDialog = null">取消</button>
          <button class="btn primary" type="submit" data-testid="revoke-submit" :disabled="entrySubmitting">
            {{ entrySubmitting ? '撤回中…' : '确认撤回' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 票务 / 安保：批次核验追溯。换岗后按批次回看已入场那一票 -->
    <details v-if="batchTrace" class="cross-panel" data-testid="batch-trace" open>
      <summary>
        批次 {{ batchTrace.批次编号 }} 核验追溯（已入场 {{ batchTrace.admitted_count }} / 发布 {{ batchTrace.发布票额 }}，
        未使用 {{ batchTrace.unused_count }}）
      </summary>
      <p v-if="batchTrace.revocation.撤回结果" class="flow-result">
        {{ batchTrace.revocation.撤回结果 }}
      </p>
      <table class="data-table">
        <thead>
          <tr>
            <th>状态</th><th>票号</th><th>入口</th><th>回执编号</th><th>入场时间</th><th>处理说明</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="record in batchTrace.verifications" :key="record.id" :data-testid="`trace-${record.票号}`">
            <td>{{ record.核验状态 }}</td>
            <td>{{ record.票号 }}</td>
            <td>{{ record.入场入口 }}</td>
            <td>{{ record.回执编号 || '—' }}</td>
            <td>{{ record.入场时间 || '—' }}</td>
            <td>{{ record.处理说明 || '—' }}</td>
          </tr>
          <tr v-if="!batchTrace.verifications.length">
            <td colspan="6" class="empty-state">该批次还没有核验记录</td>
          </tr>
        </tbody>
      </table>
    </details>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <!-- 跨模块联动面板 -->
    <details v-if="crossLinks.length > 0" class="cross-panel" data-testid="cross-panel" open>
      <summary>跨模块联动状态（{{ crossLinks.length }} 条关联）</summary>
      <div class="cross-grid">
        <article
          v-for="link in crossLinks"
          :key="`${link.from}-${link.to}`"
          class="cross-card"
        >
          <h4>{{ link.from }} → {{ link.to }}</h4>
          <p>{{ link.description }}</p>
          <span class="cross-count">关联数：{{ link.count }}</span>
        </article>
      </div>
    </details>

    <!-- 数据流面板 -->
    <details v-if="crossModules && Object.keys(crossModules).length > 0" class="cross-panel" data-testid="dataflow-panel">
      <summary>数据流编排</summary>
      <div class="flow-bar">
        <button
          v-for="flow in availableFlows"
          :key="flow.name"
          class="btn flow-btn"
          type="button"
          @click="runDataFlow(flow.name)"
          :disabled="executingFlow === flow.name"
        >
          {{ executingFlow === flow.name ? '执行中…' : flow.desc }}
        </button>
      </div>
      <p v-if="flowResult" class="flow-result">{{ flowResult }}</p>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  fetchCrossModuleSnapshot,
  executeDataFlow,
  loadBatchVerification,
  loadSecurityVerification,
  publishBatchQuota,
  revokeBatch,
  verifyEntry,
} from '@/api/backend-service'
import type { BatchVerificationSummary, VerificationRecord } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''

  // 票务：发布已发行票额
  if (meta.batchRevoke && action === '发布票额') {
    const issued = Number(row['发行数量'] ?? 0)
    publishDialog.value = {
      ticketId: Number(row.id),
      issued,
      quota: String(issued || 1),
      gate: String(row['入场入口'] ?? '东门'),
    }
    entryResult.value = ''
    return
  }
  // 票务：撤回批次（撤回时读取实际核验）
  if (meta.batchRevoke && action === '撤回批次') {
    revokeDialog.value = { ticketId: Number(row.id), reason: '票务撤回批次' }
    entryResult.value = ''
    return
  }
  // 安保：按已发布票额核验入场
  if (meta.entryVerification && action === '核验入场') {
    entryDialog.value = {
      securityId: Number(row.id),
      ticketNo: '',
      requestId: `entry-${row.id}-${Date.now()}`,
      gate: String(row['入场入口'] ?? '东门'),
    }
    entryResult.value = ''
    return
  }

  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

// ── 入口核验回执：票额发布、入场核验、批次撤回与追溯 ──
const entryDialog = ref<{
  securityId: number
  ticketNo: string
  requestId: string
  gate: string
} | null>(null)
const publishDialog = ref<{
  ticketId: number
  issued: number
  quota: string
  gate: string
} | null>(null)
const revokeDialog = ref<{ ticketId: number; reason: string } | null>(null)
const entrySubmitting = ref(false)
const entryResult = ref('')
const batchTrace = ref<BatchVerificationSummary | null>(null)

async function submitEntryVerification(stage: 'scan' | 'confirm' = 'confirm') {
  if (!entryDialog.value || entrySubmitting.value) return
  entrySubmitting.value = true
  entryResult.value = ''
  try {
    const result = await verifyEntry({
      ticket_no: entryDialog.value.ticketNo.trim(),
      gate: entryDialog.value.gate.trim(),
      request_id: entryDialog.value.requestId.trim(),
      security_id: entryDialog.value.securityId,
      stage,
    })
    entryResult.value = result.message
    await reload()
    await loadSecurityTrace(entryDialog.value.securityId)
  } catch (error) {
    entryResult.value = error instanceof Error ? error.message : '入场核验失败'
  } finally {
    entrySubmitting.value = false
  }
}

async function submitPublish() {
  if (!publishDialog.value || entrySubmitting.value) return
  entrySubmitting.value = true
  entryResult.value = ''
  try {
    const quota = Number(publishDialog.value.quota)
    const result = await publishBatchQuota(
      publishDialog.value.ticketId,
      publishDialog.value.gate.trim(),
      Number.isFinite(quota) && quota > 0 ? quota : undefined,
    )
    entryResult.value = result.message
    publishDialog.value = null
    await reload()
  } catch (error) {
    entryResult.value = error instanceof Error ? error.message : '发布票额失败'
  } finally {
    entrySubmitting.value = false
  }
}

async function submitRevoke() {
  if (!revokeDialog.value || entrySubmitting.value) return
  entrySubmitting.value = true
  entryResult.value = ''
  try {
    const ticketId = revokeDialog.value.ticketId
    const result = await revokeBatch(ticketId, revokeDialog.value.reason.trim())
    entryResult.value = result.message
    revokeDialog.value = null
    await reload()
    await loadBatchTrace(ticketId)
  } catch (error) {
    entryResult.value = error instanceof Error ? error.message : '撤回批次失败'
  } finally {
    entrySubmitting.value = false
  }
}

async function loadBatchTrace(ticketId: number) {
  try {
    batchTrace.value = await loadBatchVerification(ticketId)
  } catch {
    batchTrace.value = null
  }
}

async function loadSecurityTrace(securityId: number) {
  try {
    const summary = await loadSecurityVerification(securityId)
    const admitted = summary.verifications.filter(
      (record: VerificationRecord) => record.核验状态 === '已入场' && record.批次ID,
    )
    if (admitted.length) {
      await loadBatchTrace(admitted[0].批次ID)
    }
  } catch {
    // 追溯面板加载失败不影响核验主流程
  }
}

/** 安保视角换岗后重新打开：自动带出本岗最近一张回执所属批次。 */
async function loadDefaultTrace() {
  if (meta.entryVerification && rows.value.length) {
    const security = rows.value.find((row) => Number(row['入场核验数量'] ?? 0) > 0)
    if (security) await loadSecurityTrace(Number(security.id))
    return
  }
  if (meta.batchRevoke && rows.value.length) {
    const ticket = rows.value.find(
      (row) => row.status === '已撤回' || Number(row['已入场数量'] ?? 0) > 0,
    )
    if (ticket) await loadBatchTrace(Number(ticket.id))
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    if ((meta.entryVerification || meta.batchRevoke) && !batchTrace.value) {
      await loadDefaultTrace()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)

// ── 跨模块联动状态 ──
const crossLinks = ref<Array<{ from: string; to: string; description: string; count: number }>>([])
const crossModules = ref<Record<string, { total: number; abnormal: number }>>({})
const executingFlow = ref<string | null>(null)
const flowResult = ref('')
const availableFlows = [
  { name: 'score_to_ranking_sync', desc: '成绩排名同步' },
  { name: 'handle_protest_full', desc: '申诉处理流程' },
  { name: 'team_registration', desc: '队伍注册流程' },
  { name: 'venue_booking_check', desc: '场地冲突检测' },
  { name: 'doping_investigation', desc: '兴奋剂调查' },
  { name: 'match_day_orchestration', desc: '比赛日编排' },
  { name: 'tournament_closeout', desc: '赛事闭幕归档' },
]

async function loadCrossModule() {
  try {
    const snapshot = await fetchCrossModuleSnapshot()
    crossModules.value = snapshot.modules || {}
    crossLinks.value = snapshot.links || []
  } catch {
    // 跨模块数据加载失败不影响主流程
  }
}

async function runDataFlow(flowName: string) {
  executingFlow.value = flowName
  flowResult.value = ''
  try {
    const result = await executeDataFlow(flowName)
    flowResult.value = `数据流「${flowName}」执行完成：${JSON.stringify(result.result?.summary || result.result)}`
    await reload()
    await loadCrossModule()
  } catch (err) {
    flowResult.value = `执行失败：${err instanceof Error ? err.message : '未知错误'}`
  } finally {
    executingFlow.value = null
  }
}

// 加载跨模块联动数据
loadCrossModule()
</script>
