<template>
  <div class="agent-page">
    <section class="page-header">
      <div>
        <h2>会议 Agent</h2>
      </div>
      <el-button :disabled="confirmationLoading" @click="newConversation">新建会话</el-button>
    </section>

    <el-card v-if="messages.length" shadow="never" class="query-card conversation">
      <template #header>最近会话消息</template>
      <div v-for="message in messages" :key="message.id" class="message">
        <strong>{{ message.role === 'user' ? '你' : 'Agent' }}</strong>
        <p>{{ message.text }}</p>
        <template v-for="(citation, index) in message.citations || []" :key="index">
          <el-button v-if="citation.document_id || citation.meeting_id" link type="primary"
            @click="sourceDrawer?.open(citation)">查看原文 {{ citation.citation_id || `[${index + 1}]` }}</el-button>
        </template>
        <router-link v-if="message.runId" target="_blank" rel="noopener noreferrer" :to="{ path: '/tool-audits', query: { run: message.runId } }">工具审计</router-link>
        <el-button v-if="message.canGiveFeedback && message.question" link
          :loading="sendingFeedback === message.runId" :disabled="Boolean(sendingFeedback) || feedbackSentFor.has(message.runId)"
          @click="sendHistoryFeedback(message)">{{ feedbackSentFor.has(message.runId) ? '已提交反馈' : '反馈此回答' }}</el-button>
      </div>
    </el-card>

    <el-card shadow="never" class="query-card">
      <div class="mode-options">
        <el-radio-group v-model="mode" :disabled="running || confirmationLoading">
          <el-radio-button label="single">会话查询</el-radio-button>
          <el-radio-button label="batch">批量查询</el-radio-button>
        </el-radio-group>
      </div>
      <el-input
        v-model="question"
        type="textarea"
        :rows="4"
        :maxlength="mode === 'batch' ? 40000 : 2000"
        show-word-limit
        :placeholder="mode === 'batch' ? '每行输入一个问题，最多 20 个' : '例如：总结这次会议的决定'"
        @keydown.ctrl.enter.prevent="runQuery"
      />

      <div class="query-options">
        <AgentScopeSelect v-model="meetingId" :disabled="running" :fetch-page="fetchMeetingOptions" :fetch-item="fetchMeetingOption" item-label="会议" placeholder="限定会议（可选）" class="scope-select" />
        <AgentScopeSelect
          v-if="mode === 'single'"
          v-model="profileMeetingIds"
          :disabled="running"
          multiple
          :multiple-limit="5"
          :fetch-page="fetchMeetingOptions"
          :fetch-item="fetchMeetingOption"
          item-label="会议"
          placeholder="跨会议项目画像（可选）"
          class="scope-select"
        />
        <AgentScopeSelect
          v-model="documentIds"
          :disabled="running"
          multiple
          :fetch-page="documentPage"
          :fetch-item="documentItem"
          item-label="文档"
          placeholder="限定文档（可选）"
          class="document-select"
        />
        <el-switch
          v-if="mode === 'single' && canWrite"
          v-model="writeAuthorization"
          :disabled="running || confirmationLoading"
          active-text="本次请求授权可撤销的中风险写操作"
        />
        <div class="actions">
          <el-button v-if="running" @click="stopQuery">停止</el-button>
          <el-button type="primary" :loading="running" :disabled="confirmationLoading" @click="runQuery">
            执行
          </el-button>
        </div>
      </div>
      <p v-if="running" role="status">{{ runningStatus }}</p>
    </el-card>

    <el-alert
      v-if="errorMessage"
      :title="errorMessage"
      type="error"
      show-icon
      :closable="false"
      class="block"
    />

    <el-card v-if="pendingActions.length" shadow="never" class="block confirmation-card">
      <template #header>
        <div class="card-title">
          <span>高风险操作等待确认</span>
          <el-tag type="warning">{{ pendingActions.length }} 项</el-tag>
        </div>
      </template>
      <div v-for="pending in pendingActions" :key="pending.request_id" class="confirmation-item">
        <p>{{ pending.title || pending.message || pending.tool_name || '工具操作' }}</p>
        <p v-if="pending.title && pending.message">{{ pending.message }}</p>
        <pre v-if="pending.details || pending.parameters">{{ pretty(pending.details || pending.parameters) }}</pre>
        <div class="confirmation-actions">
          <el-button :disabled="running || confirmationLoading" @click="respondConfirmation(pending, 'rejected')">
            拒绝
          </el-button>
          <el-button v-if="canWrite" type="danger" :disabled="running || confirmationLoading" @click="respondConfirmation(pending, 'approved')">
            {{ pending.run_status === 'failed' ? '重试执行' : '确认执行' }}
          </el-button>
        </div>
      </div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>
        <div class="card-title">
          <span>确认历史</span>
          <el-button :loading="confirmationsRefreshing" @click="loadConfirmations">刷新确认列表</el-button>
        </div>
      </template>
      <el-table :data="confirmationHistory" empty-text="暂无确认记录" size="small">
        <el-table-column prop="request_id" label="确认编号" min-width="180" />
        <el-table-column prop="message" label="操作" min-width="220" />
        <el-table-column prop="status" label="确认状态" min-width="100" />
        <el-table-column prop="run_status" label="执行状态" min-width="100" />
        <el-table-column prop="timestamp" label="请求时间" min-width="170" />
        <el-table-column label="审计" width="100">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'approved' && row.details?.agent_run_id && row.details?.idempotency_key"
              link
              type="primary"
              @click="openConfirmationAudit(row)"
            >查看审计</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="historyAuditOpen" title="确认执行审计" width="min(640px, 90vw)">
      <p>确认编号 {{ historyAuditSelection?.request_id }}</p>
      <router-link v-if="historyAuditSelection?.details?.agent_run_id" target="_blank" rel="noopener noreferrer" :to="{ path: '/tool-audits', query: { run: historyAuditSelection.details.agent_run_id } }">
        查询整次运行的审计
      </router-link>
      <p v-if="historyAuditLoading" role="status">正在加载审计</p>
      <p v-else-if="historyAuditError" role="alert">{{ historyAuditError }}</p>
      <el-descriptions v-else-if="historyAudit" :column="1" border>
        <el-descriptions-item label="审计编号">{{ historyAudit.id }}</el-descriptions-item>
        <el-descriptions-item label="工具">{{ historyAudit.tool_name }}</el-descriptions-item>
        <el-descriptions-item label="执行状态">{{ historyAudit.status }}</el-descriptions-item>
        <el-descriptions-item label="确认状态">{{ historyAudit.confirmation_status }}</el-descriptions-item>
        <el-descriptions-item label="风险">{{ historyAudit.risk_level }}</el-descriptions-item>
        <el-descriptions-item v-if="historyAudit.error_category" label="错误类别">{{ historyAudit.error_category }}</el-descriptions-item>
        <el-descriptions-item label="开始时间">{{ historyAudit.created_at }}</el-descriptions-item>
        <el-descriptions-item label="完成时间">{{ historyAudit.completed_at || '—' }}</el-descriptions-item>
      </el-descriptions>
      <el-empty v-else description="暂无该确认对应的工具执行审计" />
    </el-dialog>

    <el-card v-if="batchResults.length" shadow="never" class="block">
      <template #header>批量查询结果</template>
      <div v-for="(item, index) in batchResults" :key="index" class="batch-item">
        <h3>{{ item.question }}</h3>
        <el-tag :type="item.success ? 'success' : 'danger'">{{ item.success ? '成功' : '失败' }}</el-tag>
        <el-tag v-if="item.task_type">{{ item.task_type }}</el-tag>
        <el-tag v-if="item.confirmation_status">{{ item.confirmation_status }}</el-tag>
        <div class="answer">{{ item.answer || item.error || '暂无回答' }}</div>
        <el-button
          v-if="canGiveFeedback(item, item.question)"
          :disabled="Boolean(sendingFeedback) || feedbackSentFor.has(item.budget_ledger.run_id)"
          :loading="sendingFeedback === item.budget_ledger.run_id"
          @click="sendFeedback(item, item.question)"
        >{{ feedbackSentFor.has(item.budget_ledger.run_id) ? '已提交反馈' : '反馈此回答' }}</el-button>
        <template v-for="(citation, citationIndex) in item.citations || []" :key="citationIndex">
          <el-button v-if="citation.document_id || citation.meeting_id" link type="primary" @click="sourceDrawer?.open(citation)">
            查看原文 {{ citation.citation_id || `[${citationIndex + 1}]` }}
          </el-button>
        </template>
      </div>
    </el-card>

    <el-card v-if="result" shadow="never" class="block">
      <template #header>
        <div class="card-title">
          <span>执行结果</span>
          <div class="tags">
            <el-tag>{{ result.task_type || 'qa' }}</el-tag>
            <el-tag v-if="result.workflow_type" type="success">{{ result.workflow_type }}</el-tag>
            <el-tag v-if="result.confirmation_status" type="info">
              {{ result.confirmation_status }}
            </el-tag>
          </div>
        </div>
      </template>

      <el-tabs v-model="activeTab">
        <el-tab-pane label="回答与证据" name="answer">
          <div v-if="result.answer" class="answer">{{ result.answer }}</div>
          <el-button v-if="canGiveFeedback(result, resultQuestion)" :loading="sendingFeedback === auditRunId"
            :disabled="Boolean(sendingFeedback) || feedbackSentFor.has(auditRunId)" @click="sendFeedback(result, resultQuestion)">
            {{ feedbackSentFor.has(auditRunId) ? '已提交反馈' : '反馈此回答' }}
          </el-button>
          <p v-if="result.error" role="alert">{{ result.error }}</p>

          <template v-if="hasStructuredOutput">
            <h3>结构化结果</h3>
            <pre>{{ pretty(structuredOutput) }}</pre>
          </template>

          <template v-if="result.citations?.length">
            <h3>引用</h3>
            <el-table :data="result.citations" size="small" border>
              <el-table-column prop="citation_id" label="引用" width="100" />
              <el-table-column prop="document_id" label="文档" width="90" />
              <el-table-column prop="speaker_name" label="说话人" width="110" />
              <el-table-column prop="text_excerpt" label="证据片段" min-width="320" />
              <el-table-column label="排序分" width="105">
                <template #default="{ row }">{{ formatScore(row.similarity) }}</template>
              </el-table-column>
              <el-table-column label="来源" width="100">
                <template #default="{ row }">
                  <el-button v-if="row.document_id || row.meeting_id" link type="primary" @click="sourceDrawer?.open(row)">查看原文</el-button>
                </template>
              </el-table-column>
            </el-table>
          </template>

          <el-empty v-if="!result.answer && !hasStructuredOutput" description="没有可展示的业务输出" />
        </el-tab-pane>

        <el-tab-pane label="策略与校验" name="policy">
          <el-descriptions :column="1" border>
            <el-descriptions-item label="路由原因">{{ result.route_reason || '-' }}</el-descriptions-item>
            <el-descriptions-item label="检索候选平均分">{{ formatScore(result.retrieval_confidence) }}</el-descriptions-item>
            <el-descriptions-item label="风险等级">{{ result.risk_level || '-' }}</el-descriptions-item>
            <el-descriptions-item label="需要确认">{{ result.requires_confirmation ? '是' : '否' }}</el-descriptions-item>
            <el-descriptions-item label="执行耗时">{{ formatLatency(result.latency_ms) }}</el-descriptions-item>
          </el-descriptions>
          <h3>策略结果</h3>
          <pre>{{ pretty(result.policy_results || []) }}</pre>
          <h3>校验错误</h3>
          <pre>{{ pretty(result.validation_errors || []) }}</pre>
        </el-tab-pane>

        <el-tab-pane label="真实事件" name="events">
          <el-alert
            title="后端执行事件"
            type="info"
            show-icon
            :closable="false"
          />
          <el-timeline class="event-list">
            <el-timeline-item
              v-for="(event, index) in events"
              :key="`${event.type}-${index}`"
              :timestamp="event.time"
            >
              <div>
                <strong>{{ event.title || event.type }}</strong>
                <span class="event-message">{{ event.message }}</span>
              </div>
              <div v-if="event.subtext" style="margin-top:4px;font-size:12px;color:#606266">
                {{ event.subtext }}
              </div>
            </el-timeline-item>
          </el-timeline>
          <el-empty v-if="events.length === 0" description="尚无事件" />
        </el-tab-pane>

        <el-tab-pane label="工具审计" name="audits">
          <el-button v-if="auditRunId" :loading="auditsLoading" @click="loadAudits">刷新审计</el-button>
          <router-link v-if="auditRunId" target="_blank" rel="noopener noreferrer" :to="{ path: '/tool-audits', query: { run: auditRunId } }">打开审计记录</router-link>
          <p v-if="auditError" role="alert">{{ auditError }}</p>
          <el-table :data="audits" :empty-text="result?.workflow_type === 'simple_qa' ? '本轮使用检索和模型问答，暂无工具审计记录' : '暂无工具审计记录'" size="small">
            <el-table-column prop="tool_name" label="工具" min-width="130" />
            <el-table-column prop="operation_type" label="操作类型" min-width="105" />
            <el-table-column prop="status" label="执行状态" min-width="100" />
            <el-table-column prop="risk_level" label="风险" min-width="90" />
            <el-table-column prop="confirmation_status" label="确认状态" min-width="100" />
            <el-table-column prop="error_category" label="错误类别" min-width="110" />
            <el-table-column prop="created_at" label="开始时间" min-width="170" />
            <el-table-column prop="completed_at" label="完成时间" min-width="170" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>
    <CitationSourceDrawer ref="sourceDrawer" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { agentApi } from '@/api/agents'
import { documentApi } from '@/api/documents'
import { submitFeedback } from '@/api/feedback'
import { fetchMeetingOption, fetchMeetingOptions } from '@/api/meetings'
import { useUserStore } from '@/stores/user'
import CitationSourceDrawer from '@/components/CitationSourceDrawer.vue'
import AgentScopeSelect from '@/components/AgentScopeSelect.vue'
import { clearAgentConversation, conversationAnswerDetails, readAgentConversation, saveAgentConversation } from '@/stores/agentConversation'

const route = useRoute()
const user = useUserStore()
const canWrite = computed(() => ['admin', 'user'].includes(user.userInfo?.role))
const question = ref('')
const mode = ref('single')
const meetingId = ref()
const profileMeetingIds = ref([])
const documentIds = ref([])
const writeAuthorization = ref(false)
const running = ref(false)
const confirmationLoading = ref(false)
const errorMessage = ref('')
const result = ref(null)
const resultQuestion = ref('')
const sendingFeedback = ref(null)
const feedbackSentFor = ref(new Set())
const events = ref([])
const activeTab = ref('answer')
const messages = ref([])
const pendingRequests = ref([])
const confirmationHistory = ref([])
const confirmationsRefreshing = ref(false)
const batchResults = ref([])
const audits = ref([])
const sourceDrawer = ref(null)
const auditsLoading = ref(false)
const auditError = ref('')
const auditRunId = computed(() => result.value?.budget_ledger?.run_id)
function canGiveFeedback(output, question) {
  return Boolean(output?.budget_ledger?.run_id && question && output.answer?.trim() &&
    output.success !== false && output.confirmation_status !== 'pending')
}
const historyAuditOpen = ref(false)
const historyAuditSelection = ref(null)
const historyAudit = ref(null)
const historyAuditError = ref('')
const historyAuditLoading = ref(false)
let controller
let nextMessageId = 0
let auditRequest = 0
let historyAuditRequest = 0
let confirmationRequest = 0
const runningStatus = computed(() => {
  if (mode.value === 'batch') return '正在处理批量查询…'
  return events.value.at(-1)?.message || '正在执行会话查询…'
})
const generateId = () =>
  (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function')
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
const savedConversation = readAgentConversation(user.userInfo?.id)
let savedScope = savedConversation ? {
  meetingId: savedConversation.meetingId,
  profileMeetingIds: savedConversation.profileMeetingIds,
  documentIds: savedConversation.documentIds,
} : {}
let sessionId = savedConversation?.sessionId || generateId()
const conversationId = ref(savedConversation?.conversationId || generateId())
if (savedConversation) {
  messages.value = savedConversation.messages
  feedbackSentFor.value = new Set(messages.value.filter(message => message.feedbackSent).map(message => message.runId))
  nextMessageId = messages.value.at(-1)?.id || 0
  profileMeetingIds.value = savedConversation.profileMeetingIds
  documentIds.value = savedConversation.documentIds
}

function saveConversationView() {
  saveAgentConversation(user.userInfo?.id, {
    sessionId,
    conversationId: conversationId.value,
    messages: messages.value.map(message => ({
      ...message,
      text: message.text.slice(0, 30000),
      feedbackSent: Boolean(message.runId && feedbackSentFor.value.has(message.runId)),
    })),
    ...savedScope,
  })
}

const currentConfirmationId = computed(() => {
  const action = result.value?.pending_action
  return action?.confirmation_request_id || action?.request_id
})
const pendingActions = computed(() => {
  const pending = [...pendingRequests.value]
  const current = result.value?.pending_action
  const requestId = currentConfirmationId.value
  if (result.value?.confirmation_status === 'pending' && requestId &&
      !pending.some((item) => item.request_id === requestId) &&
      !confirmationHistory.value.some((item) => item.request_id === requestId)) {
    pending.unshift({ request_id: requestId, title: current.tool_name, details: current })
  }
  return pending
})

const structuredOutput = computed(() => ({
  minutes: result.value?.minutes || null,
  todos: result.value?.todos || null,
  controversies: result.value?.controversies || null,
}))

const hasStructuredOutput = computed(() => Object.values(structuredOutput.value).some(Boolean))

function pretty(value) {
  return JSON.stringify(value, null, 2)
}

function formatScore(value) {
  return typeof value === 'number' ? value.toFixed(3) : '-'
}

function formatLatency(value) {
  return typeof value === 'number' ? `${value.toFixed(1)} ms` : '-'
}

function summarizeEvent(type, data) {
  if (type === 'error' && data?.stage) {
    const stages = { checkpoint: '保存恢复快照', model: '模型调用', retrieval: '检索', execution: '执行' }
    const details = [
      data.actual_bytes && data.max_bytes ? `${data.actual_bytes} / ${data.max_bytes} 字节` : '',
      data.request_id ? `请求 ID ${data.request_id}` : '',
      data.trace_id ? `Trace ID ${data.trace_id}` : '',
    ].filter(Boolean)
    return { title: stages[data.stage] || '执行失败', message: data.message, subtext: details.join(' · ') }
  }
  if (typeof data === 'string') return { title: type, message: data, subtext: '' }
  if (type === 'progress' && data) {
    const stepPrefix = data.step ? `Step ${data.step}` : 'progress'
    const nodeTag = data.agent_id || data.phase || ''
    const title = nodeTag ? `${stepPrefix} · ${nodeTag}` : stepPrefix
    const message = data.detail || data.message || data.phase || ''
    const extras = []
    if (data.action) extras.push(`动作: ${data.action}`)
    if (data.observation) extras.push(`结果: ${data.observation}`)
    return { title, message, subtext: extras.join(' | ') }
  }
  return {
    title: type,
    message: data?.message || data?.phase || data?.status || data?.question || type,
    subtext: '',
  }
}

function recordEvent(type, data) {
  const { title, message, subtext } = summarizeEvent(type, data)
  events.value.push({
    type,
    title,
    message,
    subtext,
    time: new Date().toLocaleTimeString(),
  })
}

function handleEvent(event, submittedQuestion) {
  if (!event?.type) return
  if (event.type === 'final') {
    result.value = event.data || null
    resultQuestion.value = result.value ? submittedQuestion : ''
    if (result.value?.success === false && result.value.error) errorMessage.value = result.value.error
    return
  }
  if (event.type === 'error') {
    errorMessage.value = event.data?.message || 'Agent 执行失败'
  }
  recordEvent(event.type, event.data)
}

function addMessage(role, text, output, submittedQuestion, captureScope = true) {
  if (text) messages.value = [...messages.value, {
    id: ++nextMessageId, role, text, ...conversationAnswerDetails(output, submittedQuestion),
  }].slice(-12)
  if (text && role === 'assistant') {
    if (captureScope) {
      savedScope = {
        meetingId: meetingId.value,
        profileMeetingIds: profileMeetingIds.value,
        documentIds: documentIds.value,
      }
    }
    saveConversationView()
  }
}

async function runQuery() {
  if (running.value || confirmationLoading.value) return
  const normalizedQuestion = question.value.trim()
  if (!normalizedQuestion) {
    ElMessage.warning('请输入问题')
    return
  }

  const isBatch = mode.value === 'batch'
  const questions = isBatch ? normalizedQuestion.split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : []
  if (questions.length > 20 || questions.some((item) => item.length > 20000)) {
    ElMessage.warning('每批最多 20 个问题，每个问题最多 20000 字')
    return
  }
  const run = new AbortController()
  controller = run
  running.value = true
  errorMessage.value = ''
  result.value = null
  resultQuestion.value = ''
  events.value = []
  batchResults.value = []
  feedbackSentFor.value = new Set(messages.value.filter(message => message.runId && feedbackSentFor.value.has(message.runId)).map(message => message.runId))
  activeTab.value = 'answer'
  const payload = {
    session_id: sessionId,
    conversation_id: isBatch ? generateId() : conversationId.value,
  }
  const explicitlyAuthorized = !isBatch && canWrite.value && writeAuthorization.value
  writeAuthorization.value = false
  if (meetingId.value) payload.meeting_id = meetingId.value
  if (documentIds.value.length) payload.document_ids = [...documentIds.value]

  try {
    if (isBatch) {
      const response = await agentApi.batch({ ...payload, questions }, run.signal)
      if (controller !== run) return
      batchResults.value = questions.map((item, index) => ({
        ...(response?.results?.[index] || { success: false, error: '服务未返回该问题的结果' }),
        question: item,
      }))
      return
    }
    addMessage('user', normalizedQuestion)
    await agentApi.queryStream({
      ...payload,
      question: normalizedQuestion,
      profile_meeting_ids: [...profileMeetingIds.value],
      task_id: `chat:${conversationId.value}:${[...profileMeetingIds.value].sort((a, b) => a - b).join('.')}`,
      enable_human_in_the_loop: true,
      explicit_write_authorization: explicitlyAuthorized,
    }, (event) => {
      if (controller === run) handleEvent(event, normalizedQuestion)
    }, run.signal)
    if (controller !== run) return
    if (!result.value && !errorMessage.value) errorMessage.value = '连接已中断，未收到最终结果。'
    addMessage('assistant', result.value?.answer || result.value?.error || errorMessage.value ||
      (result.value?.confirmation_status === 'pending' ? '操作等待确认' : '执行完成'), result.value, normalizedQuestion)
    if (result.value?.confirmation_status === 'pending') void loadConfirmations()
  } catch (error) {
    if (controller === run && error.name !== 'AbortError') {
      errorMessage.value = error.message || 'Agent 执行失败'
      if (!isBatch) addMessage('assistant', errorMessage.value)
    }
  } finally {
    if (controller === run) {
      running.value = false
      controller = undefined
    }
  }
}

function stopQuery() {
  controller?.abort()
  controller = undefined
  running.value = false
}

function newConversation() {
  stopQuery()
  conversationId.value = generateId()
  clearAgentConversation()
  question.value = ''
  mode.value = 'single'
  writeAuthorization.value = false
  messages.value = []
  savedScope = {}
  feedbackSentFor.value.clear()
  result.value = null
  resultQuestion.value = ''
  events.value = []
  batchResults.value = []
  errorMessage.value = ''
}

async function respondConfirmation(pending, response) {
  if (running.value || confirmationLoading.value || (response === 'approved' && !canWrite.value)) return
  const requestId = pending.request_id
  const isCurrent = currentConfirmationId.value === requestId
  confirmationLoading.value = true
  try {
    const responseData = await agentApi.resumeConfirmation(requestId, response)
    if (responseData?.result) {
      const runId = pending.details?.agent_run_id || (isCurrent ? auditRunId.value : null)
      const savedAnswer = runId && messages.value.find(message => message.runId === runId)
      resultQuestion.value = pending.details?.question || savedAnswer?.question || (isCurrent ? resultQuestion.value : '')
      result.value = {
        ...responseData.result,
        budget_ledger: responseData.result.budget_ledger || responseData.budget_ledger ||
          (runId ? { run_id: runId } : null),
      }
      batchResults.value = []
      activeTab.value = 'answer'
      if (isCurrent || savedAnswer) {
        addMessage('assistant', result.value.answer || result.value.error, result.value, resultQuestion.value, false)
      }
    }
    if (!responseData?.success) throw new Error(responseData?.result?.error || responseData?.message || '确认处理失败')
    pendingRequests.value = pendingRequests.value.filter((item) => item.request_id !== requestId)
    if (!responseData.result && isCurrent) {
      result.value = { ...result.value, confirmation_status: response }
    }
    recordEvent('confirmation', response)
    ElMessage.success(response === 'approved' ? '已确认执行' : '已拒绝执行')
  } catch (error) {
    ElMessage.error(error.message || '确认处理失败')
  } finally {
    await loadConfirmations()
    if (auditRunId.value) void loadAudits()
    confirmationLoading.value = false
  }
}

async function loadConfirmations() {
  const sequence = ++confirmationRequest
  confirmationsRefreshing.value = true
  try {
    const [pending, history] = await Promise.allSettled([
      agentApi.getPendingConfirmations(),
      agentApi.getConfirmationHistory(),
    ])
    if (sequence === confirmationRequest) {
      if (pending.status === 'fulfilled') pendingRequests.value = pending.value?.pending_requests || []
      if (history.status === 'fulfilled') confirmationHistory.value = history.value?.history || []
    }
  } finally {
    if (sequence === confirmationRequest) confirmationsRefreshing.value = false
  }
}

async function loadAudits() {
  const sequence = ++auditRequest
  const runId = auditRunId.value
  audits.value = []
  auditError.value = ''
  auditsLoading.value = Boolean(runId)
  if (!runId) return
  try {
    const response = await agentApi.getToolAudits(runId)
    if (sequence === auditRequest) audits.value = response?.data || []
  } catch {
    if (sequence === auditRequest) auditError.value = '工具审计加载失败'
  } finally {
    if (sequence === auditRequest) auditsLoading.value = false
  }
}

async function openConfirmationAudit(confirmation) {
  const sequence = ++historyAuditRequest
  historyAuditSelection.value = confirmation
  historyAudit.value = null
  historyAuditError.value = ''
  historyAuditOpen.value = true
  historyAuditLoading.value = true
  try {
    const response = await agentApi.getToolAudits(confirmation.details.agent_run_id, confirmation.request_id)
    if (sequence === historyAuditRequest) historyAudit.value = response?.data?.[0] || null
  } catch {
    if (sequence === historyAuditRequest) historyAuditError.value = '确认执行审计加载失败'
  } finally {
    if (sequence === historyAuditRequest) historyAuditLoading.value = false
  }
}

async function sendFeedback(submittedResult, input) {
  if (!canGiveFeedback(submittedResult, input)) return
  return sendAnswerFeedback(submittedResult.budget_ledger.run_id, input, submittedResult.answer)
}

function sendHistoryFeedback(message) {
  if (message.canGiveFeedback) return sendAnswerFeedback(message.runId, message.question, message.text)
}

async function sendAnswerFeedback(runId, input, answer) {
  if (!runId || sendingFeedback.value || feedbackSentFor.value.has(runId)) return
  const userId = user.userInfo?.id
  sendingFeedback.value = runId
  try {
    const { value } = await ElMessageBox.prompt('这条回答可以怎样改进？', '回答反馈', {
      inputValidator: (comment) => Boolean(comment?.trim()) || '请输入反馈内容',
      confirmButtonText: '提交',
      cancelButtonText: '取消',
    })
    if (user.userInfo?.id !== userId) return
    await submitFeedback(input, answer, null, value.trim(), 'user_comment', { runId })
    if (user.userInfo?.id !== userId) return
    feedbackSentFor.value.add(runId)
    if (messages.value.some(message => message.runId === runId)) saveConversationView()
    ElMessage.success('反馈已提交')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error('反馈提交失败')
  } finally {
    sendingFeedback.value = null
  }
}

const documentOption = ({ id, original_filename, filename }) => ({
  id, label: original_filename || filename || `文档 #${id}`,
})
const documentPage = async (params) => {
  const result = await documentApi.list(params)
  return { ...result, data: result.data.map(documentOption) }
}
const documentItem = async (id) => documentOption((await documentApi.get(id)).data)

watch(auditRunId, loadAudits)
watch(() => user.userInfo?.id, () => {
  newConversation()
  sessionId = generateId()
  profileMeetingIds.value = []
  documentIds.value = []
}, { flush: 'sync' })
watch([mode, canWrite], () => { writeAuthorization.value = false })
watch(() => route.query.meeting_id, (raw) => {
  const id = typeof raw === 'string' && /^\d+$/.test(raw) ? Number(raw) : NaN
  meetingId.value = Number.isSafeInteger(id) && id > 0 ? id :
    raw === undefined && meetingId.value === undefined ? savedConversation?.meetingId : undefined
}, { immediate: true })
onMounted(() => {
  void loadConfirmations()
})
onBeforeUnmount(stopQuery)
</script>

<style scoped>
.agent-page {
  max-width: 1200px;
  margin: 0 auto;
  padding: 24px;
}

.page-header,
.card-title,
.query-options,
.confirmation-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.page-header h2 {
  margin: 0 0 6px;
}

.page-header {
  margin-bottom: 20px;
}

.conversation,
.mode-options {
  margin-bottom: 16px;
}

.message p {
  margin: 4px 0 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.query-options {
  margin-top: 16px;
  flex-wrap: wrap;
}

.document-select {
  min-width: 280px;
  flex: 1;
}

.scope-select {
  min-width: 220px;
  flex: 1;
}

.actions,
.tags {
  display: flex;
  gap: 8px;
}

.block {
  margin-top: 20px;
}

.confirmation-card {
  border-color: #e6a23c;
}

.confirmation-item + .confirmation-item,
.batch-item + .batch-item {
  margin-top: 16px;
}

.confirmation-actions {
  justify-content: flex-end;
  margin-top: 16px;
}

.answer {
  white-space: pre-wrap;
  line-height: 1.75;
  padding: 16px;
  background: #f7f8fa;
  border-radius: 6px;
}

h3 {
  margin: 20px 0 10px;
  font-size: 15px;
}

pre {
  margin: 0;
  padding: 14px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #f7f8fa;
  border-radius: 6px;
}

.event-list {
  margin-top: 20px;
}

.event-message {
  margin-left: 10px;
  color: #606266;
}

@media (max-width: 720px) {
  .agent-page {
    padding: 12px;
  }

  .page-header,
  .query-options {
    align-items: stretch;
    flex-direction: column;
  }

  .document-select,
  .scope-select {
    width: 100%;
    min-width: 0;
  }
}
</style>
