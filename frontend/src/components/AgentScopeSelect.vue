<template>
  <el-select
    :model-value="modelValue" :disabled="disabled" :placeholder="placeholder"
    :multiple="multiple" :multiple-limit="multipleLimit" :loading="loading"
    clearable filterable remote reserve-keyword collapse-tags
    :remote-method="search" @visible-change="onVisible" @update:model-value="updateSelection"
  >
    <el-option v-for="item in options" :key="item.id" :value="item.id" :label="item.label" />
    <template #footer>
      <div v-if="error" role="alert">
        加载失败。<el-button link @click.stop="load(page)">重试</el-button>
      </div>
      <div v-else-if="totalPages > 1" class="picker-pages">
        <el-button size="small" :disabled="page <= 1 || loading" @click.stop="load(page - 1)">上一页</el-button>
        <span>{{ page }} / {{ totalPages }}</span>
        <el-button size="small" :disabled="page >= totalPages || loading" @click.stop="load(page + 1)">下一页</el-button>
      </div>
    </template>
  </el-select>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  modelValue: [Number, Array], multiple: Boolean, multipleLimit: Number,
  disabled: Boolean, placeholder: String, itemLabel: String,
  fetchPage: { type: Function, required: true }, fetchItem: Function,
})
const emit = defineEmits(['update:modelValue'])
const selected = ref({})
const items = ref([])
const page = ref(1)
const totalPages = ref(0)
const loading = ref(false)
const error = ref(false)
let keyword = ''
let request = 0
let selectionRequest = 0
const selectedIds = computed(() => Array.isArray(props.modelValue)
  ? props.modelValue : props.modelValue == null ? [] : [props.modelValue])
const options = computed(() => [
  ...selectedIds.value.filter(id => !items.value.some(item => item.id === id))
    .map(id => ({ id, label: selected.value[id] || `${props.itemLabel} #${id}` })),
  ...items.value,
])

watch(selectedIds, async (ids) => {
  const sequence = ++selectionRequest
  const next = {}
  for (const id of ids) {
    const known = items.value.find(item => item.id === id)?.label || selected.value[id]
    if (known) next[id] = known
  }
  selected.value = next
  if (!props.fetchItem) return
  await Promise.all(ids.filter(id => !next[id]).map(async (id) => {
    try {
      const item = await props.fetchItem(id)
      if (selectionRequest === sequence && item) selected.value[id] = item.label
    } catch {
      // A revoked or deleted selection keeps its ID visible until the user clears it.
    }
  }))
}, { immediate: true })

async function load(targetPage) {
  const sequence = ++request
  page.value = targetPage
  loading.value = true
  error.value = false
  try {
    const result = await props.fetchPage({ keyword, page: targetPage, page_size: 20 })
    if (sequence !== request) return
    items.value = result.data
    totalPages.value = result.total_pages
    for (const { id, label } of items.value) {
      if (selectedIds.value.includes(id)) selected.value[id] = label
    }
  } catch {
    if (sequence === request) {
      error.value = true
      items.value = []
    }
  } finally {
    if (sequence === request) loading.value = false
  }
}

function search(value) {
  keyword = value.trim().slice(0, 120)
  return load(1)
}

function updateSelection(value) {
  emit('update:modelValue', props.multiple ? value : value || undefined)
}

function onVisible(visible) {
  if (visible) void load(page.value)
}

onBeforeUnmount(() => { request++; selectionRequest++ })
</script>

<style scoped>
.picker-pages {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
