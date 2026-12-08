import { flushPromises, shallowMount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { expect, it, vi } from 'vitest'
import AgentDemo from '@/views/AgentDemo.vue'
import { submitFeedback } from '@/api/feedback'
import { readAgentConversation, saveAgentConversation } from '@/stores/agentConversation'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
vi.mock('@/stores/user', () => ({ useUserStore: () => ({ userInfo: { id: 7, role: 'user' } }) }))
vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { prompt: vi.fn(async () => ({ value: 'Needs correction' })) },
}))
vi.mock('@/api/feedback', () => ({ submitFeedback: vi.fn(async () => ({})) }))
vi.mock('@/api/agents', () => ({
  agentApi: {
    getPendingConfirmations: vi.fn(async () => ({})),
    getConfirmationHistory: vi.fn(async () => ({})),
    batch: vi.fn(async () => ({ results: [
      { success: true, answer: 'Answer one', budget_ledger: { run_id: 'run-one' } },
      { success: true, answer: 'Answer two', budget_ledger: { run_id: 'run-two' } },
    ] })),
  },
}))

function mountAgent() {
  const modeControl = defineComponent({
    emits: ['update:modelValue'],
    template: '<div><slot /></div>',
  })
  const questionControl = defineComponent({
    emits: ['update:modelValue'],
    template: '<textarea @input="$emit(\'update:modelValue\', $event.target.value)" />',
  })
  const page = shallowMount(AgentDemo, {
    global: {
      renderStubDefaultSlot: true,
      stubs: {
        ElRadioGroup: modeControl,
        ElRadioButton: true,
        ElInput: questionControl,
        ElButton: { template: '<button><slot /></button>' },
        ElCard: { template: '<section><slot /></section>' },
        ElTable: { template: '<div />' },
        RouterLink: { template: '<a><slot /></a>' },
      },
    },
  })
  return { page, modeControl }
}

it('sends feedback using the selected answer, question and run ID', async () => {
  sessionStorage.clear()
  vi.mocked(submitFeedback).mockClear()
  const { page, modeControl } = mountAgent()
  page.findComponent(modeControl).vm.$emit('update:modelValue', 'batch')
  await page.find('textarea').setValue('Question one\nQuestion two')
  await page.findAll('button').find(button => button.text() === '执行')!.trigger('click')
  await flushPromises()
  const rows = page.findAll('.batch-item')
  expect(rows).toHaveLength(2)
  await rows[1].find('button').trigger('click')
  await flushPromises()
  expect(submitFeedback).toHaveBeenCalledTimes(1)
  expect(submitFeedback).toHaveBeenCalledWith(
    'Question two', 'Answer two', null, 'Needs correction', 'user_comment', { runId: 'run-two' },
  )
  expect(rows[0].find('button').text()).toBe('反馈此回答')
  expect(rows[1].find('button').text()).toBe('已提交反馈')
  page.unmount()
})

it('submits feedback for a saved answer and restores its submitted state after refresh', async () => {
  sessionStorage.clear()
  vi.mocked(submitFeedback).mockClear()
  saveAgentConversation(7, {
    sessionId: 'test-session', conversationId: 'test-conversation', profileMeetingIds: [], documentIds: [],
    messages: [{
      id: 2, role: 'assistant', text: 'Saved answer', question: 'Saved question', runId: 'saved-run',
      canGiveFeedback: true, citations: [{ document_id: 1, chunk_id: 2, citation_id: '[1]' }],
    }],
  })
  const { page } = mountAgent()
  const message = page.find('.message')
  expect(message.text()).toContain('查看原文 [1]')
  await message.findAll('button').find(button => button.text() === '反馈此回答')!.trigger('click')
  await flushPromises()
  expect(submitFeedback).toHaveBeenCalledWith(
    'Saved question', 'Saved answer', null, 'Needs correction', 'user_comment', { runId: 'saved-run' },
  )
  expect(readAgentConversation(7)?.messages[0].feedbackSent).toBe(true)
  page.unmount()
  const refreshed = mountAgent().page
  expect(refreshed.find('.message').text()).toContain('已提交反馈')
  refreshed.unmount()
})
