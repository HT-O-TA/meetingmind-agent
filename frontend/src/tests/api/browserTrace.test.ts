import { afterEach, expect, test, vi } from 'vitest'
import { startBrowserTrace } from '../../api/browserTrace'

afterEach(() => vi.unstubAllGlobals())

test('sends a same-origin span with timings and no request payload', () => {
  vi.stubGlobal('location', new URL('http://localhost:5173/'))
  const send = vi.fn().mockResolvedValue({})
  vi.stubGlobal('fetch', send)
  const operation = startBrowserTrace('/api/v1/agents/query-stream', 'POST', true)
  expect(operation.header).toMatch(/^00-[a-f0-9]{32}-[a-f0-9]{16}-00$/)
  operation.receive({
    status: 200,
    headers: new Headers({
      'x-trace-id': operation.header.split('-')[1],
      'x-trace-sampled': '1',
    }),
  })
  operation.event()
  operation.finish('cancelled', 'test-session')
  const data = JSON.parse(send.mock.calls[0][1].body)
  expect(data.outcome).toBe('cancelled')
  expect(data.operation).toBe('browser.sse')
  expect(data.first_event_ms).toBeGreaterThanOrEqual(0)
  expect(data.url).toBeUndefined()
  expect(startBrowserTrace('https://external.example/api/v1/x', 'POST', false)).toBeNull()
})
