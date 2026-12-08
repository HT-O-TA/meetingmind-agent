import request from './request'

const meetingOption = ({ id, title }) => ({ id, label: title || `会议 #${id}` })

export async function fetchMeetingOptions(params) {
  const result = await meetingApi.list(params)
  return { ...result, data: result.data.map(meetingOption) }
}

export async function fetchMeetingOption(id) {
  return meetingOption((await meetingApi.get(id)).data)
}

export const meetingApi = {
  exportResults: (id, format) => request.get(`/meetings/${Number(id)}/export`, {
    params: { format }, responseType: 'blob',
  }),
  list: (params) => request.get('/meetings', { params }),
  get: (id) => request.get(`/meetings/${Number(id)}`),
  create: (data) => request.post('/meetings', data),
  update: (id, data) => request.put(`/meetings/${Number(id)}`, data),
  updateStatus: (id, status) => request.patch(`/meetings/${Number(id)}/status`, null, { params: { status } }),
  remove: (id) => request.delete(`/meetings/${Number(id)}`),
  listSpeeches: (id) => request.get(`/meetings/${Number(id)}/speeches`),
  createSpeech: (id, data) => request.post(`/meetings/${Number(id)}/speeches`, data),
  bulkCreateSpeeches: (id, data) => request.post(`/meetings/${Number(id)}/speeches/bulk`, data),
  updateSpeech: (meetingId, speechId, data) => request.put(`/meetings/${Number(meetingId)}/speeches/${Number(speechId)}`, data),
  deleteSpeech: (meetingId, speechId) => request.delete(`/meetings/${Number(meetingId)}/speeches/${Number(speechId)}`),
  process: (id) => request.post(`/meetings/${Number(id)}/process`),
  saveDraft: (id, data) => request.post(`/meetings/${Number(id)}/draft`, data),
  reviseResult: (id, data) => request.patch(`/meetings/${Number(id)}/result`, data),
  getTranscriptIndex: (id) => request.get(`/meetings/${Number(id)}/transcript-index`),
  retryTranscriptIndex: (id) => request.post(`/meetings/${Number(id)}/transcript-index/retry`),
  getAudioCandidate: (id) => request.get(`/meetings/${Number(id)}/audio-candidate`),
  discardAudioCandidate: (id, taskId) => request.delete(
    `/meetings/${Number(id)}/audio-candidate/${encodeURIComponent(taskId)}`,
  ),
  applyAudioCandidate: (id, taskId) => request.post(
    `/meetings/${Number(id)}/audio-candidate/${encodeURIComponent(taskId)}/apply`,
  ),
}
