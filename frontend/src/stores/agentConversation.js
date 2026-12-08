const key = 'meetingmind_agent_view_v1'

export function conversationAnswerDetails(output, question) {
  const runId = output?.budget_ledger?.run_id
  if (!runId) return {}
  return {
    runId,
    question: question?.slice(0, 2000),
    canGiveFeedback: Boolean(question && output.answer?.trim() && output.answer.length <= 30000 &&
      output.success !== false && output.confirmation_status !== 'pending'),
    citations: (output.citations || []).slice(0, 5).map(citation => ({
      citation_id: citation.citation_id,
      document_id: citation.document_id,
      meeting_id: citation.meeting_id,
      chunk_id: citation.chunk_id,
      anchor: citation.anchor,
      source_text_sha256: citation.source_text_sha256,
      text_excerpt: citation.text_excerpt?.slice(0, 240),
    })),
  }
}

export function readAgentConversation(userId) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key))
    return userId != null && saved?.userId === userId ? saved : null
  } catch {
    return null
  }
}

export function saveAgentConversation(userId, conversation) {
  if (userId == null) return
  try {
    sessionStorage.setItem(key, JSON.stringify({ ...conversation, userId }))
  } catch {
    // The chat remains usable when browser storage is unavailable.
  }
}

export function clearAgentConversation() {
  try {
    sessionStorage.removeItem(key)
  } catch {
    // Storage may be disabled in the browser.
  }
}
