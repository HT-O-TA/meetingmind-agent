import { beforeEach, describe, expect, it } from 'vitest'
import { clearAgentConversation, readAgentConversation, saveAgentConversation } from '@/stores/agentConversation'

describe('Agent conversation view storage', () => {
  beforeEach(() => sessionStorage.clear())

  it('restores the same account and hides the messages from other accounts', () => {
    const conversation = { sessionId: 'session', conversationId: 'thread', messages: [{ text: 'answer' }] }
    saveAgentConversation(7, conversation)
    expect(readAgentConversation(7)).toEqual({ ...conversation, userId: 7 })
    expect(readAgentConversation(8)).toBeNull()
    expect(readAgentConversation(null)).toBeNull()
    clearAgentConversation()
    expect(readAgentConversation(7)).toBeNull()
  })
})
