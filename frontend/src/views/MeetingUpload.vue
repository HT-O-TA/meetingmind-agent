<template>
  <el-card style="max-width:720px;margin:0 auto">
    <template #header><span style="font-size:16px;font-weight:600">新建 / 上传会议</span></template>

    <el-alert v-if="createdMeetingId" :closable="false" type="info" title="会议已创建，可重试上传或打开会议。" />
    <el-form :model="form" :rules="rules" ref="formRef" label-width="100px">
      <el-form-item label="会议标题" prop="title">
        <el-input v-model="form.title" placeholder="请输入会议标题" />
      </el-form-item>
      <el-form-item label="组织者">
        <el-input v-model="form.organizer_name" placeholder="组织者姓名" />
      </el-form-item>
      <el-form-item label="部门">
        <el-input v-model="form.department" placeholder="所属部门" :disabled="userStore.userInfo?.role !== 'admin'" />
      </el-form-item>
      <el-form-item label="会议类型">
        <el-select v-model="form.meeting_type" style="width:100%">
          <el-option label="通用会议" value="general" />
          <el-option label="项目会议" value="project" />
          <el-option label="周会" value="weekly" />
          <el-option label="人事会议" value="hr" />
        </el-select>
      </el-form-item>
      <el-form-item label="开始时间">
        <el-date-picker v-model="form.start_time" type="datetime" placeholder="选择开始时间" style="width:100%" />
      </el-form-item>
      <el-form-item label="地点">
        <el-input v-model="form.location" placeholder="会议地点" />
      </el-form-item>
      <el-form-item label="参会人员">
        <el-input v-model="form.participants" placeholder="参会人员，逗号分隔" />
      </el-form-item>
      <el-form-item label="会议描述">
        <el-input v-model="form.description" type="textarea" :rows="3" placeholder="会议描述" />
      </el-form-item>
      <el-form-item label="会议文本">
        <el-input v-model="form.raw_transcript" type="textarea" :rows="6" placeholder="粘贴会议转写文本（可选）" />
      </el-form-item>
      <el-form-item label="上传文件">
        <el-upload
          ref="uploadRef"
          :auto-upload="false"
          :limit="1"
          :accept="audioEnabled ? '.txt,.pdf,.docx,.md,.csv,.xlsx,.xlsm,.wav' : '.txt,.pdf,.docx,.md,.csv,.xlsx,.xlsm'"
          :on-change="onFileChange"
          :on-remove="() => { selectedFile = null }"
        >
          <el-button>选择文件</el-button>
          <template #tip>
            <div style="color:#999;font-size:12px">
              支持 txt/pdf/docx/md/csv/xlsx/xlsm，最大 50MB。{{ audioEnabled ? 'WAV 会提交转写任务。' : '当前服务未开放 WAV 转写。' }}
            </div>
          </template>
        </el-upload>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="loading" @click="submit">{{ createdMeetingId ? '重试上传' : '提交' }}</el-button>
        <el-button v-if="createdMeetingId" @click="$router.push(`/meetings/${createdMeetingId}`)">打开会议</el-button>
        <el-button v-else @click="$router.back()">取消</el-button>
      </el-form-item>
    </el-form>
  </el-card>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { meetingApi } from '@/api/meetings'
import { documentApi } from '@/api/documents'
import { createAudioTask, getAudioAvailability } from '@/api/tasks'
import { useUserStore } from '@/stores/user'
import { ElMessage } from 'element-plus'

const router = useRouter()
const userStore = useUserStore()
const formRef = ref()
const loading = ref(false)
const selectedFile = ref(null)
const audioEnabled = ref(false)
const createdMeetingId = ref(null)
let audioUploadKey

const form = reactive({
  title: '',
  organizer_name: '',
  department: userStore.userInfo?.department || '',
  meeting_type: 'general',
  start_time: null,
  location: '',
  participants: '',
  description: '',
  raw_transcript: '',
})

const rules = { title: [{ required: true, message: '请输入会议标题', trigger: 'blur' }] }

function onFileChange(file) {
  selectedFile.value = file.raw
  audioUploadKey = globalThis.crypto?.randomUUID?.() || `wav-${Date.now()}-${Math.random()}`
}

async function submit() {
  await formRef.value.validate()
  const file = selectedFile.value
  const isAudio = Boolean(file && /\.wav$/i.test(file.name))
  if (isAudio && !audioEnabled.value) return ElMessage.warning('当前服务未开放 WAV 转写')
  if (isAudio && form.raw_transcript.trim()) return ElMessage.warning('请在会议原文和 WAV 转写中选择一种录入方式')
  loading.value = true
  try {
    if (!createdMeetingId.value) {
      const res = await meetingApi.create({
        ...form,
        department: form.department || null,
      })
      createdMeetingId.value = res.data.id
    }
    const meetingId = createdMeetingId.value

    if (file) {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('meeting_id', meetingId)
      if (isAudio) {
        const task = await createAudioTask(fd, audioUploadKey)
        if (task.status === 'publish_failed') {
          ElMessage.warning('会议已创建，转写任务提交失败，可在任务队列重试发布')
          return router.push(`/meetings/${meetingId}`)
        }
      } else {
        await documentApi.upload(fd)
      }
    }

    ElMessage.success('创建成功')
    router.push(`/meetings/${meetingId}`)
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  try {
    const availability = await getAudioAvailability()
    audioEnabled.value = availability.data.enabled
  } catch {
    audioEnabled.value = false
  }
})
</script>
