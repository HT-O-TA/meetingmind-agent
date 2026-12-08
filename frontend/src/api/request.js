import axios from 'axios'
import { ElMessage } from 'element-plus'
import { config } from '@/config'
import { redirectExpiredSession } from './expiredSession'

const request = axios.create({
  baseURL: config.api.baseUrl,
  timeout: config.api.timeout,
})

function normalizeApiUrl(url = '') {
  if (!url.startsWith('/api/v1')) return url
  const normalized = url.slice('/api/v1'.length)
  return normalized || '/'
}

// 请求拦截器 - 添加日志
request.interceptors.request.use((config) => {
  config.url = normalizeApiUrl(config.url)

  const token = localStorage.getItem('token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  
  return config
})

// 响应拦截器 - 添加日志
request.interceptors.response.use(
  (res) => res.data,
  (err) => {
    const config = err.config
    const status = err.response?.status || 500
    if (status === 401) redirectExpiredSession()
    const msg = err.code === 'ECONNABORTED'
      ? `请求超时：${config?.baseURL || ''}${config?.url || ''}`
      : err.response?.data?.message || err.message || '请求失败'
    
    ElMessage.error(msg)
    return Promise.reject(err)
  }
)

export default request
