<template>
  <div v-loading="loading">
    <el-page-header @back="$router.back()" style="margin-bottom:16px">
      <template #content><span>{{ meeting?.title }}</span></template>
      <template v-if="meeting" #extra>
        <el-button @click="$router.push({ path: '/query', query: { meeting_id: meeting.id } })">问本场会议</el-button>
        <el-button v-if="meeting.can_edit" @click="$router.push(`/meetings/${meeting.id}/edit`)">编辑会议</el-button>
        <el-button :loading="exporting === 'markdown'" :disabled="exporting === 'csv'"
          @click="downloadMeetingResult('markdown')">导出纪要</el-button>
        <el-button :loading="exporting === 'csv'" :disabled="exporting === 'markdown'"
          @click="downloadMeetingResult('csv')">导出待办</el-button>
      </template>
    </el-page-header>

    <el-row :gutter="16" v-if="meeting">
      <el-col :span="16">
        <el-card style="margin-bottom:16px">
          <template #header>
            <div style="display:flex;justify-content:space-between;align-items:center">
              <span>基本信息</span>
              <el-button 
                v-if="meeting.can_edit"
                type="primary" 
                size="small" 
                @click="processMeeting"
                :loading="processing"
                :disabled="audioRunning"
              >
                <el-icon><Cpu /></el-icon>
                生成 AI 草稿
              </el-button>
            </div>
          </template>
          <el-descriptions :column="2" border>
            <el-descriptions-item label="状态">
              <el-tag :type="statusType(meeting.status)">{{ statusLabel(meeting.status) }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item v-if="meeting.transcript_status" label="音频证据">
              <el-tag :type="transcriptStatusType(meeting.transcript_status)">
                {{ transcriptStatusLabel(meeting.transcript_status) }}
              </el-tag>
              <span v-if="meeting.transcript_revision" style="margin-left:8px;color:#666">
                v{{ meeting.transcript_revision }}
              </span>
              <el-button v-if="meeting.can_edit && !audioRunning" size="small" link type="primary" @click="$router.push(`/meetings/${meeting.id}/edit`)">修订转写</el-button>
            </el-descriptions-item>
            <el-descriptions-item v-if="indexStatus && (indexStatus.status !== 'not_created' || canRetryIndex)" label="原文索引">
              <el-tag :type="indexTag(indexStatus.status)">{{ indexLabel(indexStatus.status) }}</el-tag>
              <span v-if="indexStatus.chunk_count" style="margin-left:8px">{{ indexStatus.chunk_count }} 个分块</span>
              <el-button v-if="meeting.can_edit && indexStatus.task_id" link type="primary" size="small" @click="$router.push({ path: '/tasks', query: { task_id: indexStatus.task_id } })">查看索引任务</el-button>
              <el-button v-if="canRetryIndex" link type="primary" size="small" :loading="retryingIndex" @click="retryTranscriptIndex">恢复索引</el-button>
            </el-descriptions-item>
            <el-descriptions-item label="类型">{{ meeting.meeting_type }}</el-descriptions-item>
            <el-descriptions-item label="组织者">{{ meeting.organizer_name || '-' }}</el-descriptions-item>
            <el-descriptions-item label="部门">{{ meeting.department || '-' }}</el-descriptions-item>
            <el-descriptions-item label="地点">{{ meeting.location || '-' }}</el-descriptions-item>
            <el-descriptions-item label="参会人员">{{ meeting.participants || '-' }}</el-descriptions-item>
            <el-descriptions-item label="开始时间">{{ formatDate(meeting.start_time) }}</el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ formatDate(meeting.created_at) }}</el-descriptions-item>
          </el-descriptions>
          <div v-if="meeting.can_edit" style="margin-top:12px">
            <el-upload
              v-if="audioEnabled && !audioRunning && !candidateRunning"
              accept=".wav"
              :show-file-list="false"
              :auto-upload="false"
              :on-change="uploadAudio"
            >
              <el-button :loading="audioUploading">{{ hasTranscript ? '上传 WAV 替换候选' : '上传 WAV 转写' }}</el-button>
            </el-upload>
            <el-button v-if="audioTaskId" size="small" link type="primary" @click="$router.push({ path: '/tasks', query: { task_id: audioTaskId } })">查看转写任务</el-button>
          </div>
        </el-card>

        <el-card v-if="meeting.can_edit && audioCandidate" style="margin-bottom:16px">
          <template #header>WAV 替换候选</template>
          <p>{{ audioCandidate.source_filename }} · {{ candidateStatusLabel }}</p>
          <template v-if="audioCandidate.status === 'ready'">
            <p v-if="audioCandidate.security?.quarantined_segment_count">
              已隔离 {{ audioCandidate.security.quarantined_segment_count }} 个片段。
            </p>
            <pre class="candidate-transcript">{{ audioCandidate.transcript }}</pre>
            <el-button type="primary" :loading="applyingCandidate" :disabled="discardingCandidate" @click="confirmAudioCandidate">
              确认替换会议原文
            </el-button>
          </template>
          <el-button v-if="!candidateRunning" :disabled="applyingCandidate" :loading="discardingCandidate" @click="discardAudioCandidate">
            丢弃候选
          </el-button>
          <el-button link type="primary" @click="$router.push({ path: '/tasks', query: { task_id: audioCandidate.task_id } })">
            查看候选任务
          </el-button>
        </el-card>

        <el-card v-if="meeting.raw_transcript" style="margin-bottom:16px">
          <template #header>会议原文</template>
          <pre style="white-space:pre-wrap;font-size:13px;line-height:1.6;max-height:400px;overflow-y:auto">{{ meeting.raw_transcript }}</pre>
        </el-card>

        <el-card v-if="meeting.summary || meeting.minutes">
          <template #header>
            会议纪要
            <el-button v-if="meeting.can_edit && !audioRunning" link type="primary" :disabled="processing || savingDraft" @click="editSavedResult">
              编辑整理结果
            </el-button>
          </template>
          <div v-if="meeting.summary"><strong>摘要：</strong><p>{{ meeting.summary }}</p></div>
          <div v-if="meeting.minutes"><strong>纪要：</strong><pre style="white-space:pre-wrap;font-size:13px">{{ meeting.minutes }}</pre></div>
          <template v-if="savedDraft?.constraints?.length">
            <h4>约束</h4>
            <ul><li v-for="(item, i) in savedDraft.constraints" :key="i">{{ item.content }}</li></ul>
          </template>
          <template v-if="savedDraft?.controversies?.length">
            <h4>争议</h4>
            <ul><li v-for="(item, i) in savedDraft.controversies" :key="i">{{ item.topic }} · {{ item.description }}</li></ul>
          </template>
        </el-card>

        <el-card style="margin-top:16px">
          <template #header>
            <div style="display:flex;justify-content:space-between;align-items:center">
              <span>发言记录</span>
              <div v-if="meeting.can_edit">
                <el-button size="small" @click="showBulkDialog = true">批量录入</el-button>
                <el-button size="small" type="primary" @click="resetSpeechForm(); showSpeechDialog = true">新增</el-button>
              </div>
            </div>
          </template>
          <div v-if="speeches.length === 0" style="color:#999;text-align:center;padding:20px">暂无发言记录</div>
          <div
            v-for="s in speeches"
            :key="s.id"
            :style="{
              marginBottom: '12px',
              padding: '8px',
              background: s.security_status === 'quarantined' ? '#fff2f0' : '#f9f9f9',
              borderRadius: '4px',
            }"
          >
            <div style="display:flex;justify-content:space-between;align-items:flex-start">
              <div style="flex:1">
                <div style="font-weight:600;color:#409eff;margin-bottom:4px">
                  {{ s.speaker_name }}
                  <el-tag
                    v-if="s.source_type?.startsWith('asr')"
                    :type="speechSecurityType(s.security_status)"
                    size="small"
                    style="margin-left:6px"
                  >
                    {{ speechSecurityLabel(s.security_status) }}
                  </el-tag>
                </div>
                <div style="font-size:13px">{{ s.content }}</div>
                <div v-if="s.security_status === 'quarantined'" style="font-size:12px;color:#f56c6c;margin-top:4px">
                  该片段保留供人工核对，但不会进入 Agent 或 RAG。
                </div>
              </div>
              <div v-if="meeting.can_edit" style="margin-left:8px">
                <el-button size="small" @click="editSpeech(s)">编辑</el-button>
                <el-button size="small" type="danger" @click="deleteSpeech(s.id)">删除</el-button>
              </div>
            </div>
          </div>
        </el-card>
      </el-col>

      <el-col :span="8">
        <el-card>
          <template #header>
            <div style="display:flex;justify-content:space-between;align-items:center">
              <span>待办事项</span>
              <div>
                <router-link :to="{ path: '/todos', query: { meeting_id: meeting.id } }">查看全部</router-link>
                <el-button v-if="meeting.can_edit" size="small" type="primary" @click="showTodoDialog = true">新增</el-button>
              </div>
            </div>
          </template>
          <div v-if="todos.length === 0 && !todosLoading" style="color:#999;text-align:center;padding:20px">暂无待办</div>
          <div v-for="t in todos" :key="t.id" style="margin-bottom:8px;padding:8px;border:1px solid #eee;border-radius:4px">
            <div style="display:flex;justify-content:space-between">
              <span :style="t.status==='done'?'text-decoration:line-through;color:#999':''">{{ t.title }}</span>
              <el-tag :type="priorityType(t.priority)" size="small">{{ t.priority }}</el-tag>
            </div>
            <div style="font-size:12px;color:#999;margin-top:4px">
              {{ t.assignee_name || '未分配' }} · {{ statusLabel2(t.status) }}
            </div>
            <div v-if="t.can_edit" style="margin-top:6px">
              <el-button size="small" @click="markDone(t)" :disabled="t.status==='done'">完成</el-button>
              <el-button size="small" type="danger" @click="removeTodo(t.id)">删除</el-button>
            </div>
          </div>
          <el-pagination v-if="todoTotal > todoPageSize" layout="prev, pager, next" small
            :total="todoTotal" :page-size="todoPageSize" :current-page="todoPage"
            :disabled="todosLoading" @current-change="changeTodoPage" />
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="showTodoDialog" title="新增待办" width="400px">
      <el-form :model="todoForm" label-width="80px">
        <el-form-item label="标题"><el-input v-model="todoForm.title" /></el-form-item>
        <el-form-item label="负责人"><el-input v-model="todoForm.assignee_name" /></el-form-item>
        <el-form-item label="优先级">
          <el-select v-model="todoForm.priority">
            <el-option label="高" value="high" /><el-option label="中" value="medium" /><el-option label="低" value="low" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showTodoDialog = false">取消</el-button>
        <el-button type="primary" @click="addTodo">确定</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showSpeechDialog" :title="editingSpeech ? '编辑发言' : '新增发言'" width="500px">
      <el-form :model="speechForm" label-width="80px">
        <el-form-item label="发言人"><el-input v-model="speechForm.speaker_name" /></el-form-item>
        <el-form-item label="内容"><el-input v-model="speechForm.content" type="textarea" :rows="5" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showSpeechDialog = false">取消</el-button>
        <el-button type="primary" @click="saveSpeech">确定</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showBulkDialog" title="批量录入发言" width="min(560px, 92vw)">
      <p>每行输入一条发言，格式为「发言人：发言内容」。</p>
      <el-input v-model="bulkSpeeches" aria-label="批量发言文本" type="textarea" :rows="8" />
      <template #footer>
        <el-button @click="showBulkDialog = false">取消</el-button>
        <el-button type="primary" :loading="bulkSaving" @click="saveBulk">保存发言</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showDraftDialog" :title="editVersion ? '编辑整理结果' : '核对 AI 草稿'" width="min(820px, 92vw)">
      <el-form v-if="draft" label-position="top">
        <el-alert v-if="draft.evidence_limited" :closable="false" type="info" title="AI 使用了部分会议证据，请对照原文核对草稿。" />
        <el-form-item label="会议纪要">
          <el-input v-model="draft.minutes.content" type="textarea" :rows="7" />
          <small v-if="draft.minutes.source_id">来源 {{ sourceLabel(draft.minutes.source_id) }}</small>
        </el-form-item>
        <div v-if="!editVersion" class="draft-section">
          <h3>待办事项</h3>
          <el-button size="small" @click="draft.todos.push({ content: '', assignee: '', deadline: '', priority: 'medium' })">添加待办</el-button>
        </div>
        <el-card v-for="(todo, i) in draft.todos" :key="i" shadow="never" class="draft-item">
          <el-form-item label="待办内容"><el-input v-model="todo.content" maxlength="256" /></el-form-item>
          <el-row :gutter="12">
            <el-col :span="8"><el-form-item label="负责人"><el-input v-model="todo.assignee" maxlength="64" /></el-form-item></el-col>
            <el-col :span="8"><el-form-item label="截止时间"><el-input v-model="todo.deadline" placeholder="YYYY-MM-DD" /></el-form-item></el-col>
            <el-col :span="8">
              <el-form-item label="优先级">
                <el-select v-model="todo.priority">
                  <el-option label="待确认" value="unknown" />
                  <el-option label="高" value="high" />
                  <el-option label="中" value="medium" />
                  <el-option label="低" value="low" />
                </el-select>
              </el-form-item>
            </el-col>
          </el-row>
          <small v-if="todo.source_id">来源 {{ sourceLabel(todo.source_id) }}</small>
          <el-button link type="danger" @click="draft.todos.splice(i, 1)">移除</el-button>
        </el-card>
        <div class="draft-section">
          <h3>约束</h3>
          <el-button size="small" @click="draft.constraints.push({ content: '' })">添加约束</el-button>
        </div>
        <el-card v-for="(constraint, i) in draft.constraints" :key="i" shadow="never" class="draft-item">
          <el-input v-model="constraint.content" :aria-label="`约束 ${i + 1}`" type="textarea" maxlength="2000" />
          <small v-if="constraint.source_id">来源 {{ sourceLabel(constraint.source_id) }}</small>
          <el-button link type="danger" @click="draft.constraints.splice(i, 1)">移除</el-button>
        </el-card>
        <div class="draft-section">
          <h3>争议</h3>
          <el-button size="small" @click="draft.controversies.push({ topic: '', description: '', resolved: false })">添加争议</el-button>
        </div>
        <el-card v-for="(item, i) in draft.controversies" :key="i" shadow="never" class="draft-item">
          <el-form-item label="主题"><el-input v-model="item.topic" /></el-form-item>
          <el-form-item label="争议内容"><el-input v-model="item.description" type="textarea" /></el-form-item>
          <el-checkbox v-model="item.resolved">已解决</el-checkbox>
          <small v-if="item.source_id">来源 {{ sourceLabel(item.source_id) }}</small>
          <el-button link type="danger" @click="draft.controversies.splice(i, 1)">移除</el-button>
        </el-card>
      </el-form>
      <template #footer>
        <el-button @click="showDraftDialog = false">关闭</el-button>
        <el-button type="primary" :loading="savingDraft" @click="saveDraft">确认并保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { meetingApi } from '@/api/meetings'
import { todoApi } from '@/api/todos'
import { createAudioTask, getAudioAvailability } from '@/api/tasks'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Cpu } from '@element-plus/icons-vue'

const route = useRoute()
const meeting = ref(null)
const speeches = ref([])
const todos = ref([])
const todoPage = ref(1)
const todoPageSize = 10
const todoTotal = ref(0)
const todosLoading = ref(false)
let todoRequest = 0
const loading = ref(false)
const exporting = ref('')
const processing = ref(false)
const showDraftDialog = ref(false)
const editVersion = ref(null)
const draft = ref(null)
const savingDraft = ref(false)
const indexStatus = ref(null)
const audioEnabled = ref(false)
const audioUploading = ref(false)
const retryingIndex = ref(false)
const audioCandidate = ref(null)
const applyingCandidate = ref(false)
const discardingCandidate = ref(false)
const hasTranscript = computed(() => Boolean(
  meeting.value?.raw_transcript || meeting.value?.transcript_metadata?.task_id,
))
const candidateRunning = computed(() => ['pending', 'processing', 'retrying'].includes(audioCandidate.value?.status))
const candidateStatusLabel = computed(() => ({
  pending: '等待转写',
  processing: '转写中',
  retrying: '等待重试',
  ready: '待核对与确认',
  stale: '会议原文已更新，请重新上传 WAV',
  cancelled: '已取消',
  publish_failed: '提交失败，可在任务队列重试发布',
  failed: '转写失败，原证据已保留',
  dead_letter: '转写失败，原证据已保留',
  untracked: '任务记录已失效，请重新上传 WAV',
}[audioCandidate.value?.status] || audioCandidate.value?.status))
const audioRunning = computed(() => ['pending', 'processing'].includes(meeting.value?.transcript_status))
const canRetryIndex = computed(() => meeting.value?.can_edit && meeting.value?.raw_transcript?.trim() && !audioRunning.value &&
  ['failed', 'publish_failed', 'dead_letter', 'cancelled', 'rebuild_required', 'untracked', 'unavailable', 'not_created'].includes(indexStatus.value?.status))
const audioTaskId = computed(() => {
  const metadata = meeting.value?.transcript_metadata
  return metadata?.ingestion?.task_id || metadata?.task_id
})
const savedDraft = computed(() => meeting.value?.transcript_metadata?.structured_draft)
let timer
let active = false

// 待办相关
const showTodoDialog = ref(false)
const todoForm = reactive({ title: '', assignee_name: '', priority: 'medium' })

// 发言相关
const showSpeechDialog = ref(false)
const editingSpeech = ref(null)
const speechForm = reactive({ speaker_name: '', content: '' })
const showBulkDialog = ref(false)
const bulkSpeeches = ref('')
const bulkSaving = ref(false)

const statusType = (s) => ({ draft: 'info', processing: 'warning', completed: 'success', archived: '' }[s] || 'info')
const statusLabel = (s) => ({ draft: '草稿', processing: '处理中', completed: '已完成', archived: '已归档' }[s] || s)
const transcriptStatusType = (s) => ({ pending: 'info', processing: 'warning', completed: 'success', failed: 'danger' }[s] || 'info')
const transcriptStatusLabel = (s) => ({ pending: '等待转写', processing: '转写中', completed: '证据已生成', failed: '转写失败' }[s] || s)
const speechSecurityType = (s) => ({ passed: 'success', warning: 'warning', quarantined: 'danger' }[s] || 'info')
const speechSecurityLabel = (s) => ({ passed: 'ASR 已检查', warning: 'ASR 待复核', quarantined: 'ASR 已隔离' }[s] || 'ASR 待复核')
const statusLabel2 = (s) => ({ pending: '待处理', in_progress: '进行中', done: '已完成', cancelled: '已取消' }[s] || s)
const priorityType = (p) => ({ high: 'danger', medium: 'warning', low: 'info' }[p] || '')
const formatDate = (d) => d ? new Date(d).toLocaleString('zh-CN') : '-'
const indexLabel = (status) => ({
  pending: '待索引', queued: '等待处理', processing: '索引中', indexed: '已索引',
  failed: '索引失败', publish_failed: '提交失败', rebuild_required: '待重建',
  cancelled: '已取消', untracked: '无索引记录', unavailable: '索引状态不可用',
  not_created: '未创建索引', dead_letter: '重试耗尽', retrying: '等待重试',
}[status] || status)
const indexTag = (status) => ({
  indexed: 'success', failed: 'danger', publish_failed: 'danger', rebuild_required: 'warning',
  processing: 'warning',
}[status] || 'info')

function sourceLabel(sourceId) {
  const [type, id] = sourceId.split(':')
  if (type === 'transcript') return '本场会议原文'
  if (type === 'speech') {
    const speech = speeches.value.find(item => String(item.id) === id)
    return speech ? `${speech.speaker_name} · 发言 #${id}` : `发言 #${id}`
  }
  return `附件 #${id}`
}

async function load() {
  loading.value = true
  try {
    const id = route.params.id
    const [mRes, sRes] = await Promise.all([
      meetingApi.get(id),
      meetingApi.listSpeeches(id),
      loadTodos(id),
    ])
    if (id !== route.params.id) return
    meeting.value = mRes.data
    speeches.value = sRes.data || []
    await Promise.all([refreshIndex(id), refreshAudioCandidate(id)])
  } finally {
    loading.value = false
  }
}

async function downloadMeetingResult(format) {
  if (!meeting.value || exporting.value) return
  const { id, title } = meeting.value
  exporting.value = format
  try {
    const blob = await meetingApi.exportResults(id, format)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const safeTitle = title.slice(0, 80).replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    link.download = `${safeTitle}-${id}.${format === 'csv' ? 'csv' : 'md'}`
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch {
    // The request interceptor displays the download error.
  } finally {
    exporting.value = ''
  }
}

async function loadTodos(id = route.params.id) {
  const request = ++todoRequest
  todosLoading.value = true
  try {
    const result = await todoApi.list({ meeting_id: id, page: todoPage.value, page_size: todoPageSize })
    if (request !== todoRequest || id !== route.params.id) return
    todoTotal.value = result.total || 0
    const last = Math.max(1, Math.ceil(todoTotal.value / todoPageSize))
    if (todoPage.value > last) {
      todoPage.value = last
      return await loadTodos(id)
    }
    todos.value = result.data || []
  } finally {
    if (request === todoRequest) todosLoading.value = false
  }
}

function changeTodoPage(page) {
  if (todoPage.value === page) return
  todoPage.value = page
  return loadTodos()
}

async function refreshIndex(id) {
  try {
    const res = await meetingApi.getTranscriptIndex(id)
    if (id === route.params.id) indexStatus.value = res.data
  } catch {
    if (id === route.params.id) indexStatus.value = null
  }
}

async function retryTranscriptIndex() {
  if (!canRetryIndex.value || retryingIndex.value) return
  const id = route.params.id
  retryingIndex.value = true
  try {
    const response = await meetingApi.retryTranscriptIndex(id)
    if (id !== route.params.id) return
    indexStatus.value = response.data
    if (response.data.status === 'publish_failed') {
      ElMessage.warning('索引任务发布失败，可再次恢复')
    } else {
      ElMessage.success(response.data.status === 'indexed' ? '原文已索引' : '已提交索引任务')
    }
    schedulePoll()
  } catch {
    if (id === route.params.id) await refreshIndex(id)
  } finally {
    retryingIndex.value = false
  }
}

async function refreshAudioCandidate(id) {
  if (!meeting.value?.can_edit) return
  try {
    const res = await meetingApi.getAudioCandidate(id)
    if (id === route.params.id) audioCandidate.value = res.data
  } catch {
    // Keep the last preview available during a temporary polling failure.
  }
}

function schedulePoll() {
  clearTimeout(timer)
  if (!active || !meeting.value) return
  if (!audioRunning.value && !candidateRunning.value &&
    !['pending', 'queued', 'processing', 'retrying'].includes(indexStatus.value?.status)) return
  timer = setTimeout(async () => {
    const id = route.params.id
    try {
      if (audioRunning.value) {
        const result = await meetingApi.get(id)
        if (id !== route.params.id) return
        if (result.data.transcript_status !== meeting.value.transcript_status) {
          await load()
        } else {
          meeting.value = result.data
        }
      } else {
        await Promise.all([refreshIndex(id), refreshAudioCandidate(id)])
      }
    } catch {
      // A later poll can recover from a temporary network failure.
    } finally {
      if (id === route.params.id) schedulePoll()
    }
  }, 2500)
}

async function uploadAudio(file) {
  if (audioUploading.value || !file.raw) return
  if (!/\.wav$/i.test(file.raw.name)) return ElMessage.warning('请选择 WAV 文件')
  audioUploading.value = true
  try {
    const id = route.params.id
    const fd = new FormData()
    fd.append('file', file.raw)
    fd.append('meeting_id', id)
    const task = await createAudioTask(fd, globalThis.crypto?.randomUUID?.())
    if (task.status === 'publish_failed') {
      ElMessage.warning('转写任务提交失败，可在任务队列重试发布')
    } else {
      ElMessage.success(hasTranscript.value ? '已提交 WAV 替换候选' : '已提交 WAV 转写')
    }
    await load()
    schedulePoll()
  } finally {
    audioUploading.value = false
  }
}

async function confirmAudioCandidate() {
  if (applyingCandidate.value || discardingCandidate.value || audioCandidate.value?.status !== 'ready') return
  const id = route.params.id
  const taskId = audioCandidate.value.task_id
  try {
    await ElMessageBox.confirm('确认后将使用此 WAV 候选替换会议原文、转写发言和检索索引。', '确认替换 WAV 证据', {
      confirmButtonText: '应用替换',
      cancelButtonText: '返回核对',
      type: 'warning',
    })
  } catch {
    return
  }
  if (id !== route.params.id || audioCandidate.value?.task_id !== taskId || discardingCandidate.value) return
  applyingCandidate.value = true
  try {
    await meetingApi.applyAudioCandidate(id, taskId)
    if (id === route.params.id) {
      await load()
      ElMessage.success('已替换 WAV 证据')
    }
  } catch {
    if (id === route.params.id) await load()
  } finally {
    applyingCandidate.value = false
  }
}

async function discardAudioCandidate() {
  if (applyingCandidate.value || discardingCandidate.value || candidateRunning.value || !audioCandidate.value) return
  const id = route.params.id
  const taskId = audioCandidate.value.task_id
  try {
    await ElMessageBox.confirm('丢弃此候选转写？当前会议原文和索引会保留。', '丢弃 WAV 候选', {
      confirmButtonText: '丢弃',
      cancelButtonText: '返回',
      type: 'warning',
    })
  } catch {
    return
  }
  if (id !== route.params.id || audioCandidate.value?.task_id !== taskId || applyingCandidate.value) return
  discardingCandidate.value = true
  try {
    await meetingApi.discardAudioCandidate(id, taskId)
    if (id === route.params.id) {
      await load()
      ElMessage.success('已丢弃 WAV 候选')
    }
  } catch {
    if (id === route.params.id) await load()
  } finally {
    discardingCandidate.value = false
  }
}

// 待办功能
async function addTodo() {
  if (!todoForm.title) return ElMessage.warning('请输入标题')
  await todoApi.create({ ...todoForm, meeting_id: Number(route.params.id) })
  showTodoDialog.value = false
  todoForm.title = ''; todoForm.assignee_name = ''; todoForm.priority = 'medium'
  todoPage.value = 1
  await loadTodos()
  ElMessage.success('添加成功')
}

async function markDone(t) {
  await todoApi.update(t.id, { status: 'done' })
  t.status = 'done'
}

async function removeTodo(id) {
  await ElMessageBox.confirm('确认删除该待办？', '提示', { type: 'warning' })
  await todoApi.remove(id)
  await loadTodos()
}

// 发言功能
function editSpeech(s) {
  editingSpeech.value = s
  speechForm.speaker_name = s.speaker_name
  speechForm.content = s.content
  showSpeechDialog.value = true
}

async function saveSpeech() {
  if (!speechForm.speaker_name || !speechForm.content) {
    return ElMessage.warning('请填写完整信息')
  }
  
  try {
    if (editingSpeech.value) {
      await meetingApi.updateSpeech(
        Number(route.params.id), 
        editingSpeech.value.id, 
        speechForm
      )
      ElMessage.success('更新成功')
    } else {
      await meetingApi.createSpeech(Number(route.params.id), speechForm)
      ElMessage.success('添加成功')
    }
    showSpeechDialog.value = false
    resetSpeechForm()
    await load()
  } catch (e) {
    ElMessage.error(e.message || '操作失败')
  }
}

async function deleteSpeech(id) {
  await ElMessageBox.confirm('确认删除该发言记录？', '提示', { type: 'warning' })
  await meetingApi.deleteSpeech(Number(route.params.id), id)
  await load()
  ElMessage.success('删除成功')
}

function resetSpeechForm() {
  editingSpeech.value = null
  speechForm.speaker_name = ''
  speechForm.content = ''
}

async function saveBulk() {
  const records = []
  const lines = bulkSpeeches.value.split(/\r?\n/)
  for (const [index, line] of lines.entries()) {
    if (!line.trim()) continue
    const divider = line.search(/[:：]/)
    const speaker = line.slice(0, divider).trim()
    const content = line.slice(divider + 1).trim()
    if (divider < 1 || !speaker || speaker.length > 64 || !content) {
      return ElMessage.warning(`请检查第 ${index + 1} 行的发言人和内容（发言人最多 64 字）`)
    }
    records.push({ speaker_name: speaker, content })
  }
  if (!records.length) return ElMessage.warning('请输入至少一条发言')
  if (records.length > 200) return ElMessage.warning('每次最多录入 200 条发言')
  bulkSaving.value = true
  try {
    await meetingApi.bulkCreateSpeeches(route.params.id, records)
    showBulkDialog.value = false
    bulkSpeeches.value = ''
    await load()
    ElMessage.success('发言已录入')
  } finally {
    bulkSaving.value = false
  }
}

async function processMeeting() {
  processing.value = true
  try {
    const id = route.params.id
    const result = await meetingApi.process(id)
    if (id !== route.params.id) return
    editVersion.value = null
    draft.value = result.data
    showDraftDialog.value = true
  } finally {
    processing.value = false
  }
}

function editSavedResult() {
  editVersion.value = meeting.value.updated_at
  draft.value = {
    minutes: { content: meeting.value.minutes || '' },
    todos: [],
    constraints: (savedDraft.value?.constraints || []).map(item => ({ content: item.content })),
    controversies: (savedDraft.value?.controversies || []).map(item => ({
      topic: item.topic, description: item.description || '', resolved: Boolean(item.resolved),
    })),
  }
  showDraftDialog.value = true
}

async function saveDraft() {
  if (savingDraft.value) return
  if (!draft.value?.minutes.content.trim() ||
      draft.value.todos.some(item => !item.content.trim()) ||
      draft.value.constraints.some(item => !item.content.trim()) ||
      draft.value.controversies.some(item => !item.topic.trim())) {
    return ElMessage.warning('请补齐纪要、待办内容、约束和争议主题，或移除空白项')
  }
  savingDraft.value = true
  try {
    const id = route.params.id
    if (editVersion.value) {
      await meetingApi.reviseResult(id, {
        expected_updated_at: editVersion.value,
        minutes: draft.value.minutes.content,
        constraints: draft.value.constraints,
        controversies: draft.value.controversies,
      })
    } else {
      await meetingApi.saveDraft(id, draft.value)
    }
    if (id !== route.params.id) return
    showDraftDialog.value = false
    draft.value = null
    await load()
    ElMessage.success('会议整理结果已保存')
  } finally {
    savingDraft.value = false
  }
}

async function loadRoute() {
  todoPage.value = 1
  todoTotal.value = 0
  todos.value = []
  indexStatus.value = null
  audioCandidate.value = null
  showDraftDialog.value = false
  await load()
  schedulePoll()
}

onMounted(() => {
  active = true
  loadRoute()
  getAudioAvailability()
    .then(result => { audioEnabled.value = result.data.enabled })
    .catch(() => { audioEnabled.value = false })
})
watch(() => route.params.id, (id) => {
  if (id) loadRoute()
})
onUnmounted(() => {
  active = false
  clearTimeout(timer)
})
</script>

<style scoped>
.draft-section {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.draft-item {
  margin-bottom: 12px;
}

.candidate-transcript {
  white-space: pre-wrap;
  max-height: 320px;
  overflow-y: auto;
}
</style>
