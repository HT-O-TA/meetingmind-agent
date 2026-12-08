<template>
  <div>
    <el-card shadow="never" style="margin-bottom:16px">
      <el-row :gutter="12" align="middle">
        <el-col :span="5">
          <el-input v-model="filters.keyword" placeholder="搜索文件名" clearable maxlength="120"
            @keyup.enter="loadFirstPage" @clear="loadFirstPage" />
        </el-col>
        <el-col :span="4">
          <el-select v-model="filters.file_type" placeholder="文件类型" clearable style="width:100%" @change="loadFirstPage">
            <el-option v-for="t in fileTypes" :key="t" :label="t.toUpperCase()" :value="t" />
          </el-select>
        </el-col>
        <el-col :span="4">
          <el-select v-model="filters.status" placeholder="解析状态" clearable style="width:100%" @change="loadFirstPage">
            <el-option label="已上传" value="uploaded" />
            <el-option label="已解析" value="parsed" />
            <el-option label="索引失败" value="index_failed" />
            <el-option label="解析失败" value="failed" />
          </el-select>
        </el-col>
        <el-col :span="5">
          <AgentScopeSelect :model-value="filters.meeting_id" :fetch-page="meetingPage" :fetch-item="meetingItem"
            item-label="会议" placeholder="关联会议" style="width:100%" @update:model-value="selectMeetingFilter" />
        </el-col>
        <el-col :span="3">
          <el-button type="primary" @click="loadFirstPage">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
        </el-col>
        <el-col :span="3" style="text-align:right">
          <el-button v-if="canWrite" type="primary" @click="showUploadDialog = true">上传文档</el-button>
        </el-col>
      </el-row>
    </el-card>

    <el-dialog v-model="showUploadDialog" title="上传文档" width="600px">
      <el-form :model="uploadForm" label-width="100px">
        <el-form-item label="选择文件" required>
          <el-upload
            ref="uploadRef"
            :auto-upload="false"
            :limit="maxFileCount"
            :accept="acceptExtensions"
            :on-change="onFileChange"
            :on-remove="onFileRemove"
            :file-list="fileList"
            multiple
            style="width:100%"
          >
            <el-button>选择文件</el-button>
            <template #tip><div style="color:#999;font-size:12px">支持 {{ fileTypes.join('/') }}，最大 50MB，最多选择{{ maxFileCount }}个文件</div></template>
          </el-upload>
        </el-form-item>
        <el-form-item v-if="selectedFiles.length > 1" label="批量操作">
          <span style="color:#666;font-size:13px">已选择 {{ selectedFiles.length }} 个文件</span>
        </el-form-item>
        <el-form-item label="关联会议">
          <AgentScopeSelect v-model="uploadForm.meeting_id" :fetch-page="editableMeetingPage" :fetch-item="meetingItem"
            item-label="会议" placeholder="可选" style="width:100%" />
        </el-form-item>
        <el-form-item label="部门">
          <el-input v-model="uploadForm.department" :disabled="user.userInfo?.role !== 'admin'" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="handleUploadCancel">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="handleUploadConfirm">
          {{ selectedFiles.length > 1 ? '批量上传' : '上传' }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showEditDialog" title="编辑文档" width="500px">
      <el-form :model="editForm" label-width="100px">
        <el-form-item label="文件名">
          <el-input :value="editingDocument?.original_filename" disabled />
        </el-form-item>
        <el-form-item label="关联会议">
          <AgentScopeSelect v-model="editForm.meeting_id" :fetch-page="editableMeetingPage" :fetch-item="meetingItem"
            item-label="会议" placeholder="可选" style="width:100%" />
        </el-form-item>
        <el-form-item label="部门">
          <el-input v-model="editForm.department" :disabled="user.userInfo?.role !== 'admin'" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showEditDialog = false">取消</el-button>
        <el-button type="primary" :loading="editing" @click="handleEditConfirm">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="showPreviewDialog"
      :title="previewDocumentData?.original_filename || '文档详情'"
      width="min(800px, 92vw)"
      top="5vh"
      @closed="clearDocumentLink"
    >
      <el-alert v-if="previewError" type="error" :title="previewError" :closable="false" />
      <div v-loading="previewLoading" style="min-height: 80px; max-height: 65vh; overflow-y: auto;">
        <template v-if="previewDocumentData">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="文档 ID">{{ previewDocumentData.id }}</el-descriptions-item>
            <el-descriptions-item label="状态">{{ statusLabel(previewDocumentData.status) }}</el-descriptions-item>
            <el-descriptions-item label="关联会议">
              <router-link v-if="previewDocumentData.meeting_id" :to="'/meetings/' + previewDocumentData.meeting_id">
                {{ getMeetingTitle(previewDocumentData.meeting_id) }}
              </router-link>
              <span v-else>未关联</span>
            </el-descriptions-item>
            <el-descriptions-item label="部门">{{ previewDocumentData.department || '—' }}</el-descriptions-item>
            <el-descriptions-item label="处理任务" :span="2">
              <p v-if="relatedTasksLoading" role="status">正在加载处理任务…</p>
              <p v-else-if="relatedTasksError" role="alert">{{ relatedTasksError }}</p>
              <p v-else-if="!relatedTasks.length">暂无处理任务</p>
              <ul v-else class="document-task-list">
                <li v-for="task in relatedTasks" :key="task.task_id">
                  <router-link :to="{ path: '/tasks', query: { task_id: task.task_id } }">{{ task.task_id }}</router-link>
                </li>
              </ul>
              <el-pagination
                v-if="relatedTaskTotal > relatedTaskPageSize"
                :current-page="relatedTaskPage"
                :page-size="relatedTaskPageSize"
                :total="relatedTaskTotal"
                :disabled="relatedTasksLoading"
                layout="prev, pager, next"
                @current-change="page => loadRelatedTasks(previewDocumentData.id, previewRequest, page)"
              />
            </el-descriptions-item>
          </el-descriptions>
          <h3>文档正文</h3>
          <el-input v-if="editingContent" v-model="contentDraft" type="textarea" :rows="12" maxlength="2000000" aria-label="文档正文" />
          <pre v-else-if="previewDocumentData.content" class="document-content">{{ previewDocumentData.content }}</pre>
          <el-empty v-else description="暂无解析正文" :image-size="68" />
        </template>
      </div>
      <template #footer>
        <template v-if="editingContent">
          <el-button @click="editingContent = false" :disabled="savingContent">取消编辑</el-button>
          <el-button type="primary" :loading="savingContent" :disabled="!contentDraft.trim()" @click="saveContent">保存正文</el-button>
        </template>
        <template v-else>
          <el-button @click="showPreviewDialog = false">关闭</el-button>
          <el-button v-if="previewDocumentData && canEditDocument(previewDocumentData) && previewDocumentData.file_type !== 'asr_evidence'" @click="beginContentEdit">编辑正文</el-button>
          <el-button
            v-if="previewDocumentData && canEditDocument(previewDocumentData) && previewDocumentData.file_type !== 'asr_evidence'"
            :loading="reprocessing"
            @click="reprocessDocument"
          >重新处理</el-button>
          <el-button v-if="previewDocumentData && previewDocumentData.file_type !== 'asr_evidence'" type="primary" @click="downloadDocument(previewDocumentData)">下载原文件</el-button>
        </template>
      </template>
    </el-dialog>

    <el-table :data="store.documents" v-loading="store.loading" stripe border>
      <el-table-column prop="id" label="ID" width="60" />
      <el-table-column prop="original_filename" label="文件名" min-width="200" />
      <el-table-column prop="file_type" label="类型" width="80">
        <template #default="{ row }">
          <el-tag size="small">{{ row.file_type?.toUpperCase() }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="file_size" label="大小" width="100">
        <template #default="{ row }">{{ formatSize(row.file_size) }}</template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="关联会议" width="150">
        <template #default="{ row }">
          <router-link v-if="row.meeting_id" :to="'/meetings/' + row.meeting_id">{{ getMeetingTitle(row.meeting_id) }}</router-link>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column prop="department" label="部门" width="100">
        <template #default="{ row }">{{ row.department || '-' }}</template>
      </el-table-column>
      <el-table-column prop="created_at" label="上传时间" width="160">
        <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="180">
        <template #default="{ row }">
          <el-button size="small" @click="openDocument(row.id)">详情</el-button>
          <el-button v-if="canEditDocument(row)" size="small" @click="editDocument(row)">编辑</el-button>
          <el-button v-if="canEditDocument(row)" size="small" type="danger" @click="remove(row.id)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      style="margin-top:16px;justify-content:flex-end;display:flex"
      :total="store.total" :page-size="pageSize" :current-page="page"
      layout="total, prev, pager, next"
      @current-change="(p) => { page = p; load() }"
    />
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDocumentStore } from '@/stores/document'
import { fetchMeetingOption, fetchMeetingOptions } from '@/api/meetings'
import AgentScopeSelect from '@/components/AgentScopeSelect.vue'
import { documentApi } from '@/api/documents'
import { ElMessageBox, ElMessage } from 'element-plus'
import { config } from '@/config'
import { createDocumentTask, listDocumentTasks } from '@/api/tasks'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const user = useUserStore()
const canWrite = computed(() => ['admin', 'user'].includes(user.userInfo?.role))
const canEditDocument = (doc) =>
  canWrite.value && (user.userInfo.role === 'admin' || user.userInfo.id === doc.uploader_id)
const store = useDocumentStore()
const page = ref(1)
const pageSize = config.pagination.defaultPageSize
const uploading = ref(false)
const editing = ref(false)
const fileTypes = config.upload.allowedExtensions.map(ext => ext.replace('.', ''))

const maxFileCount = computed(() => config.upload.maxFileCount)
const acceptExtensions = computed(() => config.upload.allowedExtensions.join(','))
const filters = reactive({ keyword: '', file_type: '', status: '', meeting_id: undefined })
const meetingLabels = reactive(new Map())

const showUploadDialog = ref(false)
const uploadRef = ref()
const selectedFiles = ref([])
const fileList = ref([])
const uploadForm = reactive({ meeting_id: null, department: '' })

const showEditDialog = ref(false)
const editingDocument = ref(null)
const editForm = reactive({ meeting_id: null, department: '' })

const showPreviewDialog = ref(false)
const previewDocumentData = ref(null)
const previewError = ref('')
const editingContent = ref(false)
const contentDraft = ref('')
const savingContent = ref(false)
const relatedTasks = ref([])
const relatedTaskPageSize = 10
const relatedTaskPage = ref(1)
const relatedTaskTotal = ref(0)
const relatedTasksLoading = ref(false)
const reprocessing = ref(false)
const relatedTasksError = ref('')
let previewRequest = 0
const previewLoading = ref(false)

const statusType = (s) => ({ uploaded: 'info', parsed: 'success', failed: 'danger', index_failed: 'warning' }[s] || '')
const statusLabel = (s) => ({ uploaded: '已上传', parsed: '已解析', failed: '解析失败', index_failed: '索引失败' }[s] || s)
const formatDate = (d) => d ? new Date(d).toLocaleString('zh-CN') : '-'
const formatSize = (b) => {
  if (!b) return '-'
  if (b < 1024) return b + ' B'
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB'
  return (b / 1024 / 1024).toFixed(1) + ' MB'
}

function getMeetingTitle(meetingId) {
  if (!meetingId) return '-'
  return meetingLabels.get(meetingId) || `会议 #${meetingId}`
}

async function meetingPage(params) {
  const result = await fetchMeetingOptions(params)
  for (const item of result.data) meetingLabels.set(item.id, item.label)
  return result
}

function editableMeetingPage(params) {
  return meetingPage({ ...params, editable_only: true })
}

async function meetingItem(id) {
  const item = await fetchMeetingOption(id)
  meetingLabels.set(item.id, item.label)
  return item
}

function selectMeetingFilter(id) {
  filters.meeting_id = id
  return loadFirstPage()
}

function load() {
  const params = { page: page.value, page_size: pageSize }
  if (filters.keyword.trim()) params.keyword = filters.keyword.trim()
  if (filters.file_type) params.file_type = filters.file_type
  if (filters.status) params.status = filters.status
  if (filters.meeting_id) params.meeting_id = filters.meeting_id
  return store.fetchDocuments(params).catch(() => {})
}

function loadFirstPage() {
  page.value = 1
  return load()
}

function resetFilters() {
  Object.assign(filters, { keyword: '', file_type: '', status: '', meeting_id: undefined })
  return loadFirstPage()
}

function onFileChange(file) {
  const exists = selectedFiles.value.find(f => f.name === file.name && f.size === file.size)
  if (!exists) {
    selectedFiles.value.push(file.raw)
    fileList.value.push({ name: file.name, size: file.size })
  }
}

function onFileRemove(file) {
  selectedFiles.value = selectedFiles.value.filter(f => !(f.name === file.name && f.size === file.size))
  fileList.value = fileList.value.filter(f => !(f.name === file.name && f.size === file.size))
}

function clearUploadState() {
  selectedFiles.value = []
  fileList.value = []
  uploadForm.meeting_id = null
  uploadForm.department = ''
  if (uploadRef.value) {
    uploadRef.value.clearFiles()
  }
}

async function handleUploadConfirm() {
  if (selectedFiles.value.length === 0) {
    ElMessage.warning('请选择文件')
    return
  }
  uploading.value = true
  try {
    const fd = new FormData()
    if (selectedFiles.value.length > 1) {
      selectedFiles.value.forEach(file => {
        fd.append('files', file)
      })
    } else {
      fd.append('file', selectedFiles.value[0])
    }
    if (uploadForm.meeting_id) fd.append('meeting_id', uploadForm.meeting_id)
    if (uploadForm.department) fd.append('department', uploadForm.department)
    
    let result
    if (selectedFiles.value.length > 1) {
      result = await documentApi.batchUpload(fd)
    } else {
      result = await store.uploadDocument(fd)
    }
    
    if (selectedFiles.value.length > 1) {
      const successCount = result.data.success_count || 0
      const failCount = result.data.fail_count || 0
      if (successCount > 0) {
        ElMessage.success(`批量上传完成，成功 ${successCount} 个${failCount > 0 ? `，失败 ${failCount} 个` : ''}`)
      } else {
        ElMessage.error('批量上传失败')
      }
    } else {
      ElMessage.success('上传成功')
    }
    
    showUploadDialog.value = false
    clearUploadState()
    load()
  } catch (e) {
    ElMessage.error(e.message || '上传失败')
  } finally {
    uploading.value = false
  }
}

function handleUploadCancel() {
  showUploadDialog.value = false
  clearUploadState()
}

function editDocument(doc) {
  editingDocument.value = doc
  editForm.meeting_id = doc.meeting_id
  editForm.department = doc.department || ''
  showEditDialog.value = true
}

async function handleEditConfirm() {
  editing.value = true
  try {
    const data = { meeting_id: editForm.meeting_id ?? null }
    if (user.userInfo?.role === 'admin') data.department = editForm.department || null
    await documentApi.update(editingDocument.value.id, data)
    ElMessage.success('更新成功')
    showEditDialog.value = false
    load()
  } catch (e) {
    ElMessage.error(e.message || '更新失败')
  } finally {
    editing.value = false
  }
}

async function remove(id) {
  try {
    await ElMessageBox.confirm('确认删除该文档？', '提示', { type: 'warning' })
    await store.removeDocument(id)
    if (page.value > 1 && store.documents.length === 0) page.value--
    await load()
  } catch {
    // The confirmation may be cancelled. Request failures are shown by the interceptor.
  }
}

function openDocument(id) {
  return router.replace({ query: { ...route.query, document_id: id } })
}

function clearDocumentLink() {
  if (showPreviewDialog.value || !route.query.document_id) return
  const query = { ...route.query }
  delete query.document_id
  return router.replace({ query })
}

async function reprocessDocument() {
  const document = previewDocumentData.value
  const requestId = previewRequest
  if (!document || reprocessing.value || !canEditDocument(document)) return
  reprocessing.value = true
  try {
    const task = await createDocumentTask(document.id, null, true)
    if (requestId !== previewRequest) return
    if (task.status === 'publish_failed') {
      ElMessage.warning('任务发布失败，可在任务队列中重发')
    } else {
      ElMessage.success('已提交文档处理任务')
    }
    await loadRelatedTasks(document.id, requestId)
  } catch (error) {
    if (requestId !== previewRequest) return
    const detail = error.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '提交文档处理任务失败')
  } finally {
    reprocessing.value = false
  }
}

async function loadRelatedTasks(id, requestId, page = 1) {
  relatedTasksLoading.value = true
  relatedTasksError.value = ''
  try {
    const response = await listDocumentTasks(id, relatedTaskPageSize, (page - 1) * relatedTaskPageSize)
    if (requestId !== previewRequest) return
    relatedTasks.value = response.tasks
    relatedTaskTotal.value = response.total
    relatedTaskPage.value = page
  } catch {
    if (requestId === previewRequest) relatedTasksError.value = '加载处理任务失败'
  } finally {
    if (requestId === previewRequest) relatedTasksLoading.value = false
  }
}

watch(() => route.query.document_id, async (id) => {
  const requestId = ++previewRequest
  previewDocumentData.value = null
  relatedTasks.value = []
  relatedTaskPage.value = 1
  relatedTaskTotal.value = 0
  relatedTasksLoading.value = false
  relatedTasksError.value = ''
  previewError.value = ''
  editingContent.value = false
  previewLoading.value = false
  showPreviewDialog.value = typeof id === 'string' && /^\d+$/.test(id)
  if (!showPreviewDialog.value) return
  previewLoading.value = true
  try {
    const response = await documentApi.get(id)
    if (requestId !== previewRequest) return
    previewDocumentData.value = response.data
    loadRelatedTasks(response.data.id, requestId)
  } catch (error) {
    if (requestId === previewRequest) {
      previewError.value = error.response?.data?.message || '加载文档详情失败'
    }
  } finally {
    if (requestId === previewRequest) previewLoading.value = false
  }
}, { immediate: true })

function beginContentEdit() {
  contentDraft.value = previewDocumentData.value.content || ''
  editingContent.value = true
}

async function saveContent() {
  if (savingContent.value || !contentDraft.value.trim()) return
  const id = previewDocumentData.value.id
  savingContent.value = true
  try {
    const response = await documentApi.updateContent(id, contentDraft.value)
    if (previewDocumentData.value?.id === id) {
      previewDocumentData.value = response.data
      editingContent.value = false
    }
    if (response.data.status === 'index_failed') {
      ElMessage.warning('正文已保存，索引重建失败')
    } else {
      ElMessage.success('正文已保存')
    }
    await load()
  } catch {
    // Keep the draft and allow another attempt.
  } finally {
    savingContent.value = false
  }
}

async function downloadDocument(doc) {
  try {
    const blob = await documentApi.download(doc.id)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = doc.original_filename
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch {
    // Request failures are shown by the interceptor.
  }
}

onMounted(() => {
  load()
  void meetingPage({ page: 1, page_size: 100 }).catch(() => {})
})
</script>

<style scoped>
.document-task-list {
  margin: 0;
  padding-inline-start: 1em;
  overflow-wrap: anywhere;
}

.document-content {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.75;
  font: inherit;
}
</style>
