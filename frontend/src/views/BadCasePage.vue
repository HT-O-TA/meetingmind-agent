<template>
  <section>
    <h2>反馈与 Bad Case</h2>
    <el-tabs v-model="tab">
      <el-tab-pane label="Bad Case" name="cases">
        <div class="filters">
          <el-select v-model="filters.category" clearable placeholder="问题分类" @change="refreshCases">
            <el-option v-for="(label, value) in categories" :key="value" :label="label" :value="value" />
          </el-select>
          <el-select v-model="filters.status" clearable placeholder="处理状态" @change="refreshCases">
            <el-option v-for="(label, value) in statuses" :key="value" :label="label" :value="value" />
          </el-select>
          <el-select v-model="filters.priority" clearable placeholder="优先级" @change="refreshCases">
            <el-option v-for="(label, value) in priorities" :key="value" :label="label" :value="value" />
          </el-select>
          <el-button @click="refreshCases">刷新</el-button>
        </div>
        <el-alert v-if="errors.cases" type="error" :title="errors.cases" :closable="false" />
        <el-table v-loading="loading.cases" :data="rows.cases" border empty-text="暂无 Bad Case">
          <el-table-column prop="bad_case_id" label="案例 ID" min-width="160" show-overflow-tooltip />
          <el-table-column label="问题分类" width="130">
            <template #default="{ row }">{{ categories[row.category] || row.category }}</template>
          </el-table-column>
          <el-table-column label="优先级" width="90">
            <template #default="{ row }">{{ priorities[row.priority] || row.priority }}</template>
          </el-table-column>
          <el-table-column prop="input_text" label="用户输入" min-width="160" show-overflow-tooltip />
          <el-table-column prop="actual_output" label="实际回答" min-width="180" show-overflow-tooltip />
          <el-table-column label="处理状态" width="105">
            <template #default="{ row }">{{ statuses[row.resolution_status] || row.resolution_status }}</template>
          </el-table-column>
          <el-table-column label="操作" width="150">
            <template #default="{ row }">
              <el-button size="small" @click="viewCase(row.bad_case_id)">详情</el-button>
              <el-button
                v-if="row.resolution_status === 'pending'"
                size="small"
                :disabled="Boolean(caseAction)"
                @click="analyzeCase(row.bad_case_id)"
              >分析</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="pager">
          <el-button :disabled="pages.cases === 1 || loading.cases" @click="changePage('cases', -1)">上一页</el-button>
          <span>第 {{ pages.cases }} 页</span>
          <el-button :disabled="!hasNext.cases || loading.cases" @click="changePage('cases', 1)">下一页</el-button>
        </div>
      </el-tab-pane>

      <el-tab-pane label="用户反馈" name="feedback">
        <div class="filters">
          <el-select v-model="feedbackType" clearable placeholder="反馈类型" @change="refreshFeedback">
            <el-option v-for="(label, value) in feedbackTypes" :key="value" :label="label" :value="value" />
          </el-select>
          <el-button @click="refreshFeedback">刷新</el-button>
        </div>
        <el-alert v-if="errors.feedback" type="error" :title="errors.feedback" :closable="false" />
        <el-table v-loading="loading.feedback" :data="rows.feedback" border empty-text="暂无用户反馈">
          <el-table-column label="反馈类型" width="125">
            <template #default="{ row }">{{ feedbackTypes[row.type] || row.type }}</template>
          </el-table-column>
          <el-table-column prop="input_text" label="用户输入" min-width="160" show-overflow-tooltip />
          <el-table-column prop="output_text" label="系统回答" min-width="180" show-overflow-tooltip />
          <el-table-column prop="rating" label="评分" width="70" />
          <el-table-column prop="comment" label="评论" min-width="160" show-overflow-tooltip />
          <el-table-column label="提交时间" width="180">
            <template #default="{ row }">{{ formatDate(row.timestamp) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="95">
            <template #default="{ row }"><el-button size="small" @click="selectedFeedback = row">详情</el-button></template>
          </el-table-column>
        </el-table>
        <div class="pager">
          <el-button :disabled="pages.feedback === 1 || loading.feedback" @click="changePage('feedback', -1)">上一页</el-button>
          <span>第 {{ pages.feedback }} 页</span>
          <el-button :disabled="!hasNext.feedback || loading.feedback" @click="changePage('feedback', 1)">下一页</el-button>
        </div>
      </el-tab-pane>

      <el-tab-pane label="问题分布" name="patterns">
        <div class="filters"><el-button @click="loadPatterns">刷新</el-button></div>
        <el-alert v-if="errors.patterns" type="error" :title="errors.patterns" :closable="false" />
        <el-table v-loading="loading.patterns" :data="rows.patterns" border empty-text="暂无案例可统计">
          <el-table-column label="问题分类">
            <template #default="{ row }">{{ categories[row.category] || row.category }}</template>
          </el-table-column>
          <el-table-column prop="count" label="案例数" width="100" />
          <el-table-column label="占比" min-width="200">
            <template #default="{ row }"><el-progress :percentage="row.percentage" /></template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="caseDialog" title="Bad Case 详情" width="min(820px, 94vw)">
      <el-alert v-if="caseError" type="error" :title="caseError" :closable="false" />
      <div v-loading="caseLoading" class="case-detail">
        <template v-if="selectedCase">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="案例 ID" :span="2">{{ selectedCase.bad_case_id }}</el-descriptions-item>
            <el-descriptions-item v-if="selectedCase.source_feedback" label="来源反馈" :span="2">{{ selectedCase.source_feedback.feedback_id }}</el-descriptions-item>
            <el-descriptions-item v-if="selectedCase.source_feedback?.answer_id" label="回答 ID" :span="2">{{ selectedCase.source_feedback.answer_id }}</el-descriptions-item>
            <el-descriptions-item v-if="selectedCase.source_feedback?.run_id" label="运行 ID" :span="2">
              <router-link :to="{ path: '/tool-audits', query: { run: selectedCase.source_feedback.run_id } }">{{ selectedCase.source_feedback.run_id }}</router-link>
            </el-descriptions-item>
            <el-descriptions-item label="问题分类">{{ categories[selectedCase.category] || selectedCase.category }}</el-descriptions-item>
            <el-descriptions-item label="优先级">{{ priorities[selectedCase.priority] || selectedCase.priority }}</el-descriptions-item>
            <el-descriptions-item label="处理状态">{{ statuses[selectedCase.resolution_status] || selectedCase.resolution_status }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatDate(selectedCase.timestamp) }}</el-descriptions-item>
            <el-descriptions-item label="用户输入" :span="2"><div class="text-block">{{ selectedCase.input_text }}</div></el-descriptions-item>
            <el-descriptions-item label="实际回答" :span="2"><div class="text-block">{{ selectedCase.actual_output }}</div></el-descriptions-item>
            <el-descriptions-item label="期望回答" :span="2">
              <template v-if="editingExpected">
                <el-input v-model="expectedDraft" type="textarea" :rows="5" maxlength="20000" show-word-limit
                  aria-label="期望回答" :disabled="Boolean(caseAction)" />
                <el-button size="small" type="primary" :loading="caseAction === 'expected-output'" @click="saveExpectedOutput">保存</el-button>
                <el-button size="small" :disabled="Boolean(caseAction)" @click="editingExpected = false">取消</el-button>
              </template>
              <template v-else>
                <div class="text-block">{{ selectedCase.expected_output || '—' }}</div>
                <el-button link type="primary" :disabled="Boolean(caseAction)" @click="editExpectedOutput">编辑期望回答</el-button>
              </template>
            </el-descriptions-item>
            <el-descriptions-item label="根因分析" :span="2"><div class="text-block">{{ selectedCase.analysis || '—' }}</div></el-descriptions-item>
            <el-descriptions-item label="改进方案" :span="2"><div class="text-block">{{ selectedCase.improvement_plan || '—' }}</div></el-descriptions-item>
          </el-descriptions>

          <div class="filters case-actions">
            <el-button v-if="selectedCase.resolution_status === 'pending'" :disabled="Boolean(caseAction)" @click="analyzeCase(selectedCase.bad_case_id)">分析根因</el-button>
            <el-button v-if="['pending', 'analyzed'].includes(selectedCase.resolution_status)" :disabled="Boolean(caseAction)" @click="deferCase">暂不处理</el-button>
          </div>

          <h3>改进记录</h3>
          <el-table :data="selectedCase.improvements" border empty-text="暂无改进记录">
            <el-table-column label="改进类型" width="120">
              <template #default="{ row }">{{ improvementTypes[row.action_type] || row.action_type }}</template>
            </el-table-column>
            <el-table-column prop="description" label="改进说明" min-width="170" />
            <el-table-column label="验证结果" width="150">
              <template #default="{ row }">
                <el-select
                  :model-value="row.verification_result"
                  :disabled="Boolean(caseAction)"
                  aria-label="验证结果"
                  @change="(result) => verifyRecord(row.improvement_id, result)"
                >
                  <el-option v-for="(label, value) in verificationResults" :key="value" :label="label" :value="value" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="验证时间" width="175">
              <template #default="{ row }">{{ formatDate(row.verified_at) }}</template>
            </el-table-column>
          </el-table>
          <el-form class="case-actions" label-width="86px" @submit.prevent="saveImprovement">
            <el-form-item label="改进类型">
              <el-select v-model="improvement.type" placeholder="选择类型" aria-label="改进类型">
                <el-option v-for="(label, value) in improvementTypes" :key="value" :label="label" :value="value" />
              </el-select>
            </el-form-item>
            <el-form-item label="改进说明">
              <el-input v-model="improvement.description" type="textarea" :rows="2" aria-label="改进说明" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" native-type="submit" :disabled="!improvement.type || !improvement.description.trim() || Boolean(caseAction)">添加改进记录</el-button>
            </el-form-item>
          </el-form>
        </template>
      </div>
    </el-dialog>

    <el-dialog :model-value="Boolean(selectedFeedback)" title="反馈详情" width="min(720px, 94vw)" @close="selectedFeedback = null">
      <el-descriptions v-if="selectedFeedback" :column="2" border>
        <el-descriptions-item label="反馈 ID" :span="2">{{ selectedFeedback.feedback_id }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedFeedback.answer_id" label="回答 ID" :span="2">{{ selectedFeedback.answer_id }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedFeedback.run_id" label="运行 ID" :span="2">{{ selectedFeedback.run_id }}</el-descriptions-item>
        <el-descriptions-item label="反馈类型">{{ feedbackTypes[selectedFeedback.type] || selectedFeedback.type }}</el-descriptions-item>
        <el-descriptions-item label="评分">{{ selectedFeedback.rating ?? '—' }}</el-descriptions-item>
        <el-descriptions-item label="用户输入" :span="2"><div class="text-block">{{ selectedFeedback.input_text }}</div></el-descriptions-item>
        <el-descriptions-item label="系统回答" :span="2"><div class="text-block">{{ selectedFeedback.output_text }}</div></el-descriptions-item>
        <el-descriptions-item label="评论" :span="2"><div class="text-block">{{ selectedFeedback.comment || '—' }}</div></el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <el-button v-if="selectedFeedback?.bad_case_id" @click="openFeedbackCase(selectedFeedback.bad_case_id)">查看关联 Bad Case</el-button>
        <el-form v-else-if="selectedFeedback" inline @submit.prevent="convertFeedback">
          <el-form-item label="问题分类">
            <el-select v-model="promotion.category" placeholder="请选择问题分类">
              <el-option v-for="(label, value) in categories" :key="value" :label="label" :value="value" />
            </el-select>
          </el-form-item>
          <el-form-item label="优先级">
            <el-select v-model="promotion.priority">
              <el-option v-for="(label, value) in priorities" :key="value" :label="label" :value="value" />
            </el-select>
          </el-form-item>
          <el-form-item label="期望回答（可选）" style="display:flex">
            <el-input v-model="promotion.expected_output" type="textarea" :rows="3" maxlength="20000"
              aria-label="期望回答（可选）" />
          </el-form-item>
          <el-button type="primary" native-type="submit" :loading="promoting" :disabled="!promotion.category">转为 Bad Case</el-button>
        </el-form>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { addImprovement, analyzeBadCase, analyzeBadCasePatterns, getBadCase, getBadCases, getFeedbacks, promoteFeedback, updateBadCase, verifyImprovement } from '@/api/feedback'

const categories = {
  factual_error: '事实错误', incomplete: '回答不完整', irrelevant: '答非所问',
  unclear: '表达不清', logic_error: '逻辑错误', tool_error: '工具调用失败',
  timeout: '超时', other: '其他',
}
const statuses = { pending: '待分析', analyzed: '已分析', improved: '已改进', verified: '已验证', wont_fix: '暂不处理' }
const priorities = { high: '高', medium: '中', low: '低' }
const feedbackTypes = {
  user_rating: '用户评分', user_comment: '用户评论', self_evaluation: '自我评估',
  correction: '修正建议', success: '成功案例', failure: '失败案例',
}
const improvementTypes = { prompt_update: '提示词更新', rule_update: '规则更新', model_update: '模型更新', other: '其他' }
const verificationResults = { pending: '待验证', passed: '通过', failed: '未通过' }
const pageSize = 20
const tab = ref('cases')
const filters = reactive({ category: '', status: '', priority: '' })
const feedbackType = ref('')
const rows = reactive({ cases: [], feedback: [], patterns: [] })
const pages = reactive({ cases: 1, feedback: 1 })
const hasNext = reactive({ cases: false, feedback: false })
const loading = reactive({ cases: false, feedback: false, patterns: false })
const errors = reactive({ cases: '', feedback: '', patterns: '' })
const listRequests = { cases: 0, feedback: 0, patterns: 0 }

const caseDialog = ref(false)
const caseLoading = ref(false)
const caseError = ref('')
const caseAction = ref('')
const selectedCase = ref(null)
const selectedFeedback = ref(null)
const promotion = reactive({ category: '', priority: 'medium', expected_output: '' })
const promoting = ref(false)
const editingExpected = ref(false)
const expectedDraft = ref('')
const improvement = reactive({ type: '', description: '' })
let caseRequest = 0

watch(() => selectedFeedback.value?.feedback_id, () => {
  promotion.category = ''
  promotion.priority = 'medium'
  promotion.expected_output = ''
})

function openFeedbackCase(id) {
  selectedFeedback.value = null
  tab.value = 'cases'
  return viewCase(id)
}

async function convertFeedback() {
  const feedback = selectedFeedback.value
  if (!feedback || !promotion.category || promoting.value) return
  promoting.value = true
  try {
    const result = await promoteFeedback(feedback.feedback_id, {
      ...promotion, expected_output: promotion.expected_output.trim() || null,
    })
    feedback.bad_case_id = result.bad_case_id
    ElMessage.success('已关联 Bad Case')
    if (selectedFeedback.value === feedback) await openFeedbackCase(result.bad_case_id)
  } finally {
    promoting.value = false
  }
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString('zh-CN') : '—'
}

function errorText(error, fallback) {
  const data = error.response?.data
  return typeof data?.detail === 'string' ? data.detail : data?.message || fallback
}

async function loadRows(name, request) {
  const requestId = ++listRequests[name]
  loading[name] = true
  errors[name] = ''
  try {
    const result = await request()
    if (requestId !== listRequests[name]) return
    if (name === 'patterns') {
      rows[name] = result
    } else {
      hasNext[name] = result.length > pageSize
      rows[name] = result.slice(0, pageSize)
    }
  } catch (error) {
    if (requestId === listRequests[name]) {
      rows[name] = []
      errors[name] = errorText(error, '加载失败')
    }
  } finally {
    if (requestId === listRequests[name]) loading[name] = false
  }
}

const loadCases = () => loadRows('cases', () =>
  getBadCases(filters.category, filters.status, filters.priority, pageSize + 1, (pages.cases - 1) * pageSize),
)
const loadFeedback = () => loadRows('feedback', () =>
  getFeedbacks(feedbackType.value, pageSize + 1, (pages.feedback - 1) * pageSize),
)
const loadPatterns = () => loadRows('patterns', analyzeBadCasePatterns)
const loaders = { cases: loadCases, feedback: loadFeedback, patterns: loadPatterns }

function refreshCases() {
  pages.cases = 1
  return loadCases()
}

function refreshFeedback() {
  pages.feedback = 1
  return loadFeedback()
}

function changePage(name, step) {
  pages[name] += step
  return loaders[name]()
}

async function loadCase(id) {
  const requestId = ++caseRequest
  caseLoading.value = true
  caseError.value = ''
  try {
    const result = await getBadCase(id)
    if (requestId === caseRequest) selectedCase.value = result
  } catch (error) {
    if (requestId === caseRequest) caseError.value = errorText(error, '加载案例详情失败')
  } finally {
    if (requestId === caseRequest) caseLoading.value = false
  }
}

function viewCase(id) {
  selectedCase.value = null
  editingExpected.value = false
  expectedDraft.value = ''
  Object.assign(improvement, { type: '', description: '' })
  caseDialog.value = true
  return loadCase(id)
}

function editExpectedOutput() {
  expectedDraft.value = selectedCase.value?.expected_output || ''
  editingExpected.value = true
}

async function saveExpectedOutput() {
  const id = selectedCase.value?.bad_case_id
  if (!id) return
  const saved = await mutateCase(id, 'expected-output', () => updateBadCase(id, {
    expectedOutput: expectedDraft.value.trim() || null,
  }))
  if (saved && selectedCase.value?.bad_case_id === id) editingExpected.value = false
}

async function mutateCase(id, action, request) {
  if (caseAction.value) return false
  caseAction.value = action
  try {
    const result = await request()
    ElMessage.success(result.message)
    await Promise.all([
      loadCases(),
      caseDialog.value && selectedCase.value?.bad_case_id === id ? loadCase(id) : undefined,
    ])
    return true
  } catch (error) {
    ElMessage.error(errorText(error, '操作失败'))
    return false
  } finally {
    caseAction.value = ''
  }
}

function analyzeCase(id) {
  return mutateCase(id, 'analyze', () => analyzeBadCase(id))
}

async function deferCase() {
  const id = selectedCase.value.bad_case_id
  try {
    await ElMessageBox.confirm('将此案例标记为暂不处理？', '更新案例状态', { type: 'warning' })
  } catch {
    return
  }
  return mutateCase(id, 'defer', () => updateBadCase(id, { resolutionStatus: 'wont_fix' }))
}

async function saveImprovement() {
  const description = improvement.description.trim()
  if (!improvement.type || !description) return
  const id = selectedCase.value.bad_case_id
  const saved = await mutateCase(id, 'improvement', () => addImprovement(id, improvement.type, description))
  if (saved && selectedCase.value?.bad_case_id === id) Object.assign(improvement, { type: '', description: '' })
}

function verifyRecord(id, result) {
  return mutateCase(selectedCase.value.bad_case_id, 'verify', () => verifyImprovement(id, result))
}

watch(tab, (name) => loaders[name](), { immediate: true })
</script>

<style scoped>
.filters,
.pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-block: 12px;
}

.filters .el-select {
  width: 155px;
}

.pager {
  justify-content: flex-end;
}

.case-detail {
  min-height: 80px;
}

.case-actions {
  margin-top: 16px;
}

.text-block {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 250px;
  overflow: auto;
}
</style>
