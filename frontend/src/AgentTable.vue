<script setup lang="ts">
import { computed } from 'vue'
import type { Agent } from './api'
import { confidences, date, duration, id, number, role, statuses } from './format'

const props = defineProps<{ agents: Agent[]; hierarchy?: Agent[] }>()
defineSlots<{ action?(props: { agent: Agent }): unknown }>()
const parents = computed(() => new Map((props.hierarchy ?? props.agents).map(agent => [agent.thread, agent.parent])))
function depth(agent: Agent) {
  const visited = new Set([agent.thread])
  let parent = agent.parent
  while (parent && !visited.has(parent) && visited.size <= 3) {
    visited.add(parent)
    parent = parents.value.get(parent) ?? null
  }
  return (visited.size - 1) * 12 + 'px'
}
</script>

<template>
  <div v-if="agents.length" class="table-wrap">
    <table>
      <thead><tr><th>Роль и поток</th><th>Родитель</th><th>Фактические модели</th><th>Effort и tier</th><th>Статус</th><th>Время</th><th class="num">Токены</th><th v-if="$slots.action">Действия</th></tr></thead>
      <tbody>
        <tr v-for="agent in agents" :key="agent.thread + agent.turn">
          <td><div :style="{ marginInlineStart: depth(agent) }"><strong>{{ role(agent.role) }}</strong><small class="mono" :title="agent.thread">{{ id(agent.thread) }} / {{ id(agent.turn) }}</small></div></td>
          <td class="mono muted" :title="agent.parent || ''">{{ id(agent.parent) }}</td>
          <td>{{ agent.models.map(value => value.name).filter(Boolean).join(', ') || '—' }}<small v-if="agent.context_model">Контекст: {{ agent.context_model }}</small></td>
          <td>{{ agent.effort || '—' }}<small>{{ agent.tier || '—' }}</small></td>
          <td><span class="pill" :class="'state-' + agent.status">{{ statuses[agent.status] || agent.status }}</span><small>{{ confidences[agent.confidence] || agent.confidence }}</small></td>
          <td class="nowrap" :title="date(agent.start) + ' – ' + date(agent.end)">{{ duration(agent.end == null ? null : Math.max(0, agent.end - agent.start)) }}</td>
          <td class="num">{{ number(agent.total) }}</td>
          <td v-if="$slots.action"><slot name="action" :agent="agent" /></td>
        </tr>
      </tbody>
    </table>
  </div>
  <p v-else class="empty">Атрибуция агентов недоступна</p>
</template>
