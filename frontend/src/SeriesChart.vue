<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import uPlot from 'uplot'
import { number, short } from './format'

const props = withDefaults(defineProps<{
  points: { x: number; y: number | null }[]
  label: string
  color?: string
  percent?: boolean
  calendar?: boolean
}>(), { color: '#46dac5', percent: false, calendar: false })
const container = ref<HTMLDivElement>()
let chart: uPlot | undefined
let observer: ResizeObserver | undefined
const dateLabel = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' })
const tickLabel = (x: number) => dateLabel.format(x * 1000)
let last: [number, number | null][] = []

function refresh() {
  const values: typeof last = props.points.map(({ x, y }) => [x, y])
  if (last.length === values.length && last.every(([x, y], i) => values[i][0] === x && values[i][1] === y)) return
  last = values
  render()
}

function render() {
  chart?.destroy()
  chart = undefined
  if (!container.value || !props.points.some(point => point.y != null)) return
  const font = '11px ui-monospace, SFMono-Regular, Menlo, monospace'
  chart = new uPlot({
    width: Math.max(100, container.value.clientWidth),
    height: 224,
    scales: {
      x: {
        time: true,
        range: props.points.length === 1
          ? [props.points[0].x - 3600, props.points[0].x + 3600]
          : undefined,
      },
      ...(props.percent ? { y: { range: [0, Math.max(100, ...props.points.map(point => point.y ?? 0))] as uPlot.Range.MinMax } } : {}),
    },
    axes: [{
      font, stroke: '#92a0b7', grid: { show: false }, ticks: { show: false },
      splits: props.calendar ? () => props.points.filter((_, i) => props.points.length < 5 || i % 2 === 0).map(p => p.x) : undefined,
      values: (_, xs) => xs.map(tickLabel),
    }, {
      font, size: 76, stroke: '#92a0b7',
      values: (_, ys) => ys.map(y => props.percent ? y + '%' : short(y)),
      grid: { show: true, stroke: '#263147', width: 1 }, ticks: { show: false },
    }],
    series: [
      { label: 'Дата', value: (_, x) => x == null ? '—' : tickLabel(x) },
      {
        label: props.label, stroke: props.color, width: 2, fill: props.color + '19',
        points: { show: props.points.length < 45, size: 5 },
        value: (_, y) => y == null ? '—' : number(y) + (props.percent ? '%' : ''),
      },
    ],
    legend: { show: true },
    cursor: { drag: { x: false, y: false }, points: { size: 7 } },
  }, [props.points.map(point => point.x), props.points.map(point => point.y)], container.value)
}

onMounted(() => {
  refresh()
  if (container.value) {
    observer = new ResizeObserver(() => {
      if (chart && container.value && chart.width !== container.value.clientWidth) {
        chart.setSize({ width: Math.max(100, container.value.clientWidth), height: 224 })
      }
    })
    observer.observe(container.value)
  }
})
watch(() => props.points, refresh)
watch(() => [props.label, props.percent, props.color, props.calendar], render)
onUnmounted(() => { observer?.disconnect(); chart?.destroy() })
</script>

<template>
  <div ref="container" class="chart" role="group" :aria-label="label">
    <p v-if="!points.some(point => point.y != null)" class="empty">Данные пока недоступны</p>
  </div>
</template>
