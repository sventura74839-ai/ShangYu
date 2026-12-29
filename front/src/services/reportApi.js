import { request } from './http.js'

export function getReportTasks() {
  return request('GET', '/report/tasks')
}

export function getReportStatus(taskId) {
  return request('GET', `/report/status?task_id=${encodeURIComponent(taskId)}`)
}

export function generateReport(taskId) {
  return request('POST', '/report/generate', { task_id: taskId })
}

export function getReportResult(generationId) {
  return request('GET', `/report/result/${encodeURIComponent(generationId)}`)
}

export function isReportPendingError(error) {
  return error?.status === 409 && error.message === '报告尚未完成'
}

export async function waitForReport(generationId, {
  // 默认持续等待；成功、明确失败或页面取消查询时结束。
  maxPolls = Infinity,
  intervalMs = 2000,
  onPoll = () => {},
  shouldContinue = () => true,
} = {}) {
  for (let index = 0; index < maxPolls; index++) {
    if (!shouldContinue()) return null
    await new Promise(resolve => setTimeout(resolve, intervalMs))
    if (!shouldContinue()) return null
    onPoll(index + 1)
    try {
      const html = await getReportResult(generationId)
      if (typeof html !== 'string' || !html.trim()) {
        throw new Error('报告接口没有返回有效的 HTML 内容')
      }
      return html
    } catch (error) {
      // 只有“仍在生成”才继续轮询；生成失败、记录不存在等错误立即展示。
      if (!isReportPendingError(error)) throw error
    }
  }
  throw new Error('报告生成超时，请稍后重试')
}

export function getReportDownloadUrl(generationId, fileType = 'html') {
  return `/api/report/download/${generationId}/${fileType}`
}

export function getMarkdownUrl(generationId) {
  return getReportDownloadUrl(generationId, 'md')
}
