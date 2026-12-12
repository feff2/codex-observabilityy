<script setup lang="ts">
import { computed } from 'vue'
import type { Breakdown } from './api'
import { number, role } from './format'

const props = defineProps<{ items: Breakdown[]; isRoles?: boolean }>()
const items = computed(() => [...props.items].sort((a, b) => (b.total ?? -1) - (a.total ?? -1)))
const max = computed(() => Math.max(1, ...items.value.map(item => item.total ?? 0)))
</script>

<template>
  <ul v-if="items.length" class="breakdown">
    <li v-for="item in items" :key="item.name">
      <div><span>{{ isRoles ? role(item.name) : item.name || 'Неизвестная модель' }}</span><strong>{{ number(item.total) }}</strong></div>
      <progress v-if="item.total != null" :value="item.total" :max="max" :aria-label="item.name"></progress>
    </li>
  </ul>
  <p v-else class="empty">Данные пока недоступны</p>
</template>
