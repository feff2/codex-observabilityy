<script setup lang="ts">
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { Database, Radio, Save, ShieldCheck } from 'lucide-vue-next'
import type { Agent, Dashboard, Event, Settings } from './api'
import { request } from './api'
import { date, id, number, percent, role } from './format'
import AgentTable from './AgentTable.vue'
import EventTable from './EventTable.vue'

const props = defineProps<{ dashboard: Dashboard }>()
const emit = defineEmits<{ saved: [] }>()
const settings = reactive({ ...props.dashboard.settings })
const snapshot = shallowRef({ ...props.dashboard.settings })
const busy = ref(false)
const submitted = ref(false)
const error = ref('')
const unassigned = shallowRef<Agent[]>()
const unassignedError = ref('')
const unassignedBusy = ref(false)
const page = ref(1)
const pageSize = 25
const selectedAgent = shallowRef<Agent>()
const events = shallowRef<Event[]>()
const eventsError = ref('')
const eventsBusy = ref(false)
const eventsPage = ref(1)
const eventsPageSize = 40
const eventsPages = computed(() => Math.max(1, Math.ceil((events.value?.length ?? 0) / eventsPageSize)))
const changed = computed(() => Object.keys(settings).some(key => settings[key as keyof Settings] !== snapshot.value[key as keyof Settings]))
const diagnostics: Record<string, string> = {
  files: 'Файлы журналов', lines: 'Строки',
  added: 'Новые события', changed: 'Обновлённые файлы', updated: 'Обновлённые файлы', records: 'Обработанные записи',
  events: 'Сохранённые события', malformed: 'Повреждённые записи', corrupt: 'Повреждённые записи',
  unknown: 'Неизвестные форматы', unsupported: 'Неизвестные форматы', skipped: 'Пропущенные записи',
  duplicates: 'Дубликаты', partial: 'Незавершённые строки', errors: 'Ошибки чтения',
  threads: 'Потоки', sources: 'Источники', retained: 'Сохранённые записи', purged: 'Удалённые по сроку хранения',
  ignored: 'Ненужные для расчётов события', candidates: 'Записи для нормализации',
  inherited: 'Унаследованные записи', unowned: 'События с другим владельцем',
  conflicts: 'Несовпадения в копиях', resets: 'Новые позиции чтения',
}
watch(() => props.dashboard.settings, value => {
  if (!changed.value) Object.assign(settings, value)
  snapshot.value = { ...value }
})
watch(() => props.dashboard.updated, () => {
  if (unassigned.value) void loadUnassigned()
})

async function save() {
  error.value = ''
  busy.value = true
  submitted.value = false
  try {
    Object.assign(settings, await request<Settings>('/settings', 'PUT', settings))
    snapshot.value = { ...settings }
    submitted.value = true
    emit('saved')
  } catch (problem) {
    error.value = (problem as Error).message
  } finally { busy.value = false }
}

async function loadEvents(agent: Agent) {
  if (eventsBusy.value) return
  selectedAgent.value = agent
  events.value = undefined
  eventsError.value = ''
  eventsPage.value = 1
  eventsBusy.value = true
  const filter = new URLSearchParams({ thread: agent.thread, turn: agent.turn || '' })
  try { events.value = await request<Event[]>('/unassigned/events?' + filter) }
  catch (problem) { eventsError.value = (problem as Error).message }
  finally { eventsBusy.value = false }
}

async function loadUnassigned() {
  if (unassignedBusy.value) return
  unassignedError.value = ''
  unassignedBusy.value = true
  try {
    const rows = await request<Agent[]>('/unassigned')
    unassigned.value = rows
    page.value = Math.min(page.value, Math.max(1, Math.ceil(rows.length / pageSize)))
  } catch (problem) {
    unassignedError.value = (problem as Error).message
  } finally { unassignedBusy.value = false }
}
</script>

<template>
  <div class="two-col">
    <section class="card panel">
      <div class="panel-top"><h2>Сборщик</h2><Database :size="18" class="accent" /></div>
      <form class="editor-form" @submit.prevent="save">
        <label class="wide">Каталог данных Codex<input v-model.trim="settings.home" required placeholder="~/.codex" autocomplete="off" spellcheck="false"></label>
        <label>Интервал, секунд<input v-model.number="settings.interval" type="number" min="2" max="3600" required></label>
        <label>Хранение, дней<input v-model.number="settings.retain_days" type="number" min="0" max="36500" required></label>
        <p class="form-help wide">0 — бессрочно. По истечении срока удаляются данные мониторинга из локальной базы.</p>
        <label class="check-label wide"><input v-model="settings.mask_projects" type="checkbox"> Скрывать названия проектов</label>
        <div class="form-actions wide"><button class="button primary" :disabled="busy || !changed" type="submit"><Save :size="15" /> Сохранить</button><small v-if="submitted" role="status">Настройки сохранены</small></div>
        <p v-if="error" class="alert wide" role="alert">{{ error }}</p>
      </form>
    </section>
    <section class="card panel">
      <div class="panel-top"><h2>Конфиденциальность</h2><ShieldCheck :size="18" class="accent" /></div>
      <ul class="plain-list">
        <li>Codex Observability доступен через localhost.</li>
        <li>Журналы Codex открываются только на чтение. В базе хранятся метаданные и метрики, а пути к файлам представлены хешами.</li>
        <li>Снимки квоты поступают из журналов. Сборщик не расходует лимиты моделей.</li>
        <li>Время на дашборде отображается в часовом поясе устройства.</li>
      </ul>
    </section>
  </div>
  <div class="two-col">
    <section class="card panel">
      <div class="panel-top"><div><h2>Диагностика прохода сборщика</h2><p>{{ dashboard.scanning ? 'Идёт сканирование' : 'Обновление · ' + date(dashboard.updated) }}</p></div><Radio :size="18" class="accent" /></div>
      <p v-if="dashboard.error" class="alert" role="alert">{{ dashboard.error }}</p>
      <dl v-if="Object.keys(dashboard.stats).length" class="facts">
        <div v-for="(value, key) in dashboard.stats" :key="key"><dt>{{ diagnostics[key] || key }}</dt><dd>{{ typeof value === 'number' ? number(value) : typeof value === 'string' ? value : '—' }}</dd></div>
      </dl>
      <p v-else class="empty">Ожидается первый импорт</p>
    </section>
    <section class="card panel">
      <div class="panel-top"><div><h2>Модели в конфигурации</h2><p>Параметры из локальных файлов Codex</p></div></div>
      <div v-if="Object.keys(dashboard.configured).length" class="table-wrap">
        <table>
          <thead><tr><th>Роль</th><th>Настроенная модель</th><th>Effort</th><th>Tier</th></tr></thead>
          <tbody><tr v-for="(config, key) in dashboard.configured" :key="key"><td>{{ role(key) }}</td><td>{{ config.model || '—' }}</td><td>{{ config.effort || '—' }}</td><td>{{ config.tier || '—' }}</td></tr></tbody>
        </table>
      </div>
      <p v-else class="empty">Конфигурация недоступна</p>
    </section>
  </div>
  <section class="card panel">
    <div class="panel-top">
      <div><h2>Ходы вне атрибуции</h2><p>{{ number(dashboard.unassigned.turns) }} ходов · {{ number(dashboard.unassigned.total) }} токенов · {{ percent(dashboard.total && dashboard.unassigned.total != null ? dashboard.unassigned.total / dashboard.total : null) }} общего объёма</p></div>
      <button v-if="!unassigned" class="button" type="button" :disabled="unassignedBusy" @click="loadUnassigned">{{ unassignedBusy ? 'Загрузка…' : 'Показать ходы' }}</button>
    </div>
    <p v-if="unassignedError" class="alert" role="alert">{{ unassignedError }}</p>
    <AgentTable v-if="unassigned" :agents="unassigned.slice((page - 1) * pageSize, page * pageSize)">
      <template #action="{ agent }">
        <button type="button" class="task-link" :aria-label="'События хода ' + id(agent.turn)" :disabled="eventsBusy" @click="loadEvents(agent)">События</button>
      </template>
    </AgentTable>
    <div v-if="unassigned && unassigned.length > pageSize" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ Math.ceil(unassigned.length / pageSize) }}</span><button class="button" :disabled="page * pageSize >= unassigned.length" @click="page++">Далее</button></div>
  </section>
  <section v-if="selectedAgent" class="card panel">
    <div class="panel-top">
      <div>
        <h2>События без атрибуции</h2>
        <p>{{ role(selectedAgent.role) }} · {{ id(selectedAgent.thread) }} / {{ id(selectedAgent.turn) }}<span v-if="events"> · {{ number(events.length) }} событий</span></p>
      </div>
      <button class="button" type="button" @click="selectedAgent = undefined">Закрыть</button>
    </div>
    <p v-if="eventsError" class="alert" role="alert">{{ eventsError }}</p>
    <p v-if="eventsBusy" class="empty" role="status">Загрузка событий…</p>
    <EventTable v-if="events" :events="events.slice((eventsPage - 1) * eventsPageSize, eventsPage * eventsPageSize)" />
    <div v-if="eventsPages > 1" class="pagination"><button class="button" :disabled="eventsPage === 1" @click="eventsPage--">Назад</button><span>{{ eventsPage }} / {{ eventsPages }}</span><button class="button" :disabled="eventsPage === eventsPages" @click="eventsPage++">Далее</button></div>
  </section>
</template>
