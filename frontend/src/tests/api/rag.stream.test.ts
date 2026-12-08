import { afterEach, expect, it, vi } from 'vitest'
import { ragApi } from '@/api/rag'

afterEach(() => vi.unstubAllGlobals())

it('reads named events across chunks and skips SSE heartbeats', async () => {
  const encoder = new TextEncoder()
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    body: new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(': keepalive\r\n\r\nevent: pro'))
        controller.enqueue(encoder.encode('gress\r\ndata: {"phase":"retrieving"}\r\n\r\n'))
        controller.enqueue(encoder.encode('event: result\ndata: {"answer":"完成"}\n\n'))
        controller.close()
      },
    }),
  })
  vi.stubGlobal('fetch', fetchMock)
  const signal = new AbortController().signal
  const onEvent = vi.fn()
  await ragApi.askStream({ question: '测试', meeting_id: 4 }, onEvent, signal)

  expect(fetchMock.mock.calls[0][0]).toMatch(/\/rag\/ask-stream$/)
  expect(fetchMock.mock.calls[0][1].signal).toBe(signal)
  expect(onEvent.mock.calls).toEqual([
    [{ type: 'progress', data: { phase: 'retrieving' } }],
    [{ type: 'result', data: { answer: '完成' } }],
  ])
})
