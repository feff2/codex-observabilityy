<script setup lang="ts">
import { ArrowDown, ArrowUpRight } from 'lucide-vue-next'
import type { Task } from './api'
import { confidences, date, duration, number, statuses } from './format'

defineProps<{ tasks: Task[]; selectable?: boolean; selected?: string[] }>()
defineEmits<{ open: [id: string]; toggle: [id: string] }>()
</script>

<template>
  <div v-if="tasks.length" class="table-wrap">
    <table>
      <thead><tr>
        <th v-if="selectable" scope="col" class="checkbox-col"><span class="sr-only">Выбрать</span></th>
        <th scope="col">Задача</th><th scope="col">Статус</th><th scope="col">Начало <ArrowDown :size="12" /></th>
        <th scope="col" class="num">Токены</th><th scope="col" class="num">Время</th><th scope="col">Атрибуция</th>
      </tr></thead>
      <tbody>
        <tr v-for="task in tasks" :key="task.id">
          <td v-if="selectable"><input type="checkbox" :checked="selected?.includes(task.id)" :aria-label="'Выбрать задачу ' + task.title" @change="$emit('toggle', task.id)"></td>
          <td><button class="task-link" type="button" :title="task.turns.join(' · ')" @click="$emit('open', task.id)">{{ task.title }} <ArrowUpRight :size="14" /></button><small>{{ task.project_name }}<span v-if="task.config"> · {{ task.config }}</span></small></td>
          <td><span class="pill" :class="'state-' + task.status">{{ statuses[task.status] || task.status }}</span></td>
          <td class="muted nowrap">{{ date(task.start) }}</td>
          <td class="num">{{ number(task.total) }}<small v-if="task.estimates" class="attention" title="Включает приблизительный подсчёт">с оценками</small></td>
          <td class="num nowrap">{{ duration(task.duration) }}</td>
          <td><span class="muted">{{ confidences[task.confidence] || task.confidence }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>
  <p v-else class="empty">Задачи не найдены</p>
</template>
