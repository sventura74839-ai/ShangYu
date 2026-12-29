<script setup lang="ts">
import { ref, reactive, onMounted } from 'vue'
import { useApi } from '@/composables/useApi'
import type { DbInitRequest, Platform } from '@/types'

const api = useApi()
const platformList = ref<Platform[]>([])
const dbStatus = ref<'idle' | 'running' | 'success' | 'error'>('idle')
const dbResult = ref<string>('')
const dbElapsed = ref(0)
const dbError = ref<string | null>(null)
const dbConfigLoading = ref(true)
const dbConfigLoaded = ref(false)
const dbConfigError = ref<string | null>(null)

const dbForm = reactive({
  host: '127.0.0.1',
  port: 3306,
  user: 'root',
  password: '',
  db_name: 'media_crawler',
  charset: 'utf8mb4',
})

async function loadDbConfig() {
  dbConfigLoading.value = true
  dbConfigLoaded.value = false
  dbConfigError.value = null
  try {
    const config = await api.fetchDbConfig()
    Object.assign(dbForm, {
      host: config.host,
      port: config.port,
      user: config.user,
      password: config.password,
      db_name: config.db_name,
      charset: config.charset,
    })
    dbConfigLoaded.value = true
  } catch (e: any) {
    dbConfigError.value = `加载已保存的数据库配置失败：${e.message || '请稍后重试'}`
  } finally {
    dbConfigLoading.value = false
  }
}

async function loadPlatforms() {
  try {
    const opts = await api.fetchConfigOptions()
    platformList.value = opts.supported_platforms
  } catch {}
}

onMounted(() => {
  void loadDbConfig()
  void loadPlatforms()
})

async function handleInitDb() {
  if (dbConfigLoading.value || !dbConfigLoaded.value || dbStatus.value === 'running') return
  dbStatus.value = 'running'
  dbResult.value = ''
  dbError.value = null
  try {
    const request: DbInitRequest = { ...dbForm }
    const res = await api.initDb(request)
    if (res.success) {
      dbStatus.value = 'success'
      dbResult.value = res.message
      dbElapsed.value = res.elapsed_seconds
      await loadDbConfig()
    } else {
      dbStatus.value = 'error'
      dbError.value = res.error || '初始化失败'
    }
  } catch (e: any) {
    dbStatus.value = 'error'
    dbError.value = e.message
  }
}
</script>

<template>
  <div class="p-6 space-y-6 animate-fade-in">
    <div>
      <h2 class="text-lg font-display font-semibold text-terminal-text">设置</h2>
      <p class="text-sm text-terminal-muted mt-0.5">数据库初始化与系统信息</p>
    </div>

    <!-- 数据库初始化表单 -->
    <div class="bg-terminal-panel border border-terminal-border rounded-lg p-5 max-w-lg">
      <h3 class="text-sm font-display font-semibold text-terminal-text mb-4">数据库初始化</h3>

      <p v-if="dbConfigLoading" class="text-xs text-terminal-muted mb-3">正在加载已保存的数据库配置...</p>
      <div v-if="dbConfigError" class="text-sm text-terminal-red mb-3">
        <p>{{ dbConfigError }}</p>
        <button type="button" @click="loadDbConfig" class="mt-1 underline">重新加载</button>
      </div>

      <fieldset :disabled="dbConfigLoading || !dbConfigLoaded || dbStatus === 'running'" class="grid grid-cols-2 gap-3 mb-4">
        <div>
          <label class="text-xs text-terminal-muted">主机地址</label>
          <input
            v-model="dbForm.host"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
            placeholder="127.0.0.1"
          />
        </div>
        <div>
          <label class="text-xs text-terminal-muted">端口</label>
          <input
            v-model.number="dbForm.port"
            type="number"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
          />
        </div>
        <div>
          <label class="text-xs text-terminal-muted">用户名</label>
          <input
            v-model="dbForm.user"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
            placeholder="root"
          />
        </div>
        <div>
          <label class="text-xs text-terminal-muted">密码</label>
          <input
            v-model="dbForm.password"
            type="password"
            autocomplete="new-password"
            placeholder="请输入数据库密码"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
          />
          <p v-if="dbConfigLoaded" class="mt-1 text-xs text-terminal-muted">
            已加载当前密码；修改后验证连接并保存
          </p>
        </div>
        <div>
          <label class="text-xs text-terminal-muted">数据库名 <span class="text-terminal-muted/60">（请先在 MySQL 中创建此库）</span></label>
          <input
            v-model="dbForm.db_name"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
            placeholder="media_crawler"
          />
        </div>
        <div>
          <label class="text-xs text-terminal-muted">字符集</label>
          <select
            v-model="dbForm.charset"
            class="w-full mt-1 bg-terminal-bg border border-terminal-border rounded px-3 py-1.5 text-sm font-mono text-terminal-text focus:border-terminal-green focus:outline-none"
          >
            <option value="utf8mb4">utf8mb4</option>
            <option value="utf8">utf8</option>
          </select>
        </div>
      </fieldset>

      <button
        @click="handleInitDb"
        :disabled="dbConfigLoading || !dbConfigLoaded || dbStatus === 'running'"
        class="px-5 py-2 rounded text-sm font-semibold font-display transition-all"
        :class="dbStatus === 'running'
          ? 'bg-terminal-muted text-terminal-bg cursor-wait'
          : dbStatus === 'success'
            ? 'bg-terminal-green text-black'
            : dbStatus === 'error'
              ? 'bg-terminal-red text-white'
              : 'bg-terminal-blue text-white hover:bg-terminal-blue/80'"
      >
        <span v-if="dbStatus === 'running'" class="spinner inline-block mr-2">◌</span>
        {{ dbStatus === 'idle' ? '验证、保存并初始化' : dbStatus === 'running' ? '验证并保存中...' :
           dbStatus === 'success' ? '保存并初始化成功' : '保存失败 (点击重试)' }}
      </button>

      <div v-if="dbStatus === 'success'" class="mt-3 text-sm text-terminal-green font-mono">
        {{ dbResult }} · 耗时 {{ dbElapsed }}s
      </div>
      <div v-if="dbStatus === 'error' && dbError" class="mt-3 text-sm text-terminal-red font-mono">
        {{ dbError }}
      </div>
    </div>

    <!-- 平台信息 -->
    <div>
      <h3 class="text-sm font-display font-semibold text-terminal-text mb-3">支持的平台</h3>
      <div class="grid grid-cols-4 gap-3">
        <div
          v-for="p in platformList" :key="p.value"
          class="bg-terminal-panel border border-terminal-border rounded-lg p-3 hover:border-terminal-border/60 transition-colors"
        >
          <div class="font-display text-sm font-semibold text-terminal-text">{{ p.label }}</div>
          <div class="text-xs text-terminal-muted font-mono mt-0.5">{{ p.value }}</div>
          <div class="text-xs text-terminal-muted mt-1.5 leading-relaxed">{{ p.description }}</div>
        </div>
      </div>
    </div>
  </div>
</template>
