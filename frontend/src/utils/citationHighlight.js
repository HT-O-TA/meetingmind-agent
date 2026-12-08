async function matchesDigest(text, expected) {
  if (!expected || !globalThis.crypto?.subtle) return false
  try {
    const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('') === expected
  } catch {
    return false
  }
}

export async function checkedHighlight(text, anchor) {
  if (!anchor || !['exact', 'normalized'].includes(anchor.status)) return null
  const chars = Array.from(text)
  const { start, end } = anchor
  if (!Number.isInteger(start) || !Number.isInteger(end) ||
      start < 0 || end <= start || end > chars.length ||
      !await matchesDigest(text, anchor.text_sha256)) return null
  return {
    before: chars.slice(0, start).join(''),
    quote: chars.slice(start, end).join(''),
    after: chars.slice(end).join(''),
    normalized: anchor.status === 'normalized',
  }
}

export async function locateSourceHighlight(original, currentChunk, citation) {
  if (!currentChunk || !original) return null
  const anchor = await checkedHighlight(currentChunk, citation.anchor)
  const excerpt = citation.text_excerpt
  const verifiedExcerpt = excerpt && currentChunk.startsWith(excerpt) &&
    await matchesDigest(currentChunk, citation.source_text_sha256)
  if (!anchor && !verifiedExcerpt) return null
  const start = original.indexOf(currentChunk)
  if (start < 0 || original.indexOf(currentChunk, start + 1) !== -1) return null
  const offset = start + (anchor?.before.length ?? 0)
  const quote = anchor?.quote || excerpt
  const end = offset + quote.length
  return {
    before: original.slice(Math.max(0, offset - 1500), offset),
    quote,
    after: original.slice(end, end + 1500),
  }
}
