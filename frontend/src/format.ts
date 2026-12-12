const numbers = new Intl.NumberFormat('ru-RU')
const compact = new Intl.NumberFormat('ru-RU', { notation: 'compact', maximumFractionDigits: 1 })
const dates = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const times = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
const percents = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1, style: 'percent' })

export const number = (x?: number | null) => x == null ? '—' : numbers.format(x)
export const short = (x?: number | null) => x == null ? '—' : compact.format(x)
export const date = (x?: number | null) => x == null ? '—' : dates.format(x * 1000)
export const time = (x?: number | null) => x == null ? '—' : times.format(x * 1000)
export const percent = (x?: number | null) => x == null ? '—' : percents.format(x)
export const outputNumber = (x: unknown) => typeof x === 'number' ? number(x) : '—'
export const id = (value: string | null) => value ? value.slice(-8) : '—'

export function duration(sec: number | null) {
  if (sec == null) return '—'
  if (sec < 1) return 'менее 1 с'
  const s = Math.floor(sec)
  const h = Math.floor(s / 3600)
  const m = Math.floor(s % 3600 / 60)
  return [h && h + ' ч', m && m + ' мин', !h && (s % 60) + ' с'].filter(Boolean).join(' ')
}

export const statuses: Record<string, string> = {
  running: 'Активна', completed: 'Завершена', aborted: 'Прервана', open: 'Без завершения', unknown: 'Неизвестно',
  ok: 'Успешно', failed: 'Ошибка', interrupted: 'Прервано', canceled: 'Отменено',
}
export const confidences: Record<string, string> = {
  direct: 'Прямая', linked: 'По связи', partial: 'Частичная', approx: 'Приблизительная',
  inferred: 'По эвристике', confirmed: 'Подтверждена', attempt: 'Попытка', unknown: 'Неизвестно',
  high: 'Высокая', medium: 'Средняя', low: 'Низкая', высокая: 'Высокая', средняя: 'Средняя', низкая: 'Низкая',
}
export const roles: Record<string, string> = { root: 'Root', worker: 'Worker', explorer: 'Explorer', reviewer: 'Reviewer', visual: 'Visual', expert: 'Expert', guardian: 'Guardian', unknown: 'Неизвестная роль' }
export const role = (value: string) => roles[value] || value
export const categories: Record<string, string> = {
  research: 'Исследование', semantic: 'Семантический поиск', read: 'Чтение', edit: 'Редактирование',
  test: 'Тесты', lint: 'Линтинг и типы', build: 'Сборка', spawn: 'Запуск агента',
  communication: 'Коммуникация', wait: 'Ожидание', other: 'Прочее', wrapper: 'Обёртка',
}
export const kinds: Record<string, string> = {
  start: 'Начало хода', end: 'Завершение хода', context: 'Контекст', usage: 'Ответ модели',
  limit: 'Снимок квоты', call: 'Инструмент', result: 'Результат', link: 'Делегирование',
  question: 'Уточнение', user: 'Запрос пользователя', activity: 'Действие агента',
}
export const actions: Record<string, string> = {
  started: 'Запуск', interacted: 'Коммуникация', completed: 'Завершение', interrupted: 'Прерывание',
}
