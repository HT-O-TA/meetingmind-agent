import { config } from '@/config'
import { redirectExpiredSession } from './expiredSession'
import { startBrowserTrace } from './browserTrace'

export async function postEventStream(path, data, onEvent, signal) {
  const token = localStorage.getItem('token')
  const url = `${config.api.baseUrl}${path}`
  const trace = startBrowserTrace(url, 'POST', true)
  let outcome = 'completed'
  try {
    await readEventStream(url, data, event => {
      trace?.event()
      if (event.type === 'error' || (event.type === 'final' && event.data?.success === false)) outcome = 'failed'
      onEvent(event)
    }, signal, token, trace)
  } catch (error) {
    outcome = signal?.aborted ? 'cancelled' : 'failed'
    throw error
  } finally {
    trace?.finish(outcome, token)
  }
}

async function readEventStream(url, data, onEvent, signal, token, trace) {
  const headers = { 'Content-Type': 'application/json', Accept: 'text/event-stream' }
  if (token) headers.Authorization = `Bearer ${token}`

  if (trace) headers.traceparent = trace.header
  const response = await fetch(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(data),
    signal,
  })
  trace?.receive(response)
  if (!response.ok || !response.body) {
    if (response.status === 401) redirectExpiredSession()
    const requestId = response.headers?.get?.('x-request-id')
    const error = new Error(`流式请求失败（HTTP ${response.status}）${requestId ? ` 请求 ID ${requestId}` : ''}`)
    error.requestId = requestId
    error.traceId = response.headers?.get?.('x-trace-id')
    throw error
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let type = ''
  let dataLines = []

  function readLine(line) {
    if (line.endsWith('\r')) line = line.slice(0, -1)
    if (line) {
      if (line.startsWith('event:')) type = line.slice(6).trim()
      if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''))
      return false
    }

    const payload = dataLines.join('\n')
    const eventType = type
    type = ''
    dataLines = []
    if (payload === '[DONE]') return true
    if (!payload) return false
    let event
    try {
      event = JSON.parse(payload)
    } catch {
      return false
    }
    onEvent(eventType ? { type: eventType, data: event } : event)
    return false
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      signal?.throwIfAborted()
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop()
      for (const line of lines) {
        if (readLine(line)) return
      }
      if (done) {
        if (buffer) readLine(buffer)
        readLine('')
        return
      }
    }
  } finally {
    try {
      await reader.cancel()
    } catch {
      // Aborted fetch streams may already be in an errored state.
    }
    reader.releaseLock()
  }
}
