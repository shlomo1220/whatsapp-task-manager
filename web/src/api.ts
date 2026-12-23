export type ChatMessage = {
  id: string
  role: 'assistant' | 'user'
  text: string
  createdAt: Date
  confirmation?: string
}

export type ChatResponse = {
  reply: string
  mutated: boolean
}

export type TaskStatus = 'todo' | 'in_progress' | 'done'
export type TaskPriority = 'low' | 'normal' | 'high'

export type TaskRow = {
  id: number
  title: string
  notes: string
  status: TaskStatus
  priority: TaskPriority
  due_at: string | null
  created_at: string
  updated_at: string
  version?: number
}

export type TaskListResponse = {
  items: TaskRow[]
  total: number
  limit: number
  offset: number
}

export const statusLabels: Record<TaskStatus, string> = {
  todo: 'לביצוע',
  in_progress: 'בתהליך',
  done: 'הושלמה',
}

export const priorityLabels: Record<TaskPriority, string> = {
  low: 'נמוכה',
  normal: 'רגילה',
  high: 'גבוהה',
}

export function formatDueAt(value: string | null): string {
  if (value === null) {
    return 'ללא תאריך יעד'
  }

  return new Intl.DateTimeFormat('he-IL', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Jerusalem',
  }).format(new Date(value))
}

export function isChatResponse(value: unknown): value is ChatResponse {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  return (
    'reply' in value &&
    typeof value.reply === 'string' &&
    'mutated' in value &&
    typeof value.mutated === 'boolean'
  )
}

export function isTaskRow(value: unknown): value is TaskRow {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  return (
    'id' in value &&
    typeof value.id === 'number' &&
    'title' in value &&
    typeof value.title === 'string' &&
    'notes' in value &&
    typeof value.notes === 'string' &&
    'status' in value &&
    (value.status === 'todo' || value.status === 'in_progress' || value.status === 'done') &&
    'priority' in value &&
    (value.priority === 'low' || value.priority === 'normal' || value.priority === 'high') &&
    'due_at' in value &&
    (typeof value.due_at === 'string' || value.due_at === null) &&
    'created_at' in value &&
    typeof value.created_at === 'string' &&
    'updated_at' in value &&
    typeof value.updated_at === 'string' &&
    (!('version' in value) || typeof value.version === 'number')
  )
}

export function isTaskListResponse(value: unknown): value is TaskListResponse {
  if (typeof value !== 'object' || value === null || !('items' in value)) {
    return false
  }

  return (
    Array.isArray(value.items) &&
    value.items.every(isTaskRow) &&
    'total' in value &&
    typeof value.total === 'number' &&
    'limit' in value &&
    typeof value.limit === 'number' &&
    'offset' in value &&
    typeof value.offset === 'number'
  )
}
