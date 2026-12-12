<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDown, ArrowUpRight, Search } from 'lucide-vue-next'
import type { Breakdown, Task } from './api'
import BreakdownList from './BreakdownList.vue'
import { confidences, number, percent, short } from './format'

const props = defineProps<{ tasks: Task[] }>()
const emit = defineEmits<{ open: [id: string] }>()
const query = ref('')
const filters = ref<'all' | 'flagged'>('all')
const sort = ref<'recent' | 'tokens' | 'implementation' | 'overlap' | 'escalations'>('recent')
const page = ref(1)
const pageSize = 25
const matches = computed(() => props.tasks.filter(task =>
  (filters.value === 'all' || task.flags.length) &&
  [task.title, task.project_name, task.project, task.config, ...task.turns, ...Object.values(task.turn_titles)].some(value => value.toLowerCase().includes(query.value.toLowerCase()))))
const ordered = computed(() => {
  const values = matches.value
  const get = {
    recent: (t: Task) => t.start, tokens: (t: Task) => t.total,
    implementation: (t: Task) => t.metrics.root_impl, overlap: (t: Task) => t.metrics.overlap,
    escalations: (t: Task) => t.metrics.escalations,
  }[sort.value]
  return [...values].sort((a, b) => (get(b) ?? -1) - (get(a) ?? -1))
})
const models = computed(() => {
  const values = new Map<string, Breakdown>()
  for (const task of matches.value) for (const model of task.models) {
    const item = values.get(model.name) ?? { name: model.name, total: null, responses: 0 }
    if (model.total != null) item.total = (item.total ?? 0) + model.total
    item.responses += model.responses
    values.set(model.name, item)
  }
  return [...values.values()].sort((a, b) => (b.total ?? 0) - (a.total ?? 0))
})
const pages = computed(() => Math.max(1, Math.ceil(ordered.value.length / pageSize)))
const summary = computed(() => {
  const values = matches.value
  return {
    count: values.length,
    rootImplementations: values.filter(task => (task.metrics.root_impl ?? 0) >= .5).length,
    overlaps: values.filter(task => (task.metrics.overlap ?? 0) > 0).length,
    escalations: values.reduce((total, task) => total + (task.metrics.escalations ?? 0), 0),
  }
})
watch([query, filters, sort], () => { page.value = 1 })
watch(pages, n => { page.value = Math.min(n, page.value) })
</script>

<template>
  <div class="summary-grid">
    <article class="card kpi"><span>Задачи в выборке</span><strong>{{ number(summary.count) }}</strong></article>
    <article class="card kpi"><span>Доля Root в реализации ≥ 50%</span><strong>{{ number(summary.rootImplementations) }}</strong><small>Задачи, где Root потратил не менее половины токенов в ходах с правками</small></article>
    <article class="card kpi"><span>Общая работа с файлами</span><strong>{{ number(summary.overlaps) }}</strong><small>Задач с пересечением агентов</small></article>
    <article class="card kpi"><span>Эскалации</span><strong>{{ number(summary.escalations) }}</strong><small>Наблюдаемые обращения к Expert</small></article>
  </div>
  <section class="card panel">
    <div class="panel-top">
      <div><h2>Метрики по задачам</h2><p>Доли реализации учитывают все токены ходов с подтверждёнными правками, включая кешированный вход.</p></div>
      <label class="search"><Search :size="15" /><input v-model.trim="query" type="search" aria-label="Поиск по задачам" placeholder="Задача, проект, метка или ID"></label>
    </div>
    <div class="filters project-filters">
      <label><span class="sr-only">Сигналы</span><select v-model="filters"><option value="all">Все задачи</option><option value="flagged">С сигналами</option></select></label>
      <label><span class="sr-only">Сортировка</span><select v-model="sort">
        <option value="recent">Последние</option><option value="tokens">Больше токенов</option><option value="implementation">Выше доля Root в реализации</option><option value="overlap">Больше пересечений</option><option value="escalations">Больше эскалаций</option>
      </select></label>
    </div>
    <div v-if="ordered.length" class="table-wrap">
      <table>
        <thead><tr><th>Задача</th><th class="num">Токены <ArrowDown v-if="sort === 'tokens'" :size="12" /></th><th class="num">Токены Root</th><th class="num">Реализация Root</th><th class="num">Делегировано</th><th class="num">Общие файлы</th><th class="num">Эскалации</th><th class="num">Сигналы</th></tr></thead>
        <tbody>
          <tr v-for="task in ordered.slice((page - 1) * pageSize, page * pageSize)" :key="task.id">
            <td><button class="task-link" type="button" :title="task.turns.join(' · ')" @click="emit('open', task.id)">{{ task.title }} <ArrowUpRight :size="13" /></button><small>{{ task.project_name }}<span v-if="task.config"> · {{ task.config }}</span></small></td>
            <td class="num" :title="number(task.total)">{{ short(task.total) }}</td><td class="num">{{ percent(task.metrics.root_total) }}</td>
            <td class="num">{{ percent(task.metrics.root_impl) }}</td>
            <td class="num">{{ percent(task.metrics.delegated_impl) }}<small v-if="task.metrics.delegated_impl != null">Без кеша {{ percent(task.metrics.delegated_impl_uncached) }}</small></td>
            <td class="num">{{ number(task.metrics.overlap) }}</td><td class="num">{{ number(task.metrics.escalations) }}</td>
            <td class="num" :title="task.flags.map(flag => flag.label + ' · ' + (confidences[flag.confidence] || flag.confidence)).join('\n')">{{ number(task.flags.length) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty">Задачи с этими параметрами не найдены</p>
    <div v-if="pages > 1" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ pages }}</span><button class="button" :disabled="page === pages" @click="page++">Далее</button></div>
    <p class="form-help">Общие файлы и повторы — наблюдения. Посмотрите события задачи, чтобы оценить причины.</p>
  </section>
  <section class="card panel">
    <div class="panel-top"><div><h2>Токены по моделям</h2><p>{{ number(matches.length) }} задач в выборке</p></div></div>
    <BreakdownList :items="models" />
  </section>
</template>
