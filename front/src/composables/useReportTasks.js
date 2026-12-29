import { computed, ref, watch } from 'vue'
import { getReportTasks, getReportStatus } from '../services/reportApi.js'

const STORAGE_KEY = 'selectedReportTaskId'

export function useReportTasks(currentTaskId, { storage = globalThis.localStorage } = {}) {
  const tasks = ref([])
  const selectedTaskId = ref('')
  const status = ref(null)
  const loadingTasks = ref(false)
  const loadingStatus = ref(false)
  const tasksError = ref('')
  const statusError = ref('')
  const rememberedTaskId = storage?.getItem(STORAGE_KEY) || ''
  let listVersion = 0
  let statusVersion = 0

  const selectedTask = computed(() => tasks.value.find(task => task.task_id === selectedTaskId.value))

  async function refreshStatus() {
    const taskId = selectedTaskId.value
    const version = ++statusVersion
    status.value = null
    statusError.value = ''
    if (!taskId) {
      loadingStatus.value = false
      return
    }
    loadingStatus.value = true
    try {
      const result = await getReportStatus(taskId)
      if (version !== statusVersion || taskId !== selectedTaskId.value) return
      if (result.task_id !== taskId) throw new Error('返回的材料与所选任务不一致，请刷新重试')
      status.value = result
    } catch (error) {
      if (version === statusVersion) statusError.value = error.message || '读取任务材料失败'
    } finally {
      if (version === statusVersion) loadingStatus.value = false
    }
  }

  const stopSelectionWatch = watch(selectedTaskId, taskId => {
    if (taskId) storage?.setItem(STORAGE_KEY, taskId)
    else storage?.removeItem(STORAGE_KEY)
    refreshStatus()
  }, { flush: 'sync' })

  async function refreshTasks() {
    const version = ++listVersion
    loadingTasks.value = true
    tasksError.value = ''
    try {
      const result = await getReportTasks()
      if (version !== listVersion) return
      if (!Array.isArray(result.tasks)) throw new Error('历史任务列表格式不正确')
      tasks.value = result.tasks
      const eligible = new Set(tasks.value.map(task => task.task_id))
      const nextId = [selectedTaskId.value, rememberedTaskId, currentTaskId.value]
        .find(taskId => taskId && eligible.has(taskId)) || tasks.value[0]?.task_id || ''
      if (nextId === selectedTaskId.value) await refreshStatus()
      else selectedTaskId.value = nextId
    } catch (error) {
      if (version === listVersion) tasksError.value = error.message || '读取历史研究任务失败'
    } finally {
      if (version === listVersion) loadingTasks.value = false
    }
  }

  function dispose() {
    listVersion++
    statusVersion++
    stopSelectionWatch()
  }

  return {
    tasks, selectedTaskId, selectedTask, status, loadingTasks, loadingStatus,
    tasksError, statusError, refreshTasks, dispose,
  }
}
