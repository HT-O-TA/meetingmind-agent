import { createHash, webcrypto } from 'node:crypto'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { locateSourceHighlight } from '@/utils/citationHighlight'

const hash = (text: string) => createHash('sha256').update(text).digest('hex')

describe('live source highlighting', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('highlights matching Unicode coordinates only in uniquely located current text', async () => {
    vi.stubGlobal('crypto', webcrypto)
    const chunk = '😀会议决定'
    const citation = { anchor: { start: 1, end: 3, status: 'exact', text_sha256: hash(chunk) } }
    expect(await locateSourceHighlight(`原文：${chunk}。`, chunk, citation)).toEqual({
      before: '原文：😀', quote: '会议', after: '决定。',
    })
    expect(await locateSourceHighlight(chunk.repeat(2), chunk, citation)).toBeNull()
    expect(await locateSourceHighlight('改过的原文', '改过的原文', citation)).toBeNull()
  })
})
