import { clearAgentConversation } from '@/stores/agentConversation'

export function redirectExpiredSession() {
  if (window.location.pathname === '/login') return
  const returnPath = window.location.pathname + window.location.search + window.location.hash
  clearAgentConversation()
  localStorage.removeItem('token')
  localStorage.removeItem('userInfo')
  localStorage.removeItem('isTokenValidated')
  window.location.assign(`/login?redirect=${encodeURIComponent(returnPath)}`)
}
