import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { ref } from 'vue'
import { useReportTasks } from '../src/composables/useReportTasks.js'

const originalFetch = globalThis.fetch
const states = []
afterEach(() => {
  for (const state of states.splice(0)) state.dispose()
  globalThis.fetch = originalFetch
})
const tasks = [
  { task_id: 'a'.repeat(32), query: '九寨沟事件', updated_at: '2026-11-17T00:00:00Z' },
  { task_id: 'b'.repeat(32), query: '2026年的ai发展', updated_at: '2026-11-16T00:00:00Z' },
]
const files = ['insight: report.md', 'media: report.md', 'host: judgements.json']
const json = value => new Response(JSON.stringify(value), { headers: { 'content-type': 'application/json' } })
const settle = () => new Promise(resolve => setImmediate(resolve))
function makeStorage(initial = '') {
  const values = new Map(initial ? [['selectedReportTaskId', initial]] : [])
  return { getItem: key => values.get(key) || null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) }
}
function makeState(current = tasks[0].task_id, storage = makeStorage()) {
  const state = useReportTasks(ref(current), { storage })
  states.push(state)
  return state
}
function normalFetch(url) {
  if (url === '/api/report/tasks') return Promise.resolve(json({ tasks }))
  const taskId = new URL(url, 'http://localhost').searchParams.get('task_id')
  return Promise.resolve(json({ task_id: taskId, prepared: true, found_files: files }))
}

test('restored selection uses its own task ID and file status', async () => {
  globalThis.fetch = normalFetch
  const storage = makeStorage(tasks[1].task_id)
  const state = makeState(tasks[0].task_id, storage)
  await state.refreshTasks()
  await settle()
  assert.equal(state.selectedTask.value.query, '2026年的ai发展')
  assert.equal(state.status.value.task_id, tasks[1].task_id)
  assert.deepEqual(state.status.value.found_files, files)
})

test('switching tasks immediately clears old files and ignores a late old response', async () => {
  let resolveOld
  globalThis.fetch = url => {
    if (url === '/api/report/tasks') return Promise.resolve(json({ tasks }))
    const taskId = new URL(url, 'http://localhost').searchParams.get('task_id')
    if (taskId === tasks[0].task_id) return new Promise(resolve => { resolveOld = resolve })
    return normalFetch(url)
  }
  const state = makeState()
  await state.refreshTasks()
  state.selectedTaskId.value = tasks[1].task_id
  assert.equal(state.status.value, null)
  await settle()
  resolveOld(json({ task_id: tasks[0].task_id, prepared: true, found_files: ['wrong old file'] }))
  await settle()
  assert.equal(state.status.value.task_id, tasks[1].task_id)
  assert.deepEqual(state.status.value.found_files, files)
})

test('stale stored task is replaced with an eligible task', async () => {
  globalThis.fetch = normalFetch
  const state = makeState(tasks[1].task_id, makeStorage('missing-task'))
  await state.refreshTasks()
  await settle()
  assert.equal(state.selectedTaskId.value, tasks[1].task_id)
})

test('empty task list clears cached selection and status', async () => {
  globalThis.fetch = async () => json({ tasks: [] })
  const state = makeState(tasks[0].task_id, makeStorage(tasks[0].task_id))
  await state.refreshTasks()
  assert.equal(state.selectedTaskId.value, '')
  assert.equal(state.status.value, null)
})

test('mismatched status response cannot enable generation for another task', async () => {
  globalThis.fetch = async url => url === '/api/report/tasks'
    ? json({ tasks }) : json({ task_id: tasks[1].task_id, prepared: true, found_files: files })
  const state = makeState()
  await state.refreshTasks()
  await settle()
  assert.equal(state.status.value, null)
  assert.match(state.statusError.value, /不一致/)
})

test('fresh selection instance restores choice without changing current research task', async () => {
  globalThis.fetch = normalFetch
  const storage = makeStorage()
  const current = ref(tasks[0].task_id)
  const first = useReportTasks(current, { storage })
  states.push(first)
  await first.refreshTasks()
  first.selectedTaskId.value = tasks[1].task_id
  await settle()
  assert.equal(current.value, tasks[0].task_id)
  first.dispose()
  const restored = makeState(current.value, storage)
  await restored.refreshTasks()
  await settle()
  assert.equal(restored.selectedTaskId.value, tasks[1].task_id)
  assert.equal(restored.status.value.task_id, tasks[1].task_id)
})
