<template>
  <el-card>
    <el-form inline @submit.prevent="search">
      <el-form-item label="运行 ID">
        <el-input v-model.trim="runInput" maxlength="64" placeholder="输入 Agent 运行 ID" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" native-type="submit" :loading="loading">查询</el-button>
        <el-button v-if="runInput || activeRun" @click="resetSearch">最近审计</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table v-else v-loading="loading" :data="rows" empty-text="没有可查看的记录">
      <el-table-column v-if="!activeRun" label="运行 ID" min-width="200">
        <template #default="{ row }">
          <router-link v-if="row.agent_run_id" :to="{ query: { run: row.agent_run_id } }">{{ row.agent_run_id }}</router-link>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column prop="tool_name" label="工具" min-width="130" />
      <el-table-column prop="operation_type" label="操作" min-width="90" />
      <el-table-column prop="status" label="执行状态" min-width="100" />
      <el-table-column prop="confirmation_status" label="确认状态" min-width="100" />
      <el-table-column prop="risk_level" label="风险" min-width="90" />
      <el-table-column prop="error_category" label="错误类别" min-width="110" />
      <el-table-column prop="created_at" label="开始时间" min-width="170" />
      <el-table-column prop="completed_at" label="完成时间" min-width="170" />
    </el-table>
    <div v-if="!error && (offset || hasMore)" class="pager">
      <el-button :disabled="!offset || loading" @click="load(activeRun, offset - pageSize)">上一页</el-button>
      <el-button :disabled="!hasMore || loading" @click="load(activeRun, offset + pageSize)">下一页</el-button>
    </div>
  </el-card>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { agentApi } from '@/api/agents'

const route = useRoute()
const router = useRouter()
const runInput = ref('')
const activeRun = ref('')
const rows = ref([])
const error = ref('')
const loading = ref(false)
const offset = ref(0)
const hasMore = ref(false)
const pageSize = 50
let sequence = 0

async function load(run, start = 0) {
  const call = ++sequence
  activeRun.value = run
  offset.value = start
  rows.value = []
  error.value = ''
  hasMore.value = false
  loading.value = true
  try {
    const { data } = await agentApi.getToolAudits(run || undefined, undefined, { limit: pageSize + 1, offset: start })
    if (call !== sequence) return
    rows.value = (data || []).slice(0, pageSize)
    hasMore.value = data?.length > pageSize
  } catch {
    if (call === sequence) error.value = '审计查询失败，请重试。'
  } finally {
    if (call === sequence) loading.value = false
  }
}

function search() {
  if (loading.value) return
  if ((route.query.run || '') === runInput.value) return load(runInput.value)
  return router.replace({ query: runInput.value ? { run: runInput.value } : {} })
}

function resetSearch() {
  runInput.value = ''
  if (route.query.run) return router.replace({ query: {} })
  return load('')
}

watch(() => route.query.run, (run) => {
  runInput.value = typeof run === 'string' ? run.trim().slice(0, 64) : ''
  void load(runInput.value)
}, { immediate: true })
</script>

<style scoped>
.pager {
  margin-top: 12px;
}
</style>
