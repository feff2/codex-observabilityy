<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Folder, GitMerge, Search, X } from 'lucide-vue-next'
import type { Breakdown, Task } from './api'
import { duration, number } from './format'
import BreakdownList from './BreakdownList.vue'
import TaskEditor from './TaskEditor.vue'
import TaskTable from './TaskTable.vue'

const props = defineProps<{ tasks: Task[] }>()
const emit = defineEmits<{ open: [id: string]; saved: [id: string] }>()
const query = ref('')
const project = ref('')
const session = ref('')
const page = ref(1)
const selected = ref<string[]>([])
const editing = ref(false)
const pageSize = 25
const projects = computed(() => {
  const values = new Map<string, { id: string; name: string; tasks: number; total: number | null; duration: number | null; sessions: Set<string> }>()
  for (const task of props.tasks) {
    const item = values.get(task.project) ?? { id: task.project, name: task.project_name, tasks: 0, total: null, duration: null, sessions: new Set<string>() }
    item.tasks++
    if (task.total != null) item.total = (item.total ?? 0) + task.total
    if (task.duration != null) item.duration = (item.duration ?? 0) + task.duration
    for (const key of task.sessions ?? [task.session]) if (key) item.sessions.add(key)
    values.set(task.project, item)
  }
  return [...values.values()]
})
const currentProject = computed(() => projects.value.find(item => item.id === project.value))
const sessions = computed(() => currentProject.value?.sessions ?? new Set<string>())
const filteredProjects = computed(() => {
  const term = query.value.trim().toLowerCase()
  return projects.value.filter(item => item.name.toLowerCase().includes(term) || item.id.includes(term)).slice(0, 100)
})
const projectTasks = computed(() => props.tasks.filter(task => task.project === project.value &&
  (!session.value || (task.sessions ?? [task.session]).includes(session.value))))
const models = computed(() => {
  const output = new Map<string, Breakdown>()
  for (const task of projectTasks.value) for (const model of task.models) {
    const record = output.get(model.name) ?? { name: model.name, total: null, responses: 0 }
    if (model.total != null) record.total = (record.total ?? 0) + model.total
    record.responses += model.responses
    output.set(model.name, record)
  }
  return [...output.values()].sort((a, b) => (b.total ?? 0) - (a.total ?? 0))
})
const displayed = computed(() => projectTasks.value.filter(task => [task.title, task.category, task.config, task.cohort, ...task.turns, ...Object.values(task.turn_titles)]
  .some(value => value.toLowerCase().includes(query.value.toLowerCase()))))
const pages = computed(() => Math.max(1, Math.ceil(displayed.value.length / pageSize)))
const groupTasks = computed(() => projectTasks.value.filter(task => selected.value.includes(task.id)))
watch([query, session], () => { page.value = 1 })
watch(pages, n => { page.value = Math.min(n, page.value) })

function selectProject(key: string) {
  project.value = key
  session.value = ''
  query.value = ''
  page.value = 1
  selected.value = []
  editing.value = false
}
function toggle(key: string) {
  selected.value = selected.value.includes(key) ? selected.value.filter(id => id !== key) : [...selected.value, key]
  editing.value = false
}
function saved(key: string) {
  editing.value = false
  selected.value = []
  emit('saved', key)
}
</script>

<template>
  <div v-if="!project" class="card panel">
    <div class="panel-top">
      <div><h2>Проекты</h2><p>{{ number(projects.length) }} всего</p></div>
      <label class="search"><Search :size="15" /><input v-model.trim="query" type="search" aria-label="Поиск проекта" placeholder="Поиск проекта"></label>
    </div>
    <div v-if="filteredProjects.length" class="table-wrap">
      <table>
        <thead><tr><th>Проект</th><th class="num">Сессии</th><th class="num">Задачи</th><th class="num">Токены</th><th class="num">Сумма длительностей задач</th></tr></thead>
        <tbody>
          <tr v-for="item in filteredProjects" :key="item.id">
            <td><button class="task-link" type="button" @click="selectProject(item.id)"><Folder :size="14" /> {{ item.name }}</button></td>
            <td class="num">{{ number(item.sessions.size) }}</td><td class="num">{{ number(item.tasks) }}</td><td class="num">{{ number(item.total) }}</td><td class="num nowrap">{{ duration(item.duration) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty">Проекты не найдены</p>
    <p v-if="projects.length > 100" class="form-help">Показано до 100 проектов. Введите название для поиска.</p>
  </div>
  <template v-else>
    <section class="card panel">
      <div class="panel-top">
        <div><h2>{{ currentProject?.name ?? 'Проект недоступен' }}</h2><p>{{ number(displayed.length) }} задач</p></div>
        <button type="button" class="button" @click="selectProject('')"><X :size="15" /> Все проекты</button>
      </div>
      <div class="filters project-filters">
        <label class="search"><Search :size="15" /><input v-model.trim="query" type="search" aria-label="Поиск задачи" placeholder="Название, метка или ID"></label>
        <select v-model="session" aria-label="Сессия"><option value="">Все сессии</option><option v-for="key in sessions" :key="key" :value="key">{{ key }}</option></select>
        <button type="button" class="button" :disabled="groupTasks.length < 2" @click="editing = !editing"><GitMerge :size="15" /> Объединить ({{ groupTasks.length }})</button>
      </div>
      <TaskTable :tasks="displayed.slice((page - 1) * pageSize, page * pageSize)" selectable :selected="selected" @open="emit('open', $event)" @toggle="toggle" />
      <div v-if="pages > 1" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ pages }}</span><button class="button" :disabled="page === pages" @click="page++">Далее</button></div>
    </section>
    <TaskEditor v-if="editing && groupTasks.length >= 2" :tasks="groupTasks" @saved="saved" @cancel="editing = false" />
    <section class="card panel"><h2>Потребление по моделям</h2><BreakdownList :items="models" /></section>
  </template>
</template>
