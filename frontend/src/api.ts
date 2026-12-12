export interface Usage {
  total: number | null
  input: number | null
  cached: number | null
  uncached: number | null
  output: number | null
  reasoning: number | null
  budget: number | null
  responses: number
  estimates: number
  measured_total: number | null
}

export interface Breakdown extends Pick<Usage, 'total' | 'responses'> {
  name: string
}

export interface Flag {
  label: string
  confidence: string
  evidence: string[]
}

export interface Task extends Usage {
  id: string
  title: string
  custom_title: string
  turn_titles: Record<string, string>
  project: string
  project_name: string
  session: string
  sessions: string[]
  thread: string
  turns: string[]
  status: string
  start: number
  end: number | null
  duration: number | null
  models: Breakdown[]
  roles: Breakdown[]
  confidence: string
  flags: Flag[]
  config: string
  category: string
  cohort: string
  stages: Record<string, string>
  metrics: Record<string, number | null>
}

export interface Agent {
  thread: string
  parent: string | null
  role: string
  turn: string
  start: number
  end: number | null
  status: string
  total: number | null
  responses: number
  models: Breakdown[]
  effort: string | null
  tier: string | null
  context_model: string | null
  confidence: string
}

export interface Event {
  ts: number
  thread: string
  turn: string
  kind: string
  role: string
  id: string | null
  model?: string | null
  effort?: string | null
  tier?: string | null
  usage?: Record<string, number>
  name?: string
  category?: string
  child?: string
  action?: string
  status?: string | null
  approx?: boolean
}

export interface Call extends Event {
  category: string
  name: string
  files: string[]
  finished?: number | null
  confidence: string | null
  status: string | null
}

export interface Detail extends Task {
  agents: Agent[]
  events: Event[]
  calls: Call[]
}

export interface Limit {
  ts: number
  bucket: string
  window: string
  used: number
  minutes: number | null
  reset: number | null
  delta: number | null
}

export interface Settings {
  home: string
  interval: number
  retain_days: number
  mask_projects: boolean
}

export interface Dashboard extends Usage {
  updated: number | null
  scanning: boolean
  error: string | null
  stats: Record<string, number>
  settings: Settings
  configured: Record<string, { model: string | null; effort: string | null; tier?: string | null }>
  tasks: Task[]
  daily: ({ day: string } & Usage)[]
  limits: Limit[]
  unassigned: { turns: number; responses: number; total: number | null }
  models: Breakdown[]
  roles: Breakdown[]
}

export async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch('/api' + path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'Ошибка API (' + response.status + ')')
  }
  return response.status === 204 ? undefined as T : response.json()
}
