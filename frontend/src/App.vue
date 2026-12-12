<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { Activity, ArrowLeft, ArrowRight, CircleGauge, Database, FlaskConical, FolderKanban, GitBranch, Layers3, PencilLine, Radio, RefreshCw, Settings2, Terminal } from 'lucide-vue-next'
import type { Dashboard, Detail } from './api'
import { request } from './api'
import { confidences, number, percent, short, statuses, time } from './format'
import BreakdownList from './BreakdownList.vue'
import EfficiencyView from './EfficiencyView.vue'
import ExperimentsView from './ExperimentsView.vue'
import ProjectsView from './ProjectsView.vue'
import QuotaPanel from './QuotaPanel.vue'
import SeriesChart from './SeriesChart.vue'
import SettingsView from './SettingsView.vue'
import TaskDetail from './TaskDetail.vue'
import TaskEditor from './TaskEditor.vue'
import TaskTable from './TaskTable.vue'

const menu = [
  { path: '', name: 'Обзор', icon: CircleGauge },
  { path: '/projects', name: 'Проекты', icon: FolderKanban },
  { path: '/efficiency', name: 'Эффективность', icon: Activity },
  { path: '/experiments', name: 'Эксперименты', icon: FlaskConical },
  { path: '/settings', name: 'Настройки', icon: Settings2 },
]
const dashboard = shallowRef<Dashboard>()
const detail = shallowRef<Detail>()
const error = ref('')
const busy = ref(false)
const route = ref(window.location.hash.slice(1))
const roleMode = ref(false)
const period = ref(7)
const now = ref(Date.now() / 1000)
const edit = ref(false)
let timer: number | undefined
let pendingRefresh = false
let pendingDashboard = false
const tab = computed(() => menu.find(item => item.path === route.value)?.path ?? '')
const detailId = computed(() => {
  try { return route.value.startsWith('/tasks/') ? decodeURIComponent(route.value.slice(7)) : '' }
  catch { return '' }
})
const currentDetail = computed(() => detail.value?.id === detailId.value ? detail.value : undefined)
const recentTasks = computed(() => dashboard.value?.tasks.slice(0, 10) ?? [])
const runningTasks = computed(() => dashboard.value?.tasks.filter(task => task.status === 'running') ?? [])
const activeSessions = computed(() => new Set(runningTasks.value.flatMap(task => task.sessions || [task.session])).size)
const selectedDays = computed(() => {
  const values = new Map((dashboard.value?.daily ?? []).map(day => [day.day, day]))
  const today = new Date(now.value * 1000)
  return Array.from({ length: period.value }, (_, index) => {
    const day = new Date(today.getFullYear(), today.getMonth(), today.getDate() - period.value + 1 + index)
    const key = [day.getFullYear(), String(day.getMonth() + 1).padStart(2, '0'), String(day.getDate()).padStart(2, '0')].join('-')
    return { day, record: values.get(key) }
  })
})
const usageSeries = computed(() => selectedDays.value.map(({ day, record }) => ({ x: day.valueOf() / 1000, y: record?.total ?? null })))
const dailyTotal = computed(() => {
  const totals = usageSeries.value.flatMap(d => d.y == null ? [] : [d.y])
  return totals.length ? totals.reduce((total, current) => total + current, 0) : null
})
const dailyEstimates = computed(() => selectedDays.value.reduce((sum, day) => sum + (day.record?.estimates ?? 0), 0))
const dailyMeasured = computed(() => selectedDays.value.reduce((sum, day) => sum + (day.record?.measured_total ?? 0), 0))
const cacheRate = computed(() => {
  const { cached, input } = dashboard.value || {}
  return cached == null || !input ? null : cached / input
})
const flags = computed(() => {
  const items = []
  for (const task of dashboard.value?.tasks ?? []) for (const flag of task.flags) {
    items.push({ ...flag, task })
    if (items.length >= 5) return items
  }
  return items
})

async function refresh(forceDashboard = false) {
  if (busy.value) {
    pendingRefresh = true
    if (forceDashboard) pendingDashboard = true
    return
  }
  busy.value = true
  const requestedId = detailId.value
  try {
    if (!requestedId || !dashboard.value || forceDashboard) dashboard.value = await request<Dashboard>('/dashboard')
    if (requestedId && requestedId === detailId.value && !forceDashboard) {
      const current = await request<Detail>('/tasks/' + encodeURIComponent(requestedId))
      if (detailId.value === requestedId) detail.value = current
    }
    error.value = ''
  } catch (problem) {
    if (requestedId === detailId.value) error.value = problem instanceof Error ? problem.message : 'Не удалось прочитать данные'
  } finally {
    now.value = Date.now() / 1000
    busy.value = false
    window.clearTimeout(timer)
    const delay = dashboard.value?.updated == null && !dashboard.value?.error ? 2 : dashboard.value?.settings.interval ?? 5
    timer = window.setTimeout(() => { void refresh() }, delay * 1000)
    if (pendingRefresh || requestedId !== detailId.value) {
      const force = pendingDashboard
      pendingRefresh = pendingDashboard = false
      void refresh(force)
    }
  }
}

function openTask(id: string) { window.location.hash = '/tasks/' + encodeURIComponent(id) }
function hashChanged() {
  route.value = window.location.hash.slice(1)
  error.value = ''
  edit.value = false
  window.scrollTo(0, 0)
  void refresh()
}
async function savedTask(key: string) {
  edit.value = false
  await refresh(true)
  if (key && key !== detailId.value) openTask(key)
  else if (key) await refresh()
  else window.location.hash = '/projects'
}
async function mergeTask(key: string) {
  await refresh(true)
  openTask(key)
}

onMounted(() => { window.addEventListener('hashchange', hashChanged); void refresh() })
onUnmounted(() => { window.removeEventListener('hashchange', hashChanged); window.clearTimeout(timer) })
</script>

<template>
  <div class="shell">
    <aside class="sidebar">
      <a href="#" class="brand"><span class="brand-icon"><Terminal :size="21" stroke-width="2.2" /></span><span>Codex<small>OBSERVABILITY</small></span></a>
      <nav aria-label="Основное меню">
        <a v-for="item in menu" :key="item.path" :href="'#' + item.path" :class="{ active: tab === item.path && !detailId }" :aria-current="tab === item.path && !detailId ? 'page' : undefined"><component :is="item.icon" :size="17" /> {{ item.name }}</a>
      </nav>
      <div class="local"><Database :size="16" /><div>Локальные данные<small>SQLite · localhost</small></div></div>
    </aside>
    <main>
      <header class="topbar">
        <div class="breadcrumbs">Рабочая область <span>/</span> <b>{{ detailId ? 'Задача' : menu.find(item => item.path === tab)?.name }}</b></div>
        <div class="top-actions">
          <span v-if="dashboard?.scanning" class="indicator waiting"><Radio :size="14" /> Индексация</span>
          <span v-else-if="dashboard?.updated" class="indicator"><span class="signal"></span> {{ time(dashboard.updated) }}</span>
          <button type="button" class="icon-button" aria-label="Обновить данные" title="Обновить данные" :disabled="busy" @click="refresh()"><RefreshCw :size="16" /></button>
        </div>
      </header>
      <div class="workspace">
        <p v-if="error" class="alert" role="alert">{{ error }}</p>
        <template v-if="detailId">
          <a class="back" href="#/projects"><ArrowLeft :size="16" /> К проектам</a>
          <template v-if="currentDetail">
            <div class="page-head">
              <div><p>{{ currentDetail.project_name }}</p><h1 :title="currentDetail.turns.join(' · ')">{{ currentDetail.title }}</h1></div>
              <div class="filters">
                <span class="pill" :class="'state-' + currentDetail.status">{{ statuses[currentDetail.status] || currentDetail.status }}</span>
                <span class="pill" title="Достоверность атрибуции">{{ confidences[currentDetail.confidence] || currentDetail.confidence }}</span>
                <button class="button" type="button" :aria-expanded="edit" @click="edit = !edit"><PencilLine :size="15" /> Разметка</button>
              </div>
            </div>
            <div v-if="currentDetail.config || currentDetail.category || currentDetail.cohort" class="filters"><span v-if="currentDetail.config" class="pill">{{ currentDetail.config }}</span><span v-if="currentDetail.category" class="pill">{{ currentDetail.category }}</span><span v-if="currentDetail.cohort" class="pill">{{ currentDetail.cohort }}</span></div>
            <TaskEditor v-if="edit" :key="'edit-' + currentDetail.id" :tasks="[currentDetail]" @saved="savedTask" @cancel="edit = false" />
            <TaskDetail :key="currentDetail.id" :task="currentDetail" />
          </template>
          <p v-else-if="!error" class="card empty">Загрузка задачи…</p>
        </template>
        <template v-else>
          <div class="page-head">
            <div>
              <h1>{{ menu.find(item => item.path === tab)?.name }}</h1>
              <p v-if="!tab">Телеметрия Codex Desktop и CLI</p>
              <p v-else-if="tab === '/projects' && dashboard?.settings.mask_projects">Названия проектов скрыты. Показать имена папок можно в <a class="task-link" href="#/settings">настройках</a>.</p>
              <p v-else-if="tab === '/projects'">Задачи, сессии и потребление по проектам</p>
              <p v-else-if="tab === '/efficiency'">Распределение работы между агентами</p>
              <p v-else-if="tab === '/experiments'">Сравнение сопоставимых задач по меткам конфигурации</p>
            </div>
            <span v-if="!tab" class="subtle"><Radio :size="15" /> Локальный сбор</span>
          </div>
          <div v-if="!dashboard && !error" class="card empty" role="status">Загрузка телеметрии…</div>
          <template v-if="dashboard">
            <p v-if="dashboard.error && tab !== '/settings'" class="alert" role="alert">{{ dashboard.error }}</p>
            <p v-if="dashboard.scanning && !dashboard.tasks.length" class="card empty" role="status">Импорт журналов. Данные появятся после обработки событий.</p>
            <ProjectsView v-if="tab === '/projects'" :tasks="dashboard.tasks" @open="openTask" @saved="mergeTask" />
            <EfficiencyView v-else-if="tab === '/efficiency'" :tasks="dashboard.tasks" @open="openTask" />
            <ExperimentsView v-else-if="tab === '/experiments'" :tasks="dashboard.tasks" @open="openTask" />
            <SettingsView v-else-if="tab === '/settings'" :dashboard="dashboard" @saved="refresh(true)" />
            <template v-else>
              <div class="summary-grid">
                <article class="card kpi"><span><Activity :size="16" />Активные задачи</span><strong>{{ number(runningTasks.length) }}</strong><small>{{ number(activeSessions) }} активных сессий</small></article>
                <article class="card kpi"><span><Layers3 :size="16" />Токены за {{ period === 7 ? '7 дней' : 'сегодня' }}</span><strong :title="number(dailyTotal)">{{ short(dailyTotal) }}</strong><small v-if="dailyEstimates">{{ short(dailyMeasured) }} по ответам · {{ number(dailyEstimates) }} оценок</small><small v-else>{{ number(dashboard.responses) }} ответов за всю историю</small></article>
                <article class="card kpi"><span><Database :size="16" />Попадания в кеш</span><strong>{{ percent(cacheRate) }}</strong><small>{{ short(dashboard.cached) }} токенов из кеша за всю историю</small></article>
                <article class="card kpi"><span><GitBranch :size="16" />Ходы вне атрибуции</span><strong>{{ number(dashboard.unassigned.turns) }}</strong><a class="task-link" href="#/settings">{{ short(dashboard.unassigned.total) }} токенов <ArrowRight :size="12" /></a></article>
              </div>
              <div class="dashboard-grid">
                <section class="card panel">
                  <div class="panel-top"><div><h2>Потребление токенов</h2><p>Токены по дате ответа</p></div><div class="segmented" aria-label="Период"><button :aria-pressed="period === 1" @click="period = 1">Сегодня</button><button :aria-pressed="period === 7" @click="period = 7">7 дней</button></div></div>
                  <SeriesChart :points="usageSeries" label="Токены" calendar />
                </section>
                <QuotaPanel :limits="dashboard.limits" :now="now" />
              </div>
              <section class="card panel">
                <div class="panel-top"><div><h2>Последние задачи</h2><p>{{ number(dashboard.tasks.length) }} всего</p></div><a class="back" href="#/projects">Все проекты <ArrowRight :size="15" /></a></div>
                <TaskTable :tasks="recentTasks" @open="openTask" />
              </section>
              <div class="two-col">
                <section class="card panel">
                  <div class="panel-top"><h2>Распределение токенов</h2><div class="segmented" aria-label="Разрез"><button :aria-pressed="!roleMode" @click="roleMode = false">Модели</button><button :aria-pressed="roleMode" @click="roleMode = true">Роли</button></div></div>
                  <BreakdownList :items="(roleMode ? dashboard.roles : dashboard.models).slice(0, 10)" :is-roles="roleMode" />
                </section>
                <section class="card panel">
                  <h2>Сигналы оркестрации</h2>
                  <ul v-if="flags.length" class="signal-list">
                    <li v-for="(flag, index) in flags" :key="index"><button type="button" @click="openTask(flag.task.id)"><div><strong>{{ flag.label }}</strong><small>{{ flag.task.title }} · {{ confidences[flag.confidence] || flag.confidence }}</small></div><ArrowRight :size="15" /></button></li>
                  </ul>
                  <p v-else class="empty">Потенциальные проблемы не обнаружены</p>
                </section>
              </div>
            </template>
          </template>
        </template>
      </div>
    </main>
  </div>
</template>
