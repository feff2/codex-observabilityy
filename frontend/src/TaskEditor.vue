<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { PencilLine, Save, X } from 'lucide-vue-next'
import type { Task } from './api'
import { request } from './api'
import { number } from './format'

const props = defineProps<{ tasks: Task[] }>()
const emit = defineEmits<{ saved: [id: string]; cancel: [] }>()
const first = props.tasks[0]
const merge = props.tasks.length > 1
const stages = Object.assign({}, ...props.tasks.map(task => task.stages)) as Record<string, string>
const turnLabels = Object.assign({}, ...props.tasks.map(task => task.turn_titles)) as Record<string, string>
const form = reactive({
  title: merge ? '' : first.custom_title,
  config: merge ? '' : first.config,
  category: merge ? '' : first.category,
  cohort: merge ? '' : first.cohort,
  turns: [...new Set(props.tasks.flatMap(task => task.turns))],
  stages,
})
const stageList = ['Grilling', 'Планирование', 'Реализация', 'Верификация', 'Финальная приёмка']
const configList = ['Baseline Astra High', 'Astra High Orchestrator', 'Astra Medium Orchestrator', 'Ultra', 'Persistent']
const categoryList = ['Разработка с нуля', 'Изменение существующей кодовой базы', 'Исправление ошибок', 'Архитектурный анализ', 'Рефакторинг', 'Тестирование']
const changed = computed(() => merge || JSON.stringify([form.title, form.config, form.category, form.cohort, form.stages]) !== JSON.stringify([first.custom_title, first.config, first.category, first.cohort, first.stages]))
const busy = ref(false)
const error = ref('')
const confirmRemove = ref(false)
const annotated = computed(() => first.id.length === 32 || first.turns.length > 1 || !!(first.config || first.category || first.cohort || Object.keys(first.stages).length))

async function save() {
  busy.value = true
  error.value = ''
  try {
    const { id } = await request<{ id: string }>('/tasks', 'PUT', {
      ...form, stages: Object.fromEntries(Object.entries(form.stages).filter(([, stage]) => stage)),
    })
    emit('saved', id)
  } catch (problem) {
    error.value = (problem as Error).message
  } finally { busy.value = false }
}

async function clear() {
  busy.value = true
  error.value = ''
  try {
    await request('/tasks/' + encodeURIComponent(first.id), 'DELETE')
    emit('saved', '')
  } catch (problem) {
    error.value = (problem as Error).message
  } finally { busy.value = false }
}
</script>

<template>
  <section class="card panel" aria-labelledby="editor-heading">
    <div class="panel-top">
      <div><h2 id="editor-heading">{{ merge ? 'Объединить задачи' : 'Разметка задачи' }}</h2><p>{{ number(form.turns.length) }} запросов · {{ first.project_name }}</p></div>
      <button type="button" class="icon-button" aria-label="Закрыть форму" @click="emit('cancel')"><X :size="16" /></button>
    </div>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <form class="editor-form" @submit.prevent="save">
      <label>Название<input v-model.trim="form.title" maxlength="160" :placeholder="merge || first.custom_title ? 'Автоматическое название' : first.title"></label>
      <label>Конфигурация эксперимента<input v-model.trim="form.config" maxlength="100" list="configs" placeholder="Выберите или введите метку"><datalist id="configs"><option v-for="config in configList" :key="config" :value="config" /></datalist></label>
      <label>Категория<input v-model.trim="form.category" maxlength="100" list="categories" placeholder="Категория работы"><datalist id="categories"><option v-for="category in categoryList" :key="category" :value="category" /></datalist></label>
      <label>Группа сопоставимых задач<input v-model.trim="form.cohort" maxlength="100" placeholder="Масштаб и сложность, например S · простые ошибки"></label>
      <p class="form-help wide">Проверяйте сопоставимость задач перед сравнением. Введите одинаковую группу для работ близкого масштаба и сложности.</p>
      <details class="wide stage-list">
        <summary><PencilLine :size="15" /> Этапы запросов ({{ Object.values(form.stages).filter(Boolean).length }})</summary>
        <div class="stage-grid">
          <label v-for="turn in form.turns" :key="turn"><span :title="turn">{{ turnLabels[turn] }}</span>
            <select v-model="form.stages[turn]">
              <option :value="undefined">Без этапа</option>
              <option v-if="form.stages[turn] && !stageList.includes(form.stages[turn])" :value="form.stages[turn]">{{ form.stages[turn] }}</option>
              <option v-for="stage in stageList" :key="stage" :value="stage">{{ stage }}</option>
            </select>
          </label>
        </div>
      </details>
      <div class="form-actions wide">
        <button type="submit" class="button primary" :disabled="busy || !changed || form.turns.length > 1000"><Save :size="15" /> {{ merge ? 'Сохранить группу' : 'Сохранить метки' }}</button>
        <button v-if="!merge && annotated && !confirmRemove" type="button" class="button" :disabled="busy" @click="confirmRemove = true">Сбросить разметку</button>
        <button v-if="confirmRemove" type="button" class="button danger" :disabled="busy" @click="clear">Удалить метки и группировку</button>
        <button v-if="confirmRemove" type="button" class="button" @click="confirmRemove = false">Отмена</button>
      </div>
      <p v-if="merge" class="form-help wide">Объединение сохранит этапы запросов. Название, категория и метки будут общими для группы.</p>
      <p v-if="form.turns.length > 1000" class="alert wide">Группа может содержать до 1000 запросов.</p>
    </form>
  </section>
</template>
