import axios from 'axios'
import { ElMessage } from 'element-plus'
import { config } from '@/config'
import { redirectExpiredSession } from './expiredSession'
import { startBrowserTrace } from './browserTrace'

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
  
  const address = /^https?:\/\//i.test(config.url) ? config.url
    : `${(config.baseURL || '').replace(/\/$/, '')}/${config.url.replace(/^\//, '')}`
  config.meetingmindTrace = startBrowserTrace(address, config.method?.toUpperCase(), false)
  if (config.meetingmindTrace) config.headers.traceparent = config.meetingmindTrace.header
  return config
})

// 响应拦截器 - 添加日志
request.interceptors.response.use(
  (res) => {
    res.config.meetingmindTrace?.receive(res)
    res.config.meetingmindTrace?.finish('completed', localStorage.getItem('token'))
    return res.data
  },
  (err) => {
    const config = err.config
    config?.meetingmindTrace?.receive(err.response)
    config?.meetingmindTrace?.finish(err.code === 'ERR_CANCELED' ? 'cancelled' : 'failed', localStorage.getItem('token'))
    err.requestId = err.response?.headers?.['x-request-id']
    err.traceId = err.response?.headers?.['x-trace-id']
    const status = err.response?.status || 500
    if (status === 401) redirectExpiredSession()
    const msg = err.code === 'ECONNABORTED'
      ? `请求超时：${config?.baseURL || ''}${config?.url || ''}`
      : err.response?.data?.message || err.message || '请求失败'
    
    ElMessage.error(err.requestId ? `${msg}（请求 ID ${err.requestId}）` : msg)
    return Promise.reject(err)
  }
)

export default request
