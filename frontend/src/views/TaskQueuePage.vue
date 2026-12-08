<template>
  <div class="task-queue-page">
    <div class="page-header">
      <h2>任务队列监控</h2>
      <p class="description">查看文档处理、向量化和音频转写任务</p>
    </div>

    <div class="filter-bar">
      <el-select v-model="filters.type" @change="refreshTasks" placeholder="任务类型" style="width: 150px;">
        <el-option label="全部" value="" />
        <el-option label="文档处理" value="document_process" />
        <el-option label="向量化" value="vector_embed" />
        <el-option label="音频转写" value="audio_transcribe" />
      </el-select>
      <el-select v-model="filters.status" @change="refreshTasks" placeholder="任务状态" style="width: 150px;">
        <el-option label="全部" value="" />
        <el-option label="等待中" value="pending" />
        <el-option label="处理中" value="processing" />
        <el-option label="已完成" value="completed" />
        <el-option label="失败" value="failed" />
        <el-option label="已取消" value="cancelled" />
        <el-option label="等待重试" value="retrying" />
        <el-option label="发布失败" value="publish_failed" />
        <el-option label="死信" value="dead_letter" />
      </el-select>
      <el-button type="primary" @click="refreshTasks">
        <el-icon><Refresh /></el-icon>
        刷新
      </el-button>
    </div>

    <el-alert v-if="listError" :title="listError" type="error" :closable="false" />

    <div class="stats-row">
      <div class="stat-card" v-for="stat in stats" :key="stat.label">
        <div class="stat-value" :class="stat.color">{{ stat.value }}</div>
        <div class="stat-label">本页{{ stat.label }}</div>
      </div>
    </div>

    <el-table
      :data="tasks"
      border
      style="width: 100%;"
      v-loading="loading"
    >
      <el-table-column prop="task_id" label="任务ID" min-width="200">
        <template #default="scope">
          <span class="task-id">{{ scope.row.task_id }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="task_type" label="任务类型">
        <template #default="scope">
          <el-tag :type="getTaskTypeTag(scope.row.task_type)">
            {{ getTaskTypeLabel(scope.row.task_type) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态">
        <template #default="scope">
          <el-tag :type="getStatusTag(scope.row.status)">
            {{ getStatusLabel(scope.row.status) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="progress" label="进度">
        <template #default="scope">
          <div class="progress-wrapper">
            <el-progress
              :percentage="scope.row.progress"
              :status="getProgressStatus(scope.row.status, scope.row.progress)"
              :stroke-width="12"
            />
            <span class="progress-text">{{ scope.row.progress }}%</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="error" label="错误信息" min-width="200">
        <template #default="scope">
          <span v-if="scope.row.error" class="error-text">{{ scope.row.error }}</span>
          <span v-else class="no-error">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="创建时间" min-width="150" />
      <el-table-column prop="updated_at" label="更新时间" min-width="150" />
      <el-table-column label="操作">
        <template #default="scope">
          <el-button
            v-if="canWrite && activeStatuses.includes(scope.row.status)"
            type="warning"
            size="small"
            @click="cancelTask(scope.row.task_id)"
          >
            <el-icon><Close /></el-icon>
            取消
          </el-button>
          <el-button
            v-if="canWrite && !activeStatuses.includes(scope.row.status)"
            type="danger"
            size="small"
            @click="deleteTask(scope.row.task_id)"
          >
            <el-icon><Delete /></el-icon>
            删除
          </el-button>
          <el-button
            type="primary"
            size="small"
            @click="openTask(scope.row.task_id)"
          >
            <el-icon><View /></el-icon>
            详情
          </el-button>
          <el-button
            v-if="canWrite && canRetry(scope.row)"
            size="small"
            type="warning"
            :loading="actionTaskId === scope.row.task_id"
            @click="retryTask(scope.row.task_id)"
          >重新发布</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog title="任务详情" v-model="showResultDialog" width="min(680px, 92vw)" @closed="clearTaskLink">
      <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
      <p v-if="detailLoading">正在加载任务详情…</p>
      <div v-if="selectedTask" class="result-detail">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="任务ID">{{ selectedTask.task_id }}</el-descriptions-item>
          <el-descriptions-item label="任务类型">{{ getTaskTypeLabel(selectedTask.task_type) }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ getStatusLabel(selectedTask.status) }}</el-descriptions-item>
          <el-descriptions-item label="进度">{{ selectedTask.progress }}%</el-descriptions-item>
          <el-descriptions-item label="创建时间">{{ selectedTask.created_at }}</el-descriptions-item>
          <el-descriptions-item label="更新时间">{{ selectedTask.updated_at }}</el-descriptions-item>
          <el-descriptions-item label="尝试次数">{{ selectedTask.attempt_count }} / {{ selectedTask.max_attempts }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedTask.published_at" label="发布时间">{{ selectedTask.published_at }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedTask.error" label="错误信息">{{ selectedTask.error }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedTask.error_category" label="错误分类">{{ selectedTask.error_category }}</el-descriptions-item>
          <el-descriptions-item v-if="selectedTask.origin_request_id" label="请求 ID">{{ selectedTask.origin_request_id }}</el-descriptions-item>
          <el-descriptions-item v-if="getTaskDocumentId(selectedTask)" label="文档">
            <router-link :to="{ path: '/documents', query: { document_id: getTaskDocumentId(selectedTask) } }">查看文档</router-link>
          </el-descriptions-item>
          <el-descriptions-item v-if="selectedTask.meeting_id || selectedTask.result?.meeting_id" label="会议">
            <router-link :to="'/meetings/' + (selectedTask.meeting_id || selectedTask.result.meeting_id)">查看会议</router-link>
          </el-descriptions-item>
          <el-descriptions-item label="处理结果" v-if="selectedTask.result">
            <pre class="result-json">{{ JSON.stringify(selectedTask.result, null, 2) }}</pre>
          </el-descriptions-item>
        </el-descriptions>
      </div>
      <template #footer>
        <el-button
          v-if="canWrite && selectedTask && canRetry(selectedTask)"
          type="warning"
          :loading="actionTaskId === selectedTask.task_id"
          @click="retryTask(selectedTask.task_id)"
        >重新发布</el-button>
        <el-button @click="showResultDialog = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-pagination
      v-if="totalTasks > pageSize"
      :total="totalTasks"
      :page-size="pageSize"
      :current-page="currentPage"
      @current-change="handlePageChange"
      layout="prev, pager, next"
      style="margin-top: 20px; text-align: right;"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Close, Delete, View } from '@element-plus/icons-vue'
import { cancelTask as cancelTaskApi, deleteTask as deleteTaskApi, getTaskDocumentId, getTaskStatus, listTasks, retryPublishTask } from '@/api/tasks'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const user = useUserStore()
const canWrite = computed(() => ['admin', 'user'].includes(user.userInfo?.role))
const loading = ref(false)
const listError = ref('')
const tasks = ref([])
const currentPage = ref(1)
const pageSize = 20
const totalTasks = ref(0)
const filters = ref({ type: '', status: '' })
const showResultDialog = ref(false)
const selectedTask = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const actionTaskId = ref('')
const activeStatuses = ['pending', 'processing', 'retrying']
let refreshInterval
let listRequest = 0
let detailRequest = 0

const typeLabels = {
  document_process: '文档处理',
  vector_embed: '向量化',
  audio_transcribe: '音频转写',
}

const statusLabels = {
  pending: '等待中',
  processing: '处理中',
  retrying: '等待重试',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  publish_failed: '发布失败',
  dead_letter: '死信',
}

const statusTags = {
  pending: 'warning',
  processing: 'primary',
  retrying: 'warning',
  completed: 'success',
  failed: 'danger',
  publish_failed: 'danger',
  dead_letter: 'danger',
  cancelled: 'info',
}

const stats = computed(() => [
  { label: '等待中', statuses: ['pending'], color: 'text-warning' },
  { label: '处理中', statuses: ['processing', 'retrying'], color: 'text-primary' },
  { label: '已完成', statuses: ['completed'], color: 'text-success' },
  { label: '失败', statuses: ['failed', 'publish_failed', 'dead_letter'], color: 'text-danger' },
].map(stat => ({ ...stat, value: tasks.value.filter(task => stat.statuses.includes(task.status)).length })))

const getTaskTypeLabel = (type) => typeLabels[type] || type
const getTaskTypeTag = (type) => ({ document_process: 'primary', vector_embed: 'success' }[type] || 'info')
const getStatusLabel = (status) => statusLabels[status] || status
const getStatusTag = (status) => statusTags[status] || 'info'
const getProgressStatus = (status) => status === 'completed' ? 'success' : statusTags[status] === 'danger' ? 'exception' : undefined
const canRetry = (task) => ['publish_failed', 'dead_letter'].includes(task.status)
const errorText = (error, fallback) => {
  const data = error.response?.data
  return typeof data?.detail === 'string' ? data.detail : data?.message || fallback
}

async function loadTasks(background = false) {
  const requestId = ++listRequest
  if (!background) loading.value = true
  try {
    const page = currentPage.value
    const response = await listTasks(filters.value.type, filters.value.status, pageSize, (page - 1) * pageSize)
    if (requestId !== listRequest) return
    totalTasks.value = response.total
    const lastPage = Math.max(1, Math.ceil(response.total / pageSize))
    if (page > lastPage) {
      currentPage.value = lastPage
      return await loadTasks(background)
    }
    tasks.value = response.tasks
    listError.value = ''
  } catch (error) {
    if (requestId === listRequest) listError.value = errorText(error, '加载任务列表失败')
  } finally {
    if (requestId === listRequest) loading.value = false
  }
}

function refreshTasks() {
  currentPage.value = 1
  return loadTasks()
}

function handlePageChange(page) {
  if (page === currentPage.value) return
  currentPage.value = page
  return loadTasks()
}

function openTask(taskId) {
  return router.replace({ query: { ...route.query, task_id: taskId } })
}

function clearTaskLink() {
  if (showResultDialog.value || !route.query.task_id) return
  const query = { ...route.query }
  delete query.task_id
  return router.replace({ query })
}

async function loadTask(taskId, background = false) {
  const requestId = ++detailRequest
  if (!background) detailLoading.value = true
  try {
    const task = await getTaskStatus(taskId)
    if (requestId !== detailRequest) return
    selectedTask.value = task
    detailError.value = ''
  } catch (error) {
    if (requestId === detailRequest) detailError.value = errorText(error, '加载任务详情失败')
  } finally {
    if (requestId === detailRequest) detailLoading.value = false
  }
}

watch(() => route.query.task_id, taskId => {
  detailRequest++
  detailLoading.value = false
  selectedTask.value = null
  detailError.value = ''
  showResultDialog.value = typeof taskId === 'string' && Boolean(taskId)
  if (showResultDialog.value) loadTask(taskId)
}, { immediate: true })

async function changeTask(taskId, operation, prompt, successMessage) {
  if (actionTaskId.value) return
  try {
    await ElMessageBox.confirm(prompt, '任务操作', { type: 'warning' })
  } catch {
    return
  }
  if (actionTaskId.value) return
  actionTaskId.value = taskId
  try {
    const result = await operation(taskId)
    if (result.status === 'publish_failed') {
      ElMessage.error(result.error || '重新发布失败')
    } else {
      ElMessage.success(result.message || successMessage)
    }
    if (showResultDialog.value && route.query.task_id === taskId) {
      if (operation === deleteTaskApi) showResultDialog.value = false
      else await loadTask(taskId, true)
    }
    await loadTasks(true)
  } catch (error) {
    ElMessage.error(errorText(error, '任务操作失败'))
  } finally {
    actionTaskId.value = ''
  }
}

const cancelTask = (id) => changeTask(id, cancelTaskApi, '确定要取消这个任务吗？', '任务已取消')
const deleteTask = (id) => changeTask(id, deleteTaskApi, '确定要永久删除这个任务吗？', '任务已删除')
const retryTask = (id) => changeTask(id, retryPublishTask, '确定要重新发布这个任务吗？', '任务已重新发布')

onMounted(() => {
  loadTasks()
  refreshInterval = setInterval(() => {
    if (!loading.value) loadTasks(true)
    if (showResultDialog.value && selectedTask.value && activeStatuses.includes(selectedTask.value.status)) {
      loadTask(selectedTask.value.task_id, true)
    }
  }, 5000)
})

onUnmounted(() => clearInterval(refreshInterval))
</script>

<style scoped>
.task-queue-page {
  padding: 20px;
}

.page-header {
  margin-bottom: 20px;
}

.page-header h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
}

.page-header .description {
  margin: 8px 0 0;
  color: #666;
  font-size: 14px;
}

.filter-bar {
  display: flex;
  gap: 12px;
  margin-bottom: 20px;
  align-items: center;
}

.stats-row {
  display: flex;
  gap: 20px;
  margin-bottom: 20px;
}

.stat-card {
  flex: 1;
  background: #fff;
  border-radius: 8px;
  padding: 16px;
  text-align: center;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
}

.stat-value {
  font-size: 24px;
  font-weight: 600;
  margin-bottom: 4px;
}

.stat-value.text-warning {
  color: #e6a23c;
}

.stat-value.text-primary {
  color: #409eff;
}

.stat-value.text-success {
  color: #67c23a;
}

.stat-value.text-danger {
  color: #f56c6c;
}

.stat-label {
  font-size: 13px;
  color: #999;
}

.task-id {
  font-family: monospace;
  font-size: 12px;
  color: #666;
}

.progress-wrapper {
  display: flex;
  align-items: center;
  gap: 12px;
}

.progress-text {
  font-size: 14px;
  font-weight: 500;
  min-width: 50px;
}

.error-text {
  color: #f56c6c;
  font-size: 13px;
  word-break: break-all;
}

.no-error {
  color: #999;
  font-size: 13px;
}

.processing-text {
  color: #409eff;
  font-size: 13px;
}

.result-detail {
  max-height: 400px;
  overflow-y: auto;
}

.result-json {
  background: #f5f7fa;
  padding: 12px;
  border-radius: 4px;
  font-size: 12px;
  overflow-x: auto;
  max-height: 200px;
}

.el-descriptions__label {
  font-weight: 600;
}
</style>

