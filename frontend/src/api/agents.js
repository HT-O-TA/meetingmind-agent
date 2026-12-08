import request from './request'
import { postEventStream } from './sse'

export const agentApi = {
  query(data) {
    return request.post('/agents/query', data)
  },

  queryStream(data, onEvent, signal) {
    return postEventStream('/agents/query-stream', data, onEvent, signal)
  },

  batch(data, signal) {
    return request.post('/agents/batch', data, { signal })
  },

  getToolAudits(agentRunId, confirmationRequestId, { limit, offset } = {}) {
    return request.get('/tool-audits', {
      params: { agent_run_id: agentRunId, confirmation_request_id: confirmationRequestId, limit, offset },
    })
  },

  getConfirmationHistory(limit = 50) {
    return request.get('/agents/confirmations/history', { params: { limit } })
  },

  getPendingConfirmations() {
    return request.get('/agents/confirmations/pending')
  },

  respondConfirmation(requestId, response) {
    return request.post('/agents/confirmations/respond', {
      request_id: requestId,
      response,
    })
  },

  resumeConfirmation(requestId, response = 'approved') {
    return request.post('/agents/confirmations/resume', {
      request_id: requestId,
      response,
    })
  },
}
