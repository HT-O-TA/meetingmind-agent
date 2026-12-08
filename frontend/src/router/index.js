import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/login', component: () => import('@/views/LoginPage.vue') },
  {
    path: '/',
    component: () => import('@/components/layout/AppLayout.vue'),
    children: [
      { path: '', redirect: '/meetings' },
      { path: 'meetings', component: () => import('@/views/MeetingList.vue') },
      { path: 'meetings/upload', component: () => import('@/views/MeetingUpload.vue') },
      { path: 'meetings/:id', component: () => import('@/views/MeetingDetail.vue') },
      { path: 'meetings/:id/edit', component: () => import('@/views/MeetingEdit.vue') },
      { path: 'todos', component: () => import('@/views/TodoList.vue') },
      { path: 'documents', component: () => import('@/views/DocumentList.vue') },
      { path: 'tasks', component: () => import('@/views/TaskQueuePage.vue') },
      { path: 'feedback', component: () => import('@/views/BadCasePage.vue'), meta: { requiresAdmin: true } },
      { path: 'users', component: () => import('@/views/UserAdminPage.vue'), meta: { requiresAdmin: true } },
      { path: 'query', component: () => import('@/views/QueryPage.vue') },
      { path: 'agent', component: () => import('@/views/AgentDemo.vue') },
      { path: 'tool-audits', component: () => import('@/views/ToolAuditPage.vue') },
      { path: 'trace', component: () => import('@/views/TracePage.vue'), meta: { requiresAdmin: true, requiresTrace: true } },
    ],
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to, from, next) => {
  if (to.path === '/login') {
    next()
    return
  }
  
  const token = localStorage.getItem('token')
  
  if (!token) {
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }

  if (to.meta.requiresAdmin) {
    const userInfo = JSON.parse(localStorage.getItem('userInfo') || 'null')
    if (userInfo?.role !== 'admin' || (to.meta.requiresTrace && !userInfo.trace_available)) {
      next('/meetings')
      return
    }
  }
  
  next()
})

export default router
