<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { CircleGauge } from 'lucide-vue-next'
import type { Limit } from './api'
import { request } from './api'
import { date, number, percent } from './format'
import SeriesChart from './SeriesChart.vue'

const props = defineProps<{ limits: Limit[]; now: number }>()
const history = shallowRef<Limit[]>()
const selected = ref('')
const expanded = ref(false)
const busy = ref(false)
const error = ref('')
const page = ref(1)
const pageSize = 12
const key = (item: Limit) => item.bucket + '/' + item.window
const latest = computed(() => {
  const entries = new Map<string, Limit>()
  for (const limit of props.limits) {
    const current = entries.get(key(limit))
    if (!current || current.ts <= limit.ts) entries.set(key(limit), limit)
  }
  return [...entries.values()].sort((a, b) => (a.bucket !== 'codex' ? 1 : 0) - (b.bucket !== 'codex' ? 1 : 0) || a.bucket.localeCompare(b.bucket) || a.window.localeCompare(b.window))
})
const displayed = computed(() => {
  if (!expanded.value) return []
  const current = selected.value || (latest.value[0] && key(latest.value[0]))
  const observed = (history.value ?? props.limits).filter(limit => key(limit) === current)
  const newest = latest.value.find(limit => key(limit) === current)
  return newest && (observed[observed.length - 1]?.ts ?? -Infinity) < newest.ts ? [...observed, newest] : observed
})
const series = computed(() => {
  if (!displayed.value.length) return []
  const step = Math.max(1, Math.ceil(displayed.value.length / 900))
  const points = new Map<number, number>()
  displayed.value.forEach((value, index, list) => {
    if (index % step === 0 || index === list.length - 1) points.set(value.ts, value.used)
  })
  return [...points].sort((a, b) => a[0] - b[0]).map(([x, y]) => ({ x, y }))
})
const rows = computed(() => {
  const end = displayed.value.length - (page.value - 1) * pageSize
  return displayed.value.slice(Math.max(0, end - pageSize), end).reverse()
})
const pages = computed(() => Math.max(1, Math.ceil(displayed.value.length / pageSize)))
watch(selected, () => { page.value = 1 })
watch(pages, value => { page.value = Math.min(page.value, value) })

async function toggle() {
  expanded.value = !expanded.value
  if (expanded.value) {
    if (!selected.value && latest.value[0]) selected.value = key(latest.value[0])
    await load()
  }
}
async function load() {
  busy.value = true
  error.value = ''
  try { history.value = await request<Limit[]>('/limits') }
  catch (problem) { error.value = (problem as Error).message }
  finally { busy.value = false }
}
function slotLabel(item: Limit) {
  return item.window === 'primary' ? 'Основное' : item.window === 'secondary' ? 'Дополнительное' : item.window
}
function stale(item: Limit) { return item.reset != null && item.reset <= props.now }
function windowLabel(item: Limit) {
  if (item.minutes == null) return 'период неизвестен'
  if (item.minutes >= 1440 && item.minutes % 1440 === 0) return item.minutes / 1440 + ' дн.'
  if (item.minutes >= 60 && item.minutes % 60 === 0) return item.minutes / 60 + ' ч'
  return item.minutes + ' мин'
}
</script>

<template>
  <section class="card panel">
    <div class="panel-top"><div><h2>Лимиты подписки</h2><p>Последние снимки из журналов</p></div><CircleGauge :size="18" class="accent" /></div>
    <ul v-if="latest.length" class="quota-list">
      <li v-for="limit in latest" :key="key(limit)" :class="{ 'quota-stale': stale(limit) }">
        <div class="quota-top"><span>{{ limit.bucket }} · {{ slotLabel(limit) }} · {{ windowLabel(limit) }}</span><strong v-if="!stale(limit)">{{ percent(Math.max(0, 100 - limit.used) / 100) }}</strong></div>
        <progress v-if="!stale(limit)" :value="Math.max(0, 100 - limit.used)" max="100" :aria-label="'Остаток квоты ' + limit.bucket + ' ' + slotLabel(limit)"></progress>
        <template v-if="stale(limit)">
          <small class="attention">Снимок устарел после сброса {{ date(limit.reset) }}.</small>
          <small>Последний остаток {{ percent(Math.max(0, 100 - limit.used) / 100) }} · {{ date(limit.ts) }}</small>
        </template>
        <template v-else>
          <small>Занято {{ percent(limit.used / 100) }} · сброс {{ date(limit.reset) }}</small>
          <small>Снимок от {{ date(limit.ts) }}</small>
        </template>
      </li>
    </ul>
    <p v-else class="empty">Снимки квоты отсутствуют</p>
    <button v-if="latest.length" class="button load-more" type="button" :aria-expanded="expanded" @click="toggle">{{ expanded ? 'Скрыть историю' : 'История квоты' }}</button>
  </section>
  <section v-if="expanded && latest.length" class="card panel quota-history">
    <div class="panel-top">
      <div><h2>История квоты</h2><p>{{ number(displayed.length) }} снимков · аккаунт целиком</p></div>
      <div class="filters">
        <label><span class="sr-only">Окно квоты</span><select v-model="selected"><option value="" disabled>Окно квоты</option><option v-for="limit in latest" :key="key(limit)" :value="key(limit)">{{ limit.bucket }} · {{ slotLabel(limit) }} · {{ windowLabel(limit) }}</option></select></label>
        <button class="button" type="button" :disabled="busy" @click="load">{{ busy ? 'Загрузка…' : 'Обновить историю' }}</button>
      </div>
    </div>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <SeriesChart :points="series" label="Использовано, %" color="#a7b8ff" percent />
    <div v-if="rows.length" class="table-wrap">
      <table>
        <thead><tr><th>Снимок</th><th class="num">Использовано</th><th class="num">Остаток</th><th class="num">Изменение</th><th>Сброс</th></tr></thead>
        <tbody>
          <tr v-for="(row, index) in rows" :key="index">
            <td class="nowrap">{{ date(row.ts) }}</td><td class="num">{{ percent(row.used / 100) }}</td>
            <td class="num">{{ percent((Math.max(0, 100 - row.used)) / 100) }}</td>
            <td class="num">{{ row.delta == null ? '—' : (row.delta > 0 ? '+' : '') + number(row.delta) + ' п.п.' }}</td><td>{{ date(row.reset) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="pages > 1" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Новее</button><span>{{ page }} / {{ pages }}</span><button class="button" :disabled="page === pages" @click="page++">Старее</button></div>
    <p class="form-help">Изменение вычисляется внутри одного окна. Расход квоты по задачам недоступен.</p>
  </section>
</template>
