<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { AlertTriangle, GitBranch, Layers3, Timer, Workflow, X } from 'lucide-vue-next'
import type { Agent, Detail } from './api'
import { confidences, date, duration, id, kinds, number, percent, role, time } from './format'
import AgentTable from './AgentTable.vue'
import BreakdownList from './BreakdownList.vue'
import EventTable from './EventTable.vue'
import TaskActivity from './TaskActivity.vue'

const props = defineProps<{ task: Detail }>()
const thread = ref('')
const turn = ref('')
const kind = ref('')
const evidence = ref('')
const timeline = ref<HTMLElement>()
const page = ref(1)
const pageSize = 60
const agentsPage = ref(1)
const agentsPageSize = 25
const events = computed(() => props.task.events.filter(e => (evidence.value ? (e.id === evidence.value || e.turn === evidence.value) : true) &&
  (!thread.value || e.thread === thread.value) && (!turn.value || e.turn === turn.value) && (!kind.value || e.kind === kind.value)))
const threads = computed(() => [...new Map(props.task.agents.map(a => [a.thread, role(a.role) + ' · ' + id(a.thread)]))])
const types = computed(() => [...new Set(props.task.events.map(e => e.kind))].sort())
const pages = computed(() => Math.max(1, Math.ceil(events.value.length / pageSize)))
const agentPages = computed(() => Math.max(1, Math.ceil(props.task.agents.length / agentsPageSize)))
const agents = computed(() => props.task.agents.slice((agentsPage.value - 1) * agentsPageSize, agentsPage.value * agentsPageSize))
const scaleEnd = computed(() => props.task.end ?? props.task.events[props.task.events.length - 1]?.ts ?? props.task.start)
const width = computed(() => Math.max(1, scaleEnd.value - props.task.start))
const shares: [string, string][] = [
  ['root_total', 'Все токены Root'], ['root_uncached', 'Некешированные входные Root'],
  ['root_output', 'Выходные Root'], ['root_reasoning', 'Рассуждения Root'],
  ['root_impl', 'Реализация Root'], ['delegated_impl', 'Реализация субагентов'],
  ['cache_hit', 'Кеш'], ['escalation_rate', 'Частота эскалаций'],
]
const counts: [string, string][] = [
  ['coordination', 'Операции координации'], ['escalations', 'Обращения к Expert'], ['model_switches', 'Переключения к Astra'],
  ['reads', 'Уникальные прочитанные файлы'], ['edits', 'Уникальные изменённые файлы'], ['overlap', 'Файлы с несколькими агентами'],
  ['repeat_reads', 'Повторные чтения'], ['tests', 'Запуски тестов'], ['root_tests', 'Запуски тестов Root'], ['repeat_tests', 'Повторные запуски тестов'],
  ['failed', 'Неудачные операции'], ['questions', 'Уточнения Root'],
]
watch([thread, turn, kind, evidence, () => props.task.id], () => { page.value = 1 })
watch(pages, value => { page.value = Math.min(page.value, value) })
watch(agentPages, value => { agentsPage.value = Math.min(agentsPage.value, value) })

function lane(agent: Agent) {
  const offset = Math.min(100, Math.max(0, (agent.start - props.task.start) / width.value * 100))
  return { left: offset + '%', width: Math.min(100 - offset, Math.max(.5, ((agent.end ?? scaleEnd.value) - agent.start) / width.value * 100)) + '%' }
}
async function showEvidence(key: string) {
  evidence.value = key
  thread.value = ''
  turn.value = ''
  kind.value = ''
  await nextTick()
  timeline.value?.scrollIntoView({ block: 'start', behavior: 'instant' })
  timeline.value?.focus({ preventScroll: true })
}
function selectAgent(agent: Agent) {
  const selected = thread.value === agent.thread && turn.value === agent.turn
  thread.value = selected ? '' : agent.thread
  turn.value = selected ? '' : agent.turn
  evidence.value = ''
}
</script>

<template>
  <div class="summary-grid">
    <article class="card kpi"><span><Layers3 :size="16" />Токены</span><strong>{{ number(task.total) }}</strong><small>{{ number(task.responses) }} ответов моделей<span v-if="task.estimates"> · с оценками</span></small></article>
    <article class="card kpi"><span><Timer :size="16" />Длительность</span><strong>{{ duration(task.duration) }}</strong><small>{{ date(task.start) }} → {{ date(task.end) }}</small></article>
    <article class="card kpi"><span><GitBranch :size="16" />Запуски агентов</span><strong>{{ number(task.metrics.spawns) }}</strong><small>Пик одновременно: {{ number(task.metrics.peak) }}</small></article>
    <article class="card kpi" title="Все токены ходов с подтверждёнными правками. Без кеша вычитается только кешированный вход.">
      <span><Workflow :size="16" />Делегирование реализации</span>
      <strong>{{ percent(task.metrics.delegated_impl) }}</strong>
      <small v-if="task.metrics.delegated_impl != null">
        {{ number(task.metrics.delegated_impl_tokens) }} из {{ number(task.metrics.impl_tokens) }} токенов<br>
        Без кеша <b>{{ percent(task.metrics.delegated_impl_uncached) }}</b>
        <template v-if="task.metrics.impl_uncached_tokens != null"> · {{ number(task.metrics.delegated_impl_uncached_tokens) }} из {{ number(task.metrics.impl_uncached_tokens) }}</template>
      </small>
      <small v-else>Недостаточно данных о токенах ходов с правками</small>
    </article>
  </div>
  <div class="two-col">
    <section class="card panel">
      <h2>Учёт токенов</h2>
      <dl class="facts">
        <div><dt>Измерено по ответам</dt><dd>{{ number(task.measured_total) }}</dd></div>
        <div v-if="task.estimates"><dt>Приблизительные записи</dt><dd>{{ number(task.estimates) }}</dd></div>
        <div><dt>Входные</dt><dd>{{ number(task.input) }}</dd></div><div><dt>Из кеша</dt><dd>{{ number(task.cached) }}</dd></div>
        <div><dt>Без кеша</dt><dd>{{ number(task.uncached) }}</dd></div><div><dt>Выходные</dt><dd>{{ number(task.output) }}</dd></div>
        <div><dt>Из них рассуждения</dt><dd>{{ number(task.reasoning) }}</dd></div>
        <div><dt>Единицы бюджета из журнала</dt><dd>{{ number(task.budget) }}</dd></div>
      </dl>
    </section>
    <section class="card panel"><h2>Фактические модели</h2><BreakdownList :items="task.models" /></section>
  </div>
  <div class="two-col">
    <section class="card panel"><h2>Доли по задаче</h2><dl class="facts"><div v-for="[key, label] in shares" :key="key"><dt>{{ label }}</dt><dd>{{ percent(task.metrics[key]) }}</dd></div></dl></section>
    <section class="card panel"><h2>Активность</h2><dl class="facts"><div v-for="[key, label] in counts" :key="key"><dt>{{ label }}</dt><dd>{{ number(task.metrics[key]) }}</dd></div></dl></section>
  </div>
  <section class="card panel">
    <div class="panel-top"><div><h2>Агенты</h2><p>{{ threads.length }} потоков · {{ task.agents.length }} ходов</p></div></div>
    <AgentTable :agents="agents" :hierarchy="task.agents" />
    <div v-if="agentPages > 1" class="pagination"><button class="button" :disabled="agentsPage === 1" @click="agentsPage--">Назад</button><span>{{ agentsPage }} / {{ agentPages }}</span><button class="button" :disabled="agentsPage === agentPages" @click="agentsPage++">Далее</button></div>
  </section>
  <section class="card panel">
    <div class="panel-top"><div><h2>Сигналы оркестрации</h2><p>Эвристические оценки и подтверждающие события</p></div><AlertTriangle :size="18" class="attention" /></div>
    <ul v-if="task.flags.length" class="evidence-list">
      <li v-for="(flag, index) in task.flags" :key="index">
        <div><strong>{{ flag.label }}</strong><small>Достоверность: {{ confidences[flag.confidence] || flag.confidence }}</small></div>
        <div class="filters"><button v-for="key in flag.evidence" :key="key" class="button evidence-id mono" type="button" :title="key" @click="showEvidence(key)">{{ id(key) }}</button></div>
      </li>
    </ul>
    <p v-else class="empty">Потенциальные проблемы не обнаружены</p>
    <p v-if="(task.metrics.questions ?? 0) >= 2" class="form-help">Возможный Grilling · {{ number(task.metrics.questions) }} уточнений Root. Проверьте ход диалога и при необходимости присвойте этап вручную.</p>
    <div v-if="Object.keys(task.stages).length" class="filters stages"><span v-for="(stage, key) in task.stages" :key="key" class="pill" :title="key">{{ stage }} · {{ task.turn_titles[key] }}</span></div>
  </section>
  <section ref="timeline" class="card panel" tabindex="-1">
    <div class="panel-top">
      <div><h2>Временная шкала</h2><p>{{ number(events.length) }} событий</p></div>
      <div class="filters">
        <label><span class="sr-only">Агент</span><select v-model="thread" @change="turn = ''"><option value="">Все агенты</option><option v-for="[value, label] in threads" :key="value" :value="value">{{ label }}</option></select></label>
        <label><span class="sr-only">Тип события</span><select v-model="kind"><option value="">Все события</option><option v-for="type in types" :key="type" :value="type">{{ kinds[type] || type }}</option></select></label>
      </div>
    </div>
    <div v-if="agents.length" class="timeline-lanes" aria-label="Жизненные циклы агентов">
      <div class="timeline-axis mono"><span>{{ time(task.start) }}</span><span>{{ time(scaleEnd) }}</span></div>
      <button v-for="agent in agents" :key="agent.thread + agent.turn" class="timeline-lane" type="button" :aria-pressed="thread === agent.thread && turn === agent.turn" :title="role(agent.role) + ' · ' + time(agent.start) + ' → ' + (agent.end != null ? time(agent.end) : 'без завершения')" @click="selectAgent(agent)">
        <span>{{ role(agent.role) }} <small>{{ id(agent.thread) }}</small></span><i class="lane-track"><i class="lane-fill" :class="{ 'lane-root': agent.role === 'root', 'lane-open': agent.end == null }" :style="lane(agent)"></i></i>
      </button>
    </div>
    <button v-if="turn" class="button" type="button" @click="turn = ''"><X :size="14" /> {{ task.turn_titles[turn] || 'Ход ' + id(turn) }}</button>
    <button v-if="evidence" class="button" type="button" @click="evidence = ''"><X :size="14" /> Событие {{ id(evidence) }}</button>
    <EventTable :events="events.slice((page - 1) * pageSize, page * pageSize)" />
    <div v-if="pages > 1" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ pages }}</span><button class="button" :disabled="page === pages" @click="page++">Далее</button></div>
  </section>
  <TaskActivity :calls="task.calls" />
</template>
