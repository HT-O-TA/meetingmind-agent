<template>
  <div>
    <el-card style="max-width:900px;margin:0 auto">
      <template #header>
        <span style="font-size:16px;font-weight:600">智能查询</span>
        <span style="font-size:13px;color:#666;margin-left:16px">基于 RAG 的 AI 问答</span>
      </template>
      <p style="color:#666;margin-bottom:16px">输入问题，AI 将从会议记录和文档库中检索相关内容并生成回答</p>

      <el-input
        v-model="query"
        type="textarea"
        :rows="3"
        placeholder="例如：上次项目会议的结论是什么？"
        style="margin-bottom:12px"
      />
      <el-button type="primary" :loading="searchLoading" @click="search">查询</el-button>
      <el-button v-if="searchLoading" @click="stopSearch">停止</el-button>
      <p v-if="meetingId">检索范围：会议 {{ meetingId }}</p>
      <p v-if="statusMessage" role="status">{{ statusMessage }}</p>

      <!-- AI 回答区域 -->
      <div v-if="aiAnswer" style="margin-top:24px">
        <div style="font-weight:600;margin-bottom:12px">AI 回答</div>
        <el-card style="background:#e8f4ff;border:1px solid #409eff" shadow="never">
          <div style="font-size:14px;line-height:1.8;white-space:pre-wrap">{{ aiAnswer }}</div>
        </el-card>
        <el-button :loading="sendingFeedback" :disabled="feedbackSent" @click="sendFeedback">
          {{ feedbackSent ? '已提交反馈' : '反馈此回答' }}
        </el-button>
      </div>

      <!-- 检索结果区域 -->
      <div v-if="searchResults.length" style="margin-top:24px">
        <div style="font-weight:600;margin-bottom:12px">参考信息 ({{ searchResults.length }})</div>
        <el-card
          v-for="(r, i) in searchResults"
          :key="i"
          style="margin-bottom:12px;background:#f9f9f9"
          shadow="never"
        >
          <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px">
            <div>
              <el-tag v-if="Number.isFinite(r.similarity)" size="small" :type="getSimilarityType(r.similarity)">
                相似度: {{ (r.similarity * 100).toFixed(1) }}%
              </el-tag>
              <el-tag v-if="r.document_id" size="small" style="margin-left:8px" type="info">
                文档ID: {{ r.document_id }}
              </el-tag>
              <el-tag v-if="r.meeting_id" size="small" style="margin-left:8px" type="success">
                会议ID: {{ r.meeting_id }}
              </el-tag>
              <el-tag v-if="r.department" size="small" style="margin-left:8px">
                {{ r.department }}
              </el-tag>
            </div>
            <el-button v-if="r.document_id || r.meeting_id" link type="primary" @click="openSource(r, i)">
              查看原文 [{{ i + 1 }}]
            </el-button>
            <span v-else style="font-size:12px;color:#777">[{{ i + 1 }}]</span>
          </div>
          <div style="font-size:13px;line-height:1.7">
            <template v-if="highlights[i]">{{ highlights[i].before }}<mark>{{ highlights[i].quote }}</mark>{{ highlights[i].after }}</template>
            <template v-else>{{ r.chunk_text || r.content }}</template>
          </div>
          <small v-if="highlights[i]?.normalized">近似定位</small>
        </el-card>
      </div>

      <el-empty v-else-if="searched && !aiAnswer" description="未找到相关内容" style="margin-top:24px" />
    </el-card>
    <CitationSourceDrawer ref="sourceDrawer" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ragApi } from '@/api/rag'
import { submitFeedback } from '@/api/feedback'
import { ElMessage, ElMessageBox } from 'element-plus'
import CitationSourceDrawer from '@/components/CitationSourceDrawer.vue'
import { checkedHighlight } from '@/utils/citationHighlight'

const query = ref('')
const aiAnswer = ref('')
const searchResults = ref([])
const highlights = ref({})
const sourceDrawer = ref(null)
const answerCitations = ref({})
const searchLoading = ref(false)
const searched = ref(false)
const statusMessage = ref('')
const sendingFeedback = ref(false)
const feedbackSent = ref(false)
const answeredQuestion = ref('')
const answerId = ref(null)
let controller
const route = useRoute()
const meetingId = computed(() => {
  const raw = route.query.meeting_id
  if (typeof raw !== 'string' || !/^\d+$/.test(raw)) return null
  const value = Number(raw)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})

function resetResult() {
  searched.value = false
  aiAnswer.value = ''
  searchResults.value = []
  highlights.value = {}
  answerCitations.value = {}
  feedbackSent.value = false
  answerId.value = null
}

function openSource(chunk, index) {
  sourceDrawer.value?.open({
    document_id: chunk.document_id,
    meeting_id: chunk.meeting_id,
    chunk_id: chunk.chunk_id || chunk.id,
    anchor: answerCitations.value[index]?.anchor,
  })
}

async function search() {
  const question = query.value.trim()
  if (!question) return ElMessage.warning('请输入查询内容')
  if (searchLoading.value || sendingFeedback.value) return
  if (route.query.meeting_id !== undefined && !meetingId.value) {
    statusMessage.value = '会议 ID 无效'
    return
  }
  const run = new AbortController()
  controller = run
  searchLoading.value = true
  resetResult()
  statusMessage.value = '正在检索参考资料…'
  try {
    let data
    await ragApi.askStream({
      question,
      top_k: 10,
      use_llm: true,
      ...(meetingId.value ? { meeting_id: meetingId.value } : {}),
    }, (event) => {
      if (controller !== run) return
      if (event.type === 'progress' && event.data?.phase === 'generating') {
        statusMessage.value = '正在生成回答…'
      }
      if (event.type === 'error') throw new Error(event.data?.message || '查询失败')
      if (event.type === 'result') data = event.data
    }, run.signal)
    if (controller !== run) return
    if (!data) throw new Error('连接已中断，请重新查询')
    aiAnswer.value = data?.answer || ''
    answerId.value = data?.answer_id || null
    searchResults.value = data?.chunks || []
    answeredQuestion.value = question
    for (const citation of data?.answer_citations || []) {
      const match = /^\[([1-9]\d*)\]$/.exec(citation.citation_id)
      if (!match) continue
      const index = Number(match[1]) - 1
      const chunk = searchResults.value[index]
      const text = chunk?.chunk_text || chunk?.content
      const anchor = citation.anchor
      if (typeof text !== 'string' || !anchor || !['exact', 'normalized'].includes(anchor.status)) continue
      if (citation.chunk_id != null && String(chunk.chunk_id || chunk.id) !== String(citation.chunk_id)) continue
      answerCitations.value[index] = citation
      const highlight = await checkedHighlight(text, anchor)
      if (controller !== run) return
      if (highlight) highlights.value[index] = highlight
    }
    searched.value = true
    statusMessage.value = data.degradation?.applied ? '本次回答使用了备用处理路径。' : ''
  } catch (e) {
    if (controller === run) statusMessage.value = e.message || '查询失败'
  } finally {
    if (controller === run) {
      controller = undefined
      searchLoading.value = false
    }
  }
}

function stopSearch() {
  controller?.abort()
  controller = undefined
  searchLoading.value = false
  statusMessage.value = '已停止查询'
}

async function sendFeedback() {
  const input = answeredQuestion.value
  const output = aiAnswer.value
  const submittedAnswerId = answerId.value
  sendingFeedback.value = true
  try {
    const { value } = await ElMessageBox.prompt('这条回答可以怎样改进？', '回答反馈', {
      inputValidator: (comment) => Boolean(comment?.trim()) || '请输入反馈内容',
      confirmButtonText: '提交',
      cancelButtonText: '取消',
    })
    await submitFeedback(input, output, null, value.trim(), 'user_comment', { answerId: submittedAnswerId })
    if (answerId.value === submittedAnswerId && aiAnswer.value === output) feedbackSent.value = true
    ElMessage.success('反馈已提交')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error('反馈提交失败')
  } finally {
    sendingFeedback.value = false
  }
}

watch(() => route.query.meeting_id, () => {
  stopSearch()
  resetResult()
  statusMessage.value = ''
})
onBeforeUnmount(() => controller?.abort())

function getSimilarityType(similarity) {
  if (similarity >= 0.8) return 'success'
  if (similarity >= 0.6) return 'warning'
  return 'info'
}
</script>

<style scoped>
</style>
