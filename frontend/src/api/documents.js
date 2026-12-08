import request from './request'

export const documentApi = {
  list: (params) => request.get('/documents', { params }),
  get: (id) => request.get(`/documents/${Number(id)}`),
  getChunk: (id, chunkId) => request.get(`/documents/${Number(id)}/chunks/${Number(chunkId)}`),
  update: (id, data) => request.put(`/documents/${Number(id)}`, data),
  remove: (id) => request.delete(`/documents/${Number(id)}`),
  upload: (formData) =>
    request.post('/documents/upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  batchUpload: (formData) =>
    request.post('/documents/batch-upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  getContent: (id) => request.get(`/documents/${Number(id)}`),
  updateContent: (id, content) => request.put(`/documents/${Number(id)}/content`, { content }),
  download: (id) => request.get(`/documents/${Number(id)}/download`, { responseType: 'blob' }),
}
