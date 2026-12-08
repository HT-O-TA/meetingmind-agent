import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { userApi } from '@/api/users'
import { ElMessage } from 'element-plus'
import { clearAgentConversation } from './agentConversation'

export const useUserStore = defineStore('user', () => {
  const token = ref(localStorage.getItem('token') || '')
  const userInfo = ref(JSON.parse(localStorage.getItem('userInfo') || 'null'))
  const isTokenValidated = ref(localStorage.getItem('isTokenValidated') === 'true')

  const isLoggedIn = computed(() => !!token.value && isTokenValidated.value)

  async function login(username, password) {
    const res = await userApi.login({ username, password })
    const payload = res?.data || res
    if (!payload?.access_token) {
      throw new Error(res?.message || '登录响应缺少 access_token')
    }
    token.value = payload.access_token
    userInfo.value = payload.user || null
    isTokenValidated.value = true
    localStorage.setItem('token', token.value)
    localStorage.setItem('userInfo', JSON.stringify(userInfo.value))
    localStorage.setItem('isTokenValidated', 'true')
    return payload
  }

  async function register(data) {
    const res = await userApi.register(data)
    ElMessage.success('注册成功，请登录')
    return res?.data || res
  }

  function logout() {
    clearAgentConversation()
    token.value = ''
    userInfo.value = null
    isTokenValidated.value = false
    localStorage.removeItem('token')
    localStorage.removeItem('userInfo')
    localStorage.removeItem('isTokenValidated')
  }

  async function logoutCurrentSession() {
    await userApi.logout()
    logout()
  }

  async function fetchMe() {
    if (!token.value) {
      isTokenValidated.value = false
      return
    }
    try {
      const res = await userApi.getMe()
      userInfo.value = res?.data || res
      isTokenValidated.value = true
      localStorage.setItem('userInfo', JSON.stringify(userInfo.value))
    } catch {
      logout()
    }
  }

  async function validateToken() {
    if (!token.value) {
      isTokenValidated.value = false
      return false
    }
    try {
      const res = await userApi.getMe()
      userInfo.value = res?.data || res
      localStorage.setItem('userInfo', JSON.stringify(userInfo.value))
      isTokenValidated.value = true
      return true
    } catch {
      logout()
      return false
    }
  }

  return { token, userInfo, isLoggedIn, isTokenValidated, login, register, logout, logoutCurrentSession, fetchMe, validateToken }
})
