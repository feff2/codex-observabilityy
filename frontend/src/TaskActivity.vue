<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Call } from './api'
import { categories, confidences, date, duration, number, role, statuses, time } from './format'

const props = defineProps<{ calls: Call[] }>()
const filter = ref('')
const roles = computed(() => [...new Set(props.calls.map(call => call.role))].sort())
const categoriesSeen = computed(() => [...new Set(props.calls.map(call => call.category))].sort())
const counts = computed(() => {
  const values = new Map<string, number>()
  for (const call of props.calls) {
    const key = call.category + '/' + call.role
    values.set(key, (values.get(key) ?? 0) + 1)
  }
  return values
})
const page = ref(1)
const pageSize = 25
const mode = ref<'calls' | 'files'>('calls')
const filtered = computed(() => props.calls.filter(call => !filter.value || call.category === filter.value))
const files = computed(() => {
  const values = new Map<string, { key: string; reads: number; edits: number; other: number; roles: Set<string> }>()
  for (const call of filtered.value) for (const key of call.files) {
    const record = values.get(key) ?? { key, reads: 0, edits: 0, other: 0, roles: new Set<string>() }
    if (call.category === 'edit' && call.confidence === 'confirmed') record.edits++
    else if (call.category === 'read') record.reads++
    else record.other++
    record.roles.add(call.role)
    values.set(key, record)
  }
  return [...values.values()].sort((a, b) => b.edits - a.edits || b.reads - a.reads || a.key.localeCompare(b.key))
})
const pages = computed(() => Math.max(1, Math.ceil((mode.value === 'calls' ? filtered.value.length : files.value.length) / pageSize)))
watch([filter, mode], () => { page.value = 1 })
watch(pages, n => { page.value = Math.min(n, page.value) })
</script>

<template>
  <section class="card panel">
    <div class="panel-top"><div><h2>Инструменты по ролям</h2><p>{{ number(calls.length) }} вызовов</p></div></div>
    <div v-if="calls.length" class="table-wrap">
      <table>
        <thead><tr><th>Категория</th><th v-for="name in roles" :key="name" class="num">{{ role(name) }}</th></tr></thead>
        <tbody>
          <tr v-for="category in categoriesSeen" :key="category">
            <td><button type="button" class="task-link" @click="filter = category; mode = 'calls'">{{ categories[category] || category }}</button></td>
            <td v-for="name in roles" :key="name" class="num">{{ number(counts.get(category + '/' + name) ?? 0) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty">Вызовы инструментов не зафиксированы</p>
  </section>
  <section class="card panel">
    <div class="panel-top">
      <div><h2>Действия и файлы</h2><p>Пути представлены хешами</p></div>
      <div class="filters">
        <div class="segmented" aria-label="Представление"><button :aria-pressed="mode === 'calls'" @click="mode = 'calls'">Вызовы</button><button :aria-pressed="mode === 'files'" @click="mode = 'files'">Файлы</button></div>
        <label><span class="sr-only">Категория</span><select v-model="filter"><option value="">Все категории</option><option v-for="category in categoriesSeen" :key="category" :value="category">{{ categories[category] || category }}</option></select></label>
      </div>
    </div>
    <div v-if="mode === 'calls' && filtered.length" class="table-wrap">
      <table>
        <thead><tr><th>Время</th><th>Роль</th><th>Категория</th><th>Операция</th><th>Пути</th><th>Результат</th><th>Длительность</th></tr></thead>
        <tbody>
          <tr v-for="(call, index) in filtered.slice((page - 1) * pageSize, page * pageSize)" :key="index">
            <td class="mono" :title="date(call.ts)">{{ time(call.ts) }}</td><td>{{ role(call.role) }}</td><td>{{ categories[call.category] || call.category }}</td>
            <td>{{ call.name }}<small v-if="call.confidence">{{ confidences[call.confidence] || call.confidence }}</small></td>
            <td><span v-for="file in call.files" :key="file" class="file-id mono">{{ file }}</span><span v-if="!call.files.length" class="muted">—</span></td>
            <td><span class="pill" :class="'state-' + call.status">{{ call.status ? statuses[call.status] || call.status : 'Неизвестно' }}</span></td>
            <td class="nowrap">{{ duration(call.finished == null ? null : Math.max(0, call.finished - call.ts)) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else-if="mode === 'files' && files.length" class="table-wrap">
      <table>
        <thead><tr><th>Хеш файла</th><th class="num">Чтения</th><th class="num">Подтверждённые правки</th><th class="num">Другие обращения</th><th>Роли</th></tr></thead>
        <tbody>
          <tr v-for="file in files.slice((page - 1) * pageSize, page * pageSize)" :key="file.key">
            <td class="mono">{{ file.key }}</td><td class="num">{{ number(file.reads) }}</td><td class="num">{{ number(file.edits) }}</td>
            <td class="num">{{ number(file.other) }}</td><td>{{ [...file.roles].map(role).join(', ') }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty">Записи не найдены</p>
    <div v-if="pages > 1" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ pages }}</span><button class="button" :disabled="page === pages" @click="page++">Далее</button></div>
  </section>
</template>
