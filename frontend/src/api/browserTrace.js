function randomHex(length) {
  return Array.from(crypto.getRandomValues(new Uint8Array(length)),
    byte => byte.toString(16).padStart(2, '0')).join('')
}

export function startBrowserTrace(url, method, streamed) {
  if (!globalThis.location || !globalThis.crypto?.getRandomValues) return null
  const target = new URL(url, location.href)
  if (target.origin !== location.origin || !target.pathname.startsWith('/api/v1/')) return null
  const traceId = randomHex(16)
  const spanId = randomHex(8)
  const startedAt = performance.now()
  const startedMs = Date.now()
  const operation = streamed ? 'browser.sse'
    : method === 'POST' && target.pathname === '/api/v1/meetings' ? 'browser.meeting.create'
      : method === 'POST' && target.pathname.includes('/confirm') ? 'browser.tool.confirm'
        : 'browser.http'
  let firstEvent
  let sampled = false
  let status
  let finished = false
  const elapsed = () => Math.min(Math.round(performance.now() - startedAt), 600000)
  const getHeader = (headers, name) => headers?.get?.(name) ?? headers?.[name]
  return {
    header: `00-${traceId}-${spanId}-00`,
    receive(response) {
      status = response?.status
      sampled = getHeader(response?.headers, 'x-trace-id') === traceId
        && getHeader(response?.headers, 'x-trace-sampled') === '1'
    },
    event() {
      firstEvent ??= elapsed()
    },
    finish(outcome, session) {
      if (finished) return
      finished = true
      if (!sampled || !session) return
      void fetch('/api/v1/telemetry/browser', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${session}`,
        },
        keepalive: true,
        body: JSON.stringify({
          trace_id: traceId, span_id: spanId, operation, outcome, status,
          started_ms: startedMs, duration_ms: elapsed(), first_event_ms: firstEvent,
        }),
      }).catch(() => {})
    },
  }
}
