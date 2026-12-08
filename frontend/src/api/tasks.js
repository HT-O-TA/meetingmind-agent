import request from './request'

const taskPath = (taskId) => `/tasks/${encodeURIComponent(taskId)}`

export function getTaskDocumentId(task) {
  return task.document_id ?? task.result?.document_id ?? task.result?.evidence_document_id
}

export function listTasks(taskType = '', status = '', limit = 100, offset = 0) {
  return request.get('/tasks/', {
    params: { task_type: taskType || undefined, status: status || undefined, limit, offset },
  })
}

export function listDocumentTasks(documentId, limit, offset = 0) {
  return request.get('/tasks/', { params: { document_id: documentId, limit, offset } })
}

export function getTaskStatus(taskId) {
  return request.get(taskPath(taskId))
}

export function cancelTask(taskId) {
  return request.delete(taskPath(taskId))
}

export function deleteTask(taskId) {
  return request.delete(`${taskPath(taskId)}/purge`)
}

export function retryPublishTask(taskId) {
  return request.post(`${taskPath(taskId)}/retry-publish`)
}

export function createDocumentTask(documentId, metadata = null, reprocess = false) {
  return request.post('/tasks/documents', { document_id: documentId, metadata, reprocess })
}

export function createAudioTask(formData, idempotencyKey) {
  const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined
  return request.post('/tasks/audio', formData, { headers })
}

export function getAudioAvailability() {
  return request.get('/tasks/audio/availability')
}

export function waitTaskComplete(taskId, timeout = 300) {
  return request.get(`${taskPath(taskId)}/wait`, { params: { timeout } })
}
