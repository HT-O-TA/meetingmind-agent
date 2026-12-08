import request from './request'
import { postEventStream } from './sse'

export const ragApi = {
  ask: (data) => request.post('/rag/ask', data),
  askStream: (data, onEvent, signal) => postEventStream('/rag/ask-stream', data, onEvent, signal),
}
