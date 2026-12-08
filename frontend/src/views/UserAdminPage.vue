<template>
  <el-card>
    <el-form inline @submit.prevent="search">
      <el-form-item label="搜索账号">
        <el-input v-model.trim="searchText" clearable maxlength="128" placeholder="用户名、姓名或邮箱" @clear="search" />
      </el-form-item>
      <el-button type="primary" native-type="submit" :loading="loading">查询</el-button>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <el-table v-loading="loading" :data="accounts" empty-text="没有匹配的账号">
      <el-table-column prop="username" label="用户名" min-width="130" />
      <el-table-column prop="full_name" label="姓名" min-width="100" />
      <el-table-column prop="email" label="邮箱" min-width="180" />
      <el-table-column prop="department" label="部门" min-width="100" />
      <el-table-column label="角色" width="105">
        <template #default="{ row }">{{ roles[row.role] || row.role }}</template>
      </el-table-column>
      <el-table-column label="状态" width="95">
        <template #default="{ row }">
          <el-tag :type="row.is_active ? 'success' : 'info'">{{ row.is_active ? '已启用' : '已禁用' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="80">
        <template #default="{ row }"><el-button link type="primary" @click="edit(row)">编辑</el-button></template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="total > pageSize" class="accounts-pager" layout="total, prev, pager, next"
      :current-page="page" :page-size="pageSize" :total="total" @current-change="load" />

    <el-dialog :model-value="Boolean(selected)" title="编辑账号" width="min(480px, 94vw)"
      :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving" @close="close">
      <el-form v-if="selected" label-width="90px" :disabled="saving" @submit.prevent>
        <el-form-item label="用户名">{{ selected.username }}</el-form-item>
        <el-form-item label="部门"><el-input v-model.trim="form.department" maxlength="64" clearable /></el-form-item>
        <el-form-item label="角色">
          <el-select v-model="form.role">
            <el-option v-for="(label, role) in roles" :key="role" :label="label" :value="role" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用账号">
          <el-switch v-model="form.is_active" :disabled="selected.id === user.userInfo?.id" />
        </el-form-item>
      </el-form>
      <el-alert v-if="saveError" type="error" :title="saveError" :closable="false" />
      <template #footer>
        <el-button :disabled="saving" @click="close">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="!hasChanges" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { userApi } from '@/api/users'
import { useUserStore } from '@/stores/user'

const user = useUserStore()
const router = useRouter()
const roles = { admin: '管理员', user: '普通用户', readonly: '只读用户' }
const accounts = ref([])
const searchText = ref('')
const error = ref('')
const loading = ref(false)
const page = ref(1)
const total = ref(0)
const pageSize = 20
let keyword = ''
let sequence = 0
const selected = ref(null)
const saving = ref(false)
const saveError = ref('')
const form = reactive({ department: '', role: 'user', is_active: true })
const changes = computed(() => {
  if (!selected.value) return {}
  const desired = { ...form, department: form.department || null }
  return Object.fromEntries(Object.entries(desired)
    .filter(([field, value]) => value !== (selected.value[field] ?? null)))
})
const hasChanges = computed(() => Object.keys(changes.value).length > 0)

function message(failure, fallback) {
  return failure.response?.data?.message || fallback
}

async function load(number = 1) {
  const current = ++sequence
  loading.value = true
  error.value = ''
  try {
    const result = await userApi.listAccounts({ page: number, page_size: pageSize, keyword: keyword || undefined })
    if (current !== sequence) return
    accounts.value = result.data
    total.value = result.total
    page.value = number
  } catch (failure) {
    if (current === sequence) error.value = message(failure, '无法加载账号')
  } finally {
    if (current === sequence) loading.value = false
  }
}

function search() {
  keyword = searchText.value.trim()
  return load()
}

function edit(row) {
  selected.value = row
  saveError.value = ''
  Object.assign(form, { department: row.department || '', role: row.role, is_active: row.is_active })
}

function close() {
  if (!saving.value) selected.value = null
}

async function save() {
  if (!selected.value || saving.value || !hasChanges.value) return
  const account = selected.value
  const submitted = changes.value
  saveError.value = ''
  saving.value = true
  try {
    if (submitted.is_active === false || submitted.role !== undefined || submitted.department !== undefined) {
      await ElMessageBox.confirm(`保存对「${account.username}」的访问权限变更？`, '确认修改账号', {
        type: 'warning',
        confirmButtonText: '保存',
        cancelButtonText: '取消',
      })
    }
    await userApi.updateAccount(account.id, submitted)
    selected.value = null
    ElMessage.success('账号已更新')
    if (account.id === user.userInfo?.id) {
      await user.fetchMe()
      if (user.userInfo?.role !== 'admin') return await router.replace('/meetings')
    }
    await load(page.value)
  } catch (failure) {
    if (failure !== 'cancel' && failure !== 'close') saveError.value = message(failure, '无法保存账号变更')
  } finally {
    saving.value = false
  }
}

onMounted(() => load())
</script>

<style scoped>
.accounts-pager {
  margin-top: 16px;
  justify-content: flex-end;
}
</style>
