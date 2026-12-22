export type NotificationTask = {
  id: number
  title: string
  status: 'todo' | 'in_progress' | 'done'
  due_at: string | null
  created_at: string
}

export function notificationKey(task: NotificationTask): string {
  return `${task.id}:${task.due_at}`
}

export function dueNotificationTasks(
  tasks: NotificationTask[],
  startedAt: number,
  now: number,
  notified: ReadonlySet<string>,
): NotificationTask[] {
  return tasks.filter((task) => {
    if (task.status === 'done' || task.due_at === null) {
      return false
    }
    const dueAt = Date.parse(task.due_at)
    const createdAt = Date.parse(task.created_at)
    return (
      Number.isFinite(dueAt) &&
      Number.isFinite(createdAt) &&
      dueAt >= startedAt &&
      dueAt >= createdAt &&
      dueAt <= now &&
      !notified.has(notificationKey(task))
    )
  })
}
