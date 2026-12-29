<script setup>
import { onBeforeUnmount, ref, toRef, watch } from 'vue'
import { generateReport, waitForReport, getMarkdownUrl, getReportDownloadUrl } from '../composables/api.js'
import { useReportTasks } from '../composables/useReportTasks.js'

const props = defineProps({
  taskId: String,
  researchQuery: String,
  active: Boolean,
})

const {
  tasks, selectedTaskId, selectedTask, status, loadingTasks, loadingStatus,
  tasksError, statusError, refreshTasks, dispose,
} = useReportTasks(toRef(props, 'taskId'))
const generating = ref(false)
const generationId = ref('')
const reportHtml = ref('')
const error = ref('')
const pollCount = ref(0)
let generationVersion = 0

function taskLabel(task) {
  const date = new Date(task.updated_at)
  return `${task.query} · ${date.toLocaleString('zh-CN', { hour12: false })} · ${task.task_id.slice(0, 8)}`
}

async function startReport() {
  const taskId = selectedTaskId.value
  if (!taskId || status.value?.task_id !== taskId || !status.value?.prepared || loadingStatus.value) {
    error.value = '输入文件未准备就绪'
    return
  }
  generating.value = true
  generationId.value = ''
  error.value = ''
  reportHtml.value = ''
  pollCount.value = 0
  const version = ++generationVersion
  try {
    const res = await generateReport(taskId)
    if (version !== generationVersion || taskId !== selectedTaskId.value) return
    if (res?.generation_id) {
      generationId.value = res.generation_id
      pollResult(res.generation_id)
    } else {
      throw new Error('报告接口没有返回生成任务编号')
    }
  } catch (e) {
    if (version !== generationVersion) return
    error.value = e.message || '报告生成失败'
    generating.value = false
  }
}

async function pollResult(targetGenerationId) {
  try {
    const html = await waitForReport(targetGenerationId, {
      onPoll: count => { pollCount.value = count },
      shouldContinue: () => generationId.value === targetGenerationId,
    })
    if (html === null || generationId.value !== targetGenerationId) return
    reportHtml.value = html
    generating.value = false
  } catch (e) {
    if (generationId.value !== targetGenerationId) return
    error.value = e.message || '报告生成失败'
    reportHtml.value = ''
    generationId.value = ''
    generating.value = false
  }
}

function downloadReport() {
  window.open(getReportDownloadUrl(generationId.value), '_blank')
}

function downloadMarkdown() {
  window.open(getMarkdownUrl(generationId.value), '_blank')
}

watch(selectedTaskId, () => {
  generationVersion++
  generationId.value = ''
  reportHtml.value = ''
  error.value = ''
  generating.value = false
  pollCount.value = 0
}, { flush: 'sync' })

watch(() => props.active, active => {
  if (active) refreshTasks()
}, { immediate: true })

watch(() => props.taskId, () => {
  if (props.active) refreshTasks()
})

onBeforeUnmount(() => {
  generationVersion++
  generationId.value = ''
  dispose()
})
</script>

<template>
  <div class="report-view">
    <header class="view-header stagger-1">
      <div class="header-overline">REPORT</div>
      <h2 class="view-title">综合报告生成</h2>
      <p class="view-desc">选择材料已齐全的历史研究任务，生成综合分析报告</p>
    </header>

    <!-- Status bar -->
    <div class="status-bar stagger-2">
      <div class="status-grid">
        <div class="status-cell" v-if="status">
          <span class="status-key">输入就绪</span>
          <span class="status-val" :class="{ ok: status.prepared }">
            <span class="status-dot" :class="{ ok: status.prepared }"></span>
            {{ status.prepared ? '已就绪' : '未就绪' }}
          </span>
        </div>
        <div class="status-cell" v-if="status?.found_files?.length">
          <span class="status-key">可用文件</span>
          <span class="status-val">{{ status.found_files.length }} 个</span>
        </div>
        <div class="status-cell" v-if="generating">
          <span class="status-key">轮询次数</span>
          <span class="status-val">{{ pollCount }}</span>
        </div>
      </div>
      <button class="refresh-btn" @click="refreshTasks" :disabled="loadingTasks">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M1 4v6h6M23 20v-6h-6"/>
          <path d="M20.49 9A9 9 0 0 0 5.64 5.64L1 10m22 4l-4.64 4.36A9 9 0 0 1 3.51 15"/>
        </svg>
        {{ loadingTasks ? '正在刷新...' : '刷新' }}
      </button>
      <div v-if="selectedTask" class="task-details">
        <p>所选任务编号：<code>{{ selectedTask.task_id }}</code></p>
        <ul v-if="status?.task_id === selectedTaskId" aria-label="当前任务输入文件">
          <li v-for="file in status.found_files" :key="file">{{ file.replace(': ', '/') }}</li>
        </ul>
        <p v-if="loadingStatus">正在核对所选任务的材料...</p>
      </div>
    </div>

    <!-- Generate -->
    <section class="generate-section stagger-3">
      <div class="generate-card">
        <div class="generate-input-wrap">
          <select
            v-model="selectedTaskId"
            aria-label="选择历史研究任务"
            class="generate-input"
            :disabled="loadingTasks || tasks.length === 0"
          >
            <option value="" disabled>{{ loadingTasks ? '正在加载历史任务...' : tasks.length ? '请选择研究任务' : '暂无材料齐全的研究任务' }}</option>
            <option v-for="task in tasks" :key="task.task_id" :value="task.task_id">{{ taskLabel(task) }}</option>
          </select>
          <button class="generate-btn" @click="startReport" :disabled="generating || loadingTasks || loadingStatus || !!tasksError || !selectedTaskId || status?.task_id !== selectedTaskId || !status?.prepared">
            <svg v-if="!generating" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
              <polyline points="14 2 14 8 20 8"/>
              <line x1="12" y1="18" x2="12" y2="12"/>
              <line x1="9" y1="15" x2="15" y2="15"/>
            </svg>
            <span v-if="!generating">生成报告</span>
            <span v-else class="generating-label">
              <span class="gen-dot"></span>
              正在生成报告...
            </span>
          </button>
        </div>
        <p class="generate-hint">选择后将使用该任务的两份研究报告和五章综合研判。新主题请先在“研究”页开始分析。</p>
      </div>
    </section>

    <!-- Error -->
    <div v-if="error || tasksError || statusError" class="error-msg stagger-3" role="alert">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <circle cx="12" cy="12" r="10"/>
        <line x1="15" y1="9" x2="9" y2="15"/>
        <line x1="9" y1="9" x2="15" y2="15"/>
      </svg>
      {{ error || tasksError || statusError }}
    </div>

    <!-- Report output -->
    <section v-if="reportHtml" class="report-output stagger-4">
      <div class="output-toolbar">
        <h3 class="output-title">报告预览</h3>
        <div class="output-actions">
          <button class="action-btn" @click="downloadReport">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
              <polyline points="7 10 12 15 17 10"/>
              <line x1="12" y1="15" x2="12" y2="3"/>
            </svg>
            下载 HTML
          </button>
          <button class="action-btn" @click="downloadMarkdown">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
              <polyline points="14 2 14 8 20 8"/>
            </svg>
            导出 Markdown
          </button>
        </div>
      </div>
      <div class="report-frame" v-html="reportHtml"></div>
    </section>
  </div>
</template>

<style scoped>
/* ================================================================
   ReportView — Editorial report generation
   ================================================================ */

.view-header {
  margin-bottom: 2rem;
}

.header-overline {
  font-family: var(--font-mono);
  font-size: 0.65rem;
  letter-spacing: 0.25em;
  color: var(--amber);
  margin-bottom: 0.5rem;
  opacity: 0.7;
}

.view-title {
  font-size: clamp(1.8rem, 4vw, 2.4rem);
  color: var(--paper);
  margin-bottom: 0.4rem;
  letter-spacing: 0.02em;
}

.view-desc {
  color: var(--paper-dim);
  font-size: 0.9rem;
  line-height: 1.6;
}

/* Status bar */
.status-bar {
  display: flex;
  align-items: flex-start;
  gap: 1.5rem;
  padding: 1.2rem 1.5rem;
  background: var(--ink-light);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  margin-bottom: 1.8rem;
  flex-wrap: wrap;
}

.status-grid {
  display: flex;
  gap: 2.5rem;
  flex-wrap: wrap;
  flex: 1;
}

.status-cell {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.task-details {
  flex-basis: 100%;
  min-width: 0;
  padding-top: 0.8rem;
  border-top: 1px solid var(--border);
  color: var(--paper-dim);
  font-size: 0.75rem;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
.task-details code { color: var(--teal); }
.task-details ul {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem 1.4rem;
  padding-left: 1rem;
  margin-top: 0.4rem;
}

.status-key {
  font-size: 0.68rem;
  color: var(--paper-muted);
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.status-val {
  font-family: var(--font-mono);
  font-size: 0.85rem;
  color: var(--paper-dim);
  display: flex;
  align-items: center;
  gap: 0.4rem;
}
.status-val.ok {
  color: var(--teal);
}

.status-dot {
  width: 6px; height: 6px;
  border-radius: 50%;
  background: var(--paper-muted);
}
.status-dot.ok {
  background: var(--teal);
}

.refresh-btn {
  padding: 0.45rem 1rem;
  background: none;
  color: var(--paper-dim);
  font-size: 0.78rem;
  border: 1px solid var(--border-strong);
  border-radius: 20px;
  display: flex;
  align-items: center;
  gap: 0.4rem;
  white-space: nowrap;
}
.refresh-btn:hover {
  border-color: var(--amber);
  color: var(--amber);
}

/* Generate section */
.generate-card {
  background: var(--ink-light);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 1.5rem;
}

.generate-input-wrap {
  display: flex;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--ink);
  transition: border-color 0.25s, box-shadow 0.25s;
}
.generate-input-wrap:focus-within {
  border-color: var(--teal);
  box-shadow: 0 0 0 3px var(--teal-ghost);
}

.generate-input {
  min-width: 0;
  flex: 1;
  border: none;
  padding: 0.9rem 1.2rem;
  font-size: 0.95rem;
  background: transparent;
  color: var(--paper);
}
.generate-input option { background: var(--ink); color: var(--paper); }

.generate-btn {
  padding: 0.9rem 1.8rem;
  background: var(--teal);
  color: white;
  font-weight: 600;
  font-size: 0.88rem;
  letter-spacing: 0.03em;
  display: flex;
  align-items: center;
  gap: 0.5rem;
  white-space: nowrap;
}
.generate-btn:hover:not(:disabled) {
  filter: brightness(1.15);
}

.generating-label {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.gen-dot {
  width: 7px; height: 7px;
  border-radius: 50%;
  background: white;
  animation: pulse-glow 1.2s ease-in-out infinite;
}

.generate-hint {
  margin-top: 0.8rem;
  font-size: 0.72rem;
  color: var(--paper-muted);
  letter-spacing: 0.03em;
}

/* Error */
.error-msg {
  margin-top: 1.2rem;
  padding: 1rem 1.2rem;
  color: var(--red);
  background: var(--red-ghost);
  border: 1px solid rgba(196, 75, 60, 0.25);
  border-radius: var(--radius);
  font-size: 0.85rem;
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

/* Report output */
.report-output {
  margin-top: 2.5rem;
}

.output-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
  flex-wrap: wrap;
  gap: 1rem;
}

.output-title {
  font-size: 1.15rem;
  color: var(--paper);
  font-family: var(--font-display);
  font-weight: 400;
}

.output-actions {
  display: flex;
  gap: 0.6rem;
}

.action-btn {
  padding: 0.5rem 1.2rem;
  background: var(--ink-light);
  color: var(--amber);
  font-size: 0.8rem;
  border: 1px solid var(--amber-ghost);
  border-radius: 20px;
  display: flex;
  align-items: center;
  gap: 0.4rem;
  transition: border-color 0.2s, background 0.2s;
}
.action-btn:hover {
  border-color: var(--amber);
  background: var(--amber-ghost);
}

.report-frame {
  background: var(--ink-light);
  color: var(--paper);
  padding: 2.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  max-height: 75vh;
  overflow-y: auto;
  font-size: 0.9rem;
  line-height: 1.85;
}
.report-frame :deep(h1),
.report-frame :deep(h2),
.report-frame :deep(h3),
.report-frame :deep(h4) {
  font-family: var(--font-display);
  color: var(--amber);
  margin: 1.5em 0 0.5em;
}
.report-frame :deep(h1) { font-size: 1.8rem; }
.report-frame :deep(h2) { font-size: 1.4rem; }
.report-frame :deep(h3) { font-size: 1.1rem; }
.report-frame :deep(h4) {
  padding: 0.45rem 0.75rem;
  border-left: 3px solid var(--amber);
  background: var(--amber-ghost);
  border-radius: 0 var(--radius) var(--radius) 0;
  font-size: 0.95rem;
}
.report-frame :deep(p) { margin-bottom: 0.8em; }
.report-frame :deep(strong) { color: var(--paper); }
.report-frame :deep(a) { color: var(--amber); }
.report-frame :deep(blockquote) {
  border-left: 2px solid var(--amber);
  padding-left: 1rem;
  margin-left: 0;
  color: var(--paper-dim);
}
.report-frame :deep(code) {
  background: var(--ink);
  padding: 0.2em 0.5em;
  border-radius: 3px;
  font-size: 0.85em;
}
.report-frame :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 1em 0;
}
.report-frame :deep(th),
.report-frame :deep(td) {
  padding: 0.6em 1em;
  border: 1px solid var(--border);
  text-align: left;
}
.report-frame :deep(th) {
  background: var(--ink);
  color: var(--amber);
  font-weight: 500;
}
</style>
