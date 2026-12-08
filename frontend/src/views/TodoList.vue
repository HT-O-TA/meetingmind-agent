<template>
  <div>
    <div class="todo-scope">
      <AgentScopeSelect :model-value="meetingId" :fetch-page="fetchMeetingOptions" :fetch-item="fetchMeetingOption"
        item-label="会议" placeholder="筛选会议" @update:model-value="selectMeeting" />
      <router-link v-if="meetingId" :to="'/meetings/' + meetingId">返回当前会议</router-link>
    </div>
    <el-alert v-if="invalidScope" title="会议 ID 无效，请重新选择会议" type="warning" :closable="false" />
    <!-- 统计卡片 -->
    <el-row :gutter="12" style="margin-bottom:16px">
      <el-col :span="6" v-for="item in statCards" :key="item.label">
        <el-card shadow="never" style="text-align:center;padding:8px 0">
          <div style="font-size:24px;font-weight:700" :style="{color: item.color}">{{ item.value }}</div>
          <div style="font-size:12px;color:#999;margin-top:4px">{{ item.label }}</div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 筛选栏 -->
    <el-card shadow="never" style="margin-bottom:16px">
      <el-row :gutter="12" align="middle">
        <el-col :span="5">
          <el-select v-model="filters.status" placeholder="状态筛选" clearable style="width:100%" @change="loadFirstPage">
            <el-option label="待处理" value="pending" />
            <el-option label="进行中" value="in_progress" />
            <el-option label="已完成" value="done" />
            <el-option label="已取消" value="cancelled" />
          </el-select>
        </el-col>
        <el-col :span="5">
          <el-select v-model="filters.priority" placeholder="优先级" clearable style="width:100%" @change="loadFirstPage">
            <el-option label="高" value="high" />
            <el-option label="中" value="medium" />
            <el-option label="低" value="low" />
          </el-select>
        </el-col>
        <el-col :span="6">
          <el-input v-model="filters.assignee_name" placeholder="负责人搜索" clearable @keyup.enter="loadFirstPage" />
        </el-col>
        <el-col :span="4">
          <el-button type="primary" @click="loadFirstPage">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
        </el-col>
        <el-col :span="4" style="text-align:right">
          <el-button v-if="canCreate" type="primary" @click="showDialog = true">新增待办</el-button>
        </el-col>
      </el-row>
    </el-card>

    <!-- 待办列表 -->
    <el-table :data="store.todos" v-loading="store.loading" stripe border>
      <el-table-column prop="id" label="ID" width="60" />
      <el-table-column prop="title" label="标题" min-width="200" />
      <el-table-column prop="assignee_name" label="负责人" width="100">
        <template #default="{ row }">{{ row.assignee_name || '-' }}</template>
      </el-table-column>
      <el-table-column prop="priority" label="优先级" width="80">
        <template #default="{ row }">
          <el-tag :type="priorityType(row.priority)" size="small">{{ priorityLabel(row.priority) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="due_date" label="截止时间" width="140">
        <template #default="{ row }">{{ row.due_date ? formatDate(row.due_date) : '-' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="180">
        <template #default="{ row }">
          <template v-if="row.can_edit">
            <el-button size="small" type="success" :disabled="row.status === 'done'" @click="markDone(row)">完成</el-button>
            <el-button size="small" @click="openEdit(row)">编辑</el-button>
            <el-button size="small" type="danger" @click="remove(row.id)">删除</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      style="margin-top:16px;justify-content:flex-end;display:flex"
      :total="store.total" :page-size="pageSize" :current-page="page"
      layout="total, prev, pager, next"
      @current-change="(p) => { page = p; load() }"
    />

    <!-- 新增/编辑弹窗 -->
    <el-dialog v-model="showDialog" :title="editingId ? '编辑待办' : '新增待办'" width="480px" @close="resetForm">
      <el-form :model="form" label-width="80px">
        <el-form-item label="标题"><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="负责人"><el-input v-model="form.assignee_name" /></el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="form.priority" style="width:100%">
            <el-option label="高" value="high" /><el-option label="中" value="medium" /><el-option label="低" value="low" />
          </el-select>
        </el-form-item>
        <el-form-item label="状态" v-if="editingId">
          <el-select v-model="form.status" style="width:100%">
            <el-option label="待处理" value="pending" /><el-option label="进行中" value="in_progress" />
            <el-option label="已完成" value="done" /><el-option label="已取消" value="cancelled" />
          </el-select>
        </el-form-item>
        <el-form-item label="截止时间">
          <el-date-picker v-model="form.due_date" type="datetime" style="width:100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showDialog = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">确定</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useTodoStore } from '@/stores/todo'
import { useUserStore } from '@/stores/user'
import { fetchMeetingOption, fetchMeetingOptions, meetingApi } from '@/api/meetings'
import AgentScopeSelect from '@/components/AgentScopeSelect.vue'
import { ElMessageBox } from 'element-plus'

const store = useTodoStore()
const user = useUserStore()
const route = useRoute()
const router = useRouter()
const meetingId = computed(() => {
  const raw = route.query.meeting_id
  const id = typeof raw === 'string' && /^\d+$/.test(raw) ? Number(raw) : NaN
  return Number.isSafeInteger(id) && id > 0 ? id : undefined
})
const meetingWrite = ref(false)
const invalidScope = computed(() => route.query.meeting_id !== undefined && !meetingId.value)
const canCreate = computed(() => !invalidScope.value && ['admin', 'user'].includes(user.userInfo?.role) &&
  (!meetingId.value || meetingWrite.value))
const page = ref(1)
const pageSize = 20
const showDialog = ref(false)
const editingId = ref(null)
const submitting = ref(false)
const filters = reactive({ status: '', priority: '', assignee_name: '' })
const form = reactive({ title: '', description: '', assignee_name: '', priority: 'medium', status: 'pending', due_date: null })

const statCards = computed(() => [
  { label: '全部', value: store.stats.total, color: '#409eff' },
  { label: '待处理', value: store.stats.pending, color: '#e6a23c' },
  { label: '进行中', value: store.stats.in_progress, color: '#409eff' },
  { label: '已完成', value: store.stats.done, color: '#67c23a' },
])

const priorityType = (p) => ({ high: 'danger', medium: 'warning', low: 'info' }[p] || '')
const priorityLabel = (p) => ({ high: '高', medium: '中', low: '低' }[p] || p)
const statusType = (s) => ({ pending: 'info', in_progress: 'warning', done: 'success', cancelled: '' }[s] || '')
const statusLabel = (s) => ({ pending: '待处理', in_progress: '进行中', done: '已完成', cancelled: '已取消' }[s] || s)
const formatDate = (d) => new Date(d).toLocaleString('zh-CN')

async function load() {
  if (invalidScope.value) return
  const scope = meetingId.value
  const requestedPage = page.value
  const params = { page: page.value, page_size: pageSize }
  if (scope) params.meeting_id = scope
  if (filters.status) params.status = filters.status
  if (filters.priority) params.priority = filters.priority
  if (filters.assignee_name) params.assignee_name = filters.assignee_name
  await Promise.all([store.fetchTodos(params), store.fetchStats(scope)])
  if (scope === meetingId.value && requestedPage === page.value) {
    const limit = Math.max(1, Math.ceil(store.total / pageSize))
    if (page.value > limit) {
      page.value = limit
      await load()
    }
  }
}

function loadFirstPage() {
  page.value = 1
  return load()
}

function selectMeeting(id) {
  return router.replace({ query: id ? { ...route.query, meeting_id: id } :
    Object.fromEntries(Object.entries(route.query).filter(([key]) => key !== 'meeting_id')) })
}

function resetFilters() {
  filters.status = ''; filters.priority = ''; filters.assignee_name = ''
  return loadFirstPage()
}

function openEdit(row) {
  editingId.value = row.id
  Object.assign(form, { title: row.title, description: row.description || '', assignee_name: row.assignee_name || '', priority: row.priority, status: row.status, due_date: row.due_date })
  showDialog.value = true
}

function resetForm() {
  editingId.value = null
  Object.assign(form, { title: '', description: '', assignee_name: '', priority: 'medium', status: 'pending', due_date: null })
}

async function submit() {
  if (!form.title || submitting.value || (!editingId.value && !canCreate.value)) return
  submitting.value = true
  try {
    if (editingId.value) {
      await store.updateTodo(editingId.value, form)
    } else {
      await store.createTodo({ ...form, meeting_id: meetingId.value ?? null })
    }
    showDialog.value = false
    await load()
  } finally {
    submitting.value = false
  }
}

async function markDone(row) {
  await store.updateTodo(row.id, { status: 'done' })
  await load()
}

async function remove(id) {
  await ElMessageBox.confirm('确认删除该待办？', '提示', { type: 'warning' })
  await store.removeTodo(id)
  await load()
}

watch(() => route.query.meeting_id, async (_, __, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  const id = meetingId.value
  store.resetScope()
  meetingWrite.value = false
  showDialog.value = false
  const loading = loadFirstPage()
  if (id) {
    try {
      const { data } = await meetingApi.get(id)
      if (active) meetingWrite.value = Boolean(data.can_edit)
    } catch {
      // An assigned todo can remain readable when the meeting is unavailable.
    }
  }
  await loading
}, { immediate: true })
</script>

<style scoped>
.todo-scope {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.todo-scope :deep(.el-select) { width: min(300px, 60vw); }
</style>
