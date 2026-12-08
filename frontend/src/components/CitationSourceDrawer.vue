<template>
  <el-drawer v-model="visible" title="引用原文" size="min(760px, 95vw)">
    <div v-if="loading" role="status">正在读取原文…</div>
    <el-alert v-else-if="error" :title="error" :closable="false" type="warning" />
    <template v-else>
      <h3>{{ title }}</h3>
      <pre v-if="highlight" class="original">{{ highlight.before }}<mark>{{ highlight.quote }}</mark>{{ highlight.after }}</pre>
      <template v-else>
        <p>当前原文无法核对引用位置，以下显示原文预览。</p>
        <pre v-if="original" class="original">{{ original.slice(0, 24000) }}</pre>
        <el-empty v-else description="暂无可预览的原文" />
        <p v-if="original.length > 24000">预览显示前 24,000 字符。</p>
      </template>
      <router-link v-if="meetingId" :to="{ path: '/meetings/' + meetingId }">打开会议详情</router-link>
    </template>
  </el-drawer>
</template>

<script setup>
import { ref, watch } from 'vue'
import { documentApi } from '@/api/documents'
import { meetingApi } from '@/api/meetings'
import { locateSourceHighlight } from '@/utils/citationHighlight'

const visible = ref(false)
const loading = ref(false)
const error = ref('')
const original = ref('')
const title = ref('')
const meetingId = ref(null)
const highlight = ref(null)
let sequence = 0

watch(visible, (open) => { if (!open) sequence++ })

async function open(citation) {
  const request = ++sequence
  visible.value = true
  loading.value = true
  error.value = ''
  highlight.value = null
  try {
    const documentId = citation.document_id
    if (documentId) {
      const { data: doc } = await documentApi.get(documentId)
      const current = citation.chunk_id
        ? await documentApi.getChunk(documentId, citation.chunk_id).catch(() => null)
        : null
      const text = doc.content || ''
      const match = await locateSourceHighlight(text, current?.data?.text, citation)
      if (request !== sequence) return
      original.value = text
      highlight.value = match
      title.value = doc.original_filename
      meetingId.value = doc.meeting_id
    } else {
      const { data: meeting } = await meetingApi.get(citation.meeting_id)
      if (request !== sequence) return
      original.value = meeting.raw_transcript || ''
      title.value = meeting.title
      meetingId.value = meeting.id
    }
  } catch (failure) {
    if (request === sequence) {
      const status = failure.response?.status
      error.value = [403, 404].includes(status) ? '原文已删除或当前账号无权访问。' : '暂时无法读取原文，请重试。'
    }
  } finally {
    if (request === sequence) loading.value = false
  }
}

defineExpose({ open })
</script>

<style scoped>
.original {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
