import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/taskNotifications.ts', import.meta.url), 'utf8')
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText
const { dueNotificationTasks, notificationKey } = await import(
  `data:text/javascript;base64,${Buffer.from(javascript).toString('base64')}`
)

const startedAt = Date.parse('2026-06-15T08:00:00Z')
const now = Date.parse('2026-06-15T08:01:00Z')
const task = {
  id: 1,
  title: 'בדיקה',
  status: 'todo',
  created_at: '2026-06-15T07:00:00Z',
  due_at: '2026-06-15T08:00:30Z',
}

test('only unfinished tasks due since activation are selected', () => {
  const tasks = [
    task,
    { ...task, id: 2, status: 'done' },
    { ...task, id: 3, due_at: '2026-06-15T07:59:59Z' },
    { ...task, id: 4, due_at: '2026-06-15T08:02:00Z' },
    { ...task, id: 5, due_at: null },
    { ...task, id: 6, due_at: 'invalid' },
    { ...task, id: 7, created_at: '2026-06-15T08:00:45Z' },
    { ...task, id: 8, status: 'in_progress' },
  ]
  assert.deepEqual(dueNotificationTasks(tasks, startedAt, now, new Set()).map((item) => item.id), [
    1, 8,
  ])
})

test('a task is notified once per due time in the open page', () => {
  const notified = new Set([notificationKey(task)])
  assert.deepEqual(dueNotificationTasks([task], startedAt, now, notified), [])
  const rescheduled = { ...task, due_at: '2026-06-15T08:00:45Z' }
  assert.deepEqual(dueNotificationTasks([rescheduled], startedAt, now, notified), [rescheduled])
})
