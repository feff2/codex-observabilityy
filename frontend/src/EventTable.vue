<script setup lang="ts">
import type { Event } from './api'
import { actions, categories, date, id, kinds, number, role, statuses, time } from './format'

defineProps<{ events: Event[] }>()
</script>

<template>
  <div v-if="events.length" class="table-wrap">
    <table>
      <thead><tr><th>Время</th><th>Агент</th><th>Событие</th><th>Детали</th><th>Идентификатор</th></tr></thead>
      <tbody>
        <tr v-for="(event, index) in events" :key="index">
          <td class="mono nowrap" :title="date(event.ts)">{{ time(event.ts) }}</td>
          <td>{{ role(event.role) }}</td><td>{{ kinds[event.kind] || event.kind }}</td>
          <td v-if="event.kind === 'usage'">{{ event.model || '—' }} · {{ number(event.usage?.total_tokens) }} токенов<span v-if="event.approx" class="attention"> ≈</span><small v-if="event.effort || event.tier">{{ [event.effort, event.tier].filter(Boolean).join(' · ') }}</small></td>
          <td v-else-if="event.kind === 'link'">{{ actions[event.action || ''] || event.action || '—' }} · {{ id(event.child || null) }}</td>
          <td v-else>{{ event.category ? categories[event.category] || event.category : event.name || (event.status && (statuses[event.status] || event.status)) || '—' }}</td>
          <td class="mono muted" :title="event.id || ''">{{ id(event.id) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
  <p v-else class="empty">События не найдены</p>
</template>
