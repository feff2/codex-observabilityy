<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { FlaskConical } from 'lucide-vue-next'
import type { Task } from './api'
import { duration, number, percent } from './format'
import TaskTable from './TaskTable.vue'

const props = defineProps<{ tasks: Task[] }>()
const emit = defineEmits<{ open: [id: string] }>()
const selected = ref('')
const page = ref(1)
const pageSize = 20
const cohorts = computed(() => {
  const values = new Map<string, { category: string; cohort: string; tasks: Task[] }>()
  for (const task of props.tasks) {
    if (!task.category || !task.cohort || !task.config) continue
    const key = JSON.stringify([task.category, task.cohort])
    const value = values.get(key) ?? { category: task.category, cohort: task.cohort, tasks: [] }
    value.tasks.push(task)
    values.set(key, value)
  }
  return values
})
const available = computed(() => [...cohorts.value].sort((a, b) => b[1].tasks.length - a[1].tasks.length))
const cohort = computed(() => cohorts.value.get(selected.value) ?? available.value[0]?.[1])
const incomplete = computed(() => props.tasks.filter(task => task.config && (!task.cohort || !task.category)).length)

function median(items: Task[], value: (task: Task) => number | null | undefined) {
  const values = items.flatMap(task => { const result = value(task); return result == null ? [] : [result] }).sort((a, b) => a - b)
  const middle = Math.floor(values.length / 2)
  return values.length === 0 ? null : values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2
}

const comparison = computed(() => {
  const groups = new Map<string, Task[]>()
  for (const task of cohort.value?.tasks ?? []) {
    const group = groups.get(task.config) ?? []
    group.push(task)
    groups.set(task.config, group)
  }
  return [...groups].map(([label, tasks]) => ({
    label, n: tasks.length, exact: tasks.filter(task => !task.estimates && task.total != null).length,
    total: median(tasks.filter(task => !task.estimates), task => task.total),
    duration: median(tasks, task => task.duration), root: median(tasks, task => task.metrics.root_total),
    implementation: median(tasks, task => task.metrics.delegated_impl), cache: median(tasks, task => task.metrics.cache_hit),
  }))
})
watch(selected, () => { page.value = 1 })
watch(() => cohort.value?.tasks.length, count => { page.value = Math.min(page.value, Math.max(1, Math.ceil((count ?? 0) / pageSize))) })
</script>

<template>
  <section class="card panel">
    <div class="panel-top"><div><h2>Сравнение конфигураций</h2><p>Медианы по задачам одной категории и группы сопоставимости</p></div><FlaskConical :size="19" class="accent" /></div>
    <template v-if="cohort">
      <label class="field cohort-select">Группа сопоставимых задач
        <select :value="selected || available[0]?.[0]" @change="selected = ($event.target as HTMLSelectElement).value">
          <option v-for="[key, value] in available" :key="key" :value="key">{{ value.category }} · {{ value.cohort }} ({{ value.tasks.length }})</option>
        </select>
      </label>
      <p v-if="comparison.length < 2" class="form-help">Для сравнения нужна ещё одна конфигурация в этой группе.</p>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Конфигурация</th><th class="num">Задачи</th><th class="num">Токены</th><th class="num">Время</th><th class="num">Токены Root</th><th class="num" title="Доля токенов субагентов в ходах с подтверждёнными правками, включая кешированный вход">Делегировано</th><th class="num">Кеш</th></tr></thead>
          <tbody>
            <tr v-for="group in comparison" :key="group.label">
              <td>{{ group.label }}</td><td class="num">{{ number(group.n) }}</td><td class="num">{{ number(group.total) }}<small>{{ number(group.exact) }} задач</small></td>
              <td class="num nowrap">{{ duration(group.duration) }}</td><td class="num">{{ percent(group.root) }}</td><td class="num">{{ percent(group.implementation) }}</td><td class="num">{{ percent(group.cache) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="form-help">Медианы используют доступные значения. Столбец токенов учитывает задачи без приблизительных записей.</p>
    </template>
    <p v-else class="empty">Укажите конфигурацию, категорию и группу сопоставимости в разметке задач.</p>
    <p v-if="incomplete" class="form-help">{{ number(incomplete) }} задач с конфигурацией ещё не имеют категории или группы сопоставимости.</p>
  </section>
  <section v-if="cohort" class="card panel">
    <div class="panel-top"><div><h2>Задачи эксперимента</h2><p>{{ cohort.category }} · {{ cohort.cohort }}</p></div></div>
    <TaskTable :tasks="cohort.tasks.slice((page - 1)*pageSize, page*pageSize)" @open="emit('open', $event)" />
    <div v-if="cohort.tasks.length > pageSize" class="pagination"><button class="button" :disabled="page === 1" @click="page--">Назад</button><span>{{ page }} / {{ Math.ceil(cohort.tasks.length / pageSize) }}</span><button class="button" :disabled="page * pageSize >= cohort.tasks.length" @click="page++">Далее</button></div>
  </section>
</template>
