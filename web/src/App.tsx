import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import AboutPanel from './AboutPanel'
import { parseConfirmation } from './chatConfirmation'
import { dueNotificationTasks, notificationKey } from './taskNotifications'
import './App.css'

type ChatMessage = {
  id: string
  role: 'assistant' | 'user'
  text: string
  createdAt: Date
  confirmation?: string
}

type ChatResponse = {
  reply: string
  mutated: boolean
}

type TaskStatus = 'todo' | 'in_progress' | 'done'

type TaskRow = {
  id: number
  title: string
  notes: string
  status: TaskStatus
  priority: 'low' | 'normal' | 'high'
  due_at: string | null
  created_at: string
  updated_at: string
  version?: number
}

type TaskListResponse = {
  items: TaskRow[]
  total: number
  limit: number
  offset: number
}

const suggestedMessages = [
  'צור משימה: לקנות חלב',
  'מה יש לי היום',
  'סיימתי את משימה 1',
]

const statusLabels: Record<TaskStatus, string> = {
  todo: 'לביצוע',
  in_progress: 'בתהליך',
  done: 'הושלמה',
}

const priorityLabels = {
  low: 'נמוכה',
  normal: 'רגילה',
  high: 'גבוהה',
} as const

function formatDueAt(value: string | null): string {
  if (value === null) {
    return 'ללא תאריך יעד'
  }

  return new Intl.DateTimeFormat('he-IL', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Jerusalem',
  }).format(new Date(value))
}

function isChatResponse(value: unknown): value is ChatResponse {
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

function isTaskRow(value: unknown): value is TaskRow {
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

function isTaskListResponse(value: unknown): value is TaskListResponse {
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

function newMessage(
  role: ChatMessage['role'],
  text: string,
  confirmation?: string,
): ChatMessage {
  return {
    id: crypto.randomUUID(),
    role,
    text,
    createdAt: new Date(),
    confirmation,
  }
}

function App() {
  const [notificationPermission, setNotificationPermission] = useState<
    NotificationPermission | 'unsupported'
  >(() => ('Notification' in window ? Notification.permission : 'unsupported'))
  const [notificationError, setNotificationError] = useState<string | null>(null)
  const [activeView, setActiveView] = useState<'chat' | 'tasks'>('chat')
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: 'welcome',
      role: 'assistant',
      text: 'היי! אני כאן כדי לעזור לך לעשות סדר במשימות. במה נתחיל?',
      createdAt: new Date(),
    },
  ])
  const [draft, setDraft] = useState('')
  const [isSending, setIsSending] = useState(false)
  const [tasks, setTasks] = useState<TaskRow[]>([])
  const [taskTotal, setTaskTotal] = useState(0)
  const [taskSearch, setTaskSearch] = useState('')
  const [taskStatus, setTaskStatus] = useState<TaskStatus | 'all'>('all')
  const [showDeleted, setShowDeleted] = useState(false)
  const [changingTaskId, setChangingTaskId] = useState<number | null>(null)
  const [taskOffset, setTaskOffset] = useState(0)
  const [taskRevision, setTaskRevision] = useState(0)
  const [isLoadingTasks, setIsLoadingTasks] = useState(false)
  const [taskError, setTaskError] = useState<string | null>(null)
  const conversationRef = useRef<HTMLDivElement>(null)
  const pageSize = 20

  useEffect(() => {
    if (!('Notification' in window)) {
      return
    }
    function updatePermission() {
      setNotificationPermission(Notification.permission)
    }
    window.addEventListener('focus', updatePermission)
    return () => window.removeEventListener('focus', updatePermission)
  }, [])

  useEffect(() => {
    if (notificationPermission !== 'granted') {
      return
    }

    const startedAt = Date.now()
    const notified = new Set<string>()
    const controller = new AbortController()
    let timer: number | undefined

    async function checkDueTasks() {
      try {
        const allTasks: TaskRow[] = []
        const limit = 100
        let total: number
        do {
          const params = new URLSearchParams({ limit: String(limit), offset: String(allTasks.length) })
          const response = await fetch(`/api/tasks?${params.toString()}`, {
            signal: controller.signal,
          })
          if (!response.ok) {
            throw new Error('Task notification request failed')
          }
          const payload: unknown = await response.json()
          if (!isTaskListResponse(payload)) {
            throw new Error('Task notification response was invalid')
          }
          if (payload.items.length === 0 && allTasks.length < payload.total) {
            throw new Error('Task notification pagination was incomplete')
          }
          allTasks.push(...payload.items)
          total = payload.total
        } while (allTasks.length < total)

        if (controller.signal.aborted) {
          return
        }
        for (const task of dueNotificationTasks(allTasks, startedAt, Date.now(), notified)) {
          new Notification('הגיע מועד המשימה', {
            body: `משימה ${task.id}: ${task.title}`,
            tag: `task-due-${notificationKey(task)}`,
          })
          notified.add(notificationKey(task))
        }
        setNotificationError(null)
      } catch {
        if (!controller.signal.aborted) {
          setNotificationError('לא ניתן לבדוק התראות כרגע. ודא שהשרת פועל ושהדפדפן מאפשר התראות.')
        }
      } finally {
        if (!controller.signal.aborted) {
          timer = window.setTimeout(() => void checkDueTasks(), 10000)
        }
      }
    }

    void checkDueTasks()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [notificationPermission])

  async function enableNotifications() {
    try {
      const permission = await Notification.requestPermission()
      setNotificationPermission(permission)
      setNotificationError(null)
    } catch {
      setNotificationError('לא ניתן לבקש הרשאה להתראות בדפדפן הזה.')
    }
  }

  useEffect(() => {
    const conversation = conversationRef.current
    if (conversation) {
      conversation.scrollTo({ top: conversation.scrollHeight, behavior: 'smooth' })
    }
  }, [messages, isSending])

  useEffect(() => {
    if (activeView !== 'tasks') {
      return
    }

    const controller = new AbortController()
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(taskOffset),
    })
    if (taskSearch.trim()) {
      params.set('q', taskSearch.trim())
    }
    if (taskStatus !== 'all') {
      params.set('status', taskStatus)
    }
    if (showDeleted) {
      params.set('deleted', 'true')
    }

    async function loadTasks() {
      setIsLoadingTasks(true)
      setTaskError(null)
      try {
        const response = await fetch(`/api/tasks?${params.toString()}`, {
          signal: controller.signal,
        })
        if (!response.ok) {
          throw new Error(`Task request failed with status ${response.status}`)
        }

        const payload: unknown = await response.json()
        if (!isTaskListResponse(payload)) {
          throw new Error('Task response did not match the expected shape')
        }
        if (showDeleted && payload.items.some((task) => task.version === undefined)) {
          setTasks([])
          setTaskTotal(0)
          setTaskError('השרת הנוכחי אינו תומך בהצגת הפח. יש להפעיל שרת מעודכן.')
          return
        }

        setTasks(payload.items)
        setTaskTotal(payload.total)
      } catch {
        if (!controller.signal.aborted) {
          setTaskError('לא הצלחתי לטעון את המשימות. בדוק שהשרת המקומי פועל ונסה שוב.')
        }
      } finally {
        if (!controller.signal.aborted) {
          setIsLoadingTasks(false)
        }
      }
    }

    void loadTasks()
    return () => controller.abort()
  }, [activeView, showDeleted, taskOffset, taskRevision, taskSearch, taskStatus])

  async function changeDeletion(task: TaskRow) {
    if (changingTaskId !== null) {
      return
    }
    if (task.version === undefined) {
      setTaskError('השרת הנוכחי אינו תומך בפעולה הזו. יש להפעיל שרת מעודכן.')
      return
    }
    const action = showDeleted ? 'לשחזר' : 'להעביר לפח'
    if (!window.confirm(`האם ${action} את משימה ${task.id}: ${task.title}?`)) {
      return
    }
    setChangingTaskId(task.id)
    setTaskError(null)
    try {
      const response = await fetch(
        `/api/tasks/${task.id}/${showDeleted ? 'restore' : 'delete'}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ expected_version: task.version, confirmed: true }),
        },
      )
      if (!response.ok) {
        throw new Error(`Task action failed with status ${response.status}`)
      }
      setTaskOffset(0)
      setTaskRevision((revision) => revision + 1)
    } catch {
      setTaskError('לא הצלחתי לעדכן את המשימה. רענן את הרשימה ונסה שוב.')
    } finally {
      setChangingTaskId(null)
    }
  }

  async function sendMessage(message: string, displayText?: string) {
    const text = message.trim()
    if (!text || isSending) {
      return
    }

    setMessages((current) => [...current, newMessage('user', displayText ?? text)])
    setDraft('')
    setIsSending(true)

    try {
      const response = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text }),
      })

      if (!response.ok) {
        throw new Error(`Chat request failed with status ${response.status}`)
      }

      const payload: unknown = await response.json()
      if (!isChatResponse(payload)) {
        throw new Error('Chat response did not match the expected shape')
      }

      const confirmation = payload.mutated ? null : parseConfirmation(payload.reply)
      setMessages((current) => [
        ...current,
        newMessage('assistant', confirmation?.text ?? payload.reply, confirmation?.command),
      ])
      if (payload.mutated) {
        setTaskRevision((revision) => revision + 1)
      }
    } catch {
      setMessages((current) => [
        ...current,
        newMessage(
          'assistant',
          'לא הצלחתי להתחבר לשרת המקומי. ודא ששרת המשימות פועל ונסה שוב.',
        ),
      ])
    } finally {
      setIsSending(false)
    }
  }

  function submitMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendMessage(draft)
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      event.currentTarget.form?.requestSubmit()
    }
  }

  function startNewChat() {
    setMessages([
      {
        id: 'welcome',
        role: 'assistant',
        text: 'היי! אני כאן כדי לעזור לך לעשות סדר במשימות. במה נתחיל?',
        createdAt: new Date(),
      },
    ])
    setDraft('')
    setActiveView('chat')
  }

  return (
    <div className="app-shell" dir="rtl">
      <aside className="sidebar">
        <a className="brand" href="/" aria-label="סדר יום - דף הבית">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24">
              <path d="M8 5h12M8 12h12M8 19h12M3.5 5h.01M3.5 12h.01M3.5 19h.01" />
            </svg>
          </span>
          <span>
            <strong>סדר יום</strong>
            <small>מנהל המשימות האישי</small>
          </span>
        </a>

        <div className="sidebar-section">
          <p className="sidebar-label">המרחב שלך</p>
          <div className="nav-list">
            <button
              className={`nav-item ${activeView === 'chat' ? 'active' : ''}`}
              type="button"
              aria-current={activeView === 'chat' ? 'page' : undefined}
              onClick={() => setActiveView('chat')}
            >
              <span className="nav-icon" aria-hidden="true">✦</span>
              <span>הצ׳אט שלי</span>
              {activeView === 'chat' && <span className="nav-indicator" />}
            </button>
            <button
              className={`nav-item ${activeView === 'tasks' ? 'active' : ''}`}
              type="button"
              aria-current={activeView === 'tasks' ? 'page' : undefined}
              onClick={() => setActiveView('tasks')}
            >
              <span className="nav-icon" aria-hidden="true">▤</span>
              <span>המשימות שלי</span>
              {activeView === 'tasks' && <span className="nav-indicator" />}
            </button>
          </div>
        </div>

        <AboutPanel />

        <div className="notification-settings">
          <strong>התראות למועדי משימות</strong>
          {notificationPermission === 'default' && (
            <button type="button" onClick={() => void enableNotifications()}>
              הפעלת התראות
            </button>
          )}
          {notificationPermission === 'granted' && (
            <small>פעילות כשהאפליקציה פתוחה והשרת זמין.</small>
          )}
          {notificationPermission === 'denied' && (
            <small>ההתראות חסומות. אפשר לשנות זאת בהגדרות הדפדפן.</small>
          )}
          {notificationPermission === 'unsupported' && (
            <small>הדפדפן הזה אינו תומך בהתראות.</small>
          )}
          {notificationError && <small role="alert">{notificationError}</small>}
        </div>

        <div className="sidebar-bottom">
          <div className="local-status">
            <span className="status-dot" />
            <span>
              <strong>רץ אצלך במחשב</strong>
              <small>AI פעיל שולח הודעות לספק חיצוני</small>
            </span>
          </div>
          <div className="profile">
            <span className="profile-avatar" aria-hidden="true">א</span>
            <span>
              <strong>החשבון שלי</strong>
              <small>מרחב אישי</small>
            </span>
            <span className="profile-menu" aria-hidden="true">•••</span>
          </div>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="breadcrumb">
            <span>המרחב שלי</span>
            <span className="breadcrumb-separator">/</span>
            <strong>{activeView === 'chat' ? 'עוזר המשימות' : 'המשימות שלי'}</strong>
          </div>
          <div className="topbar-actions">
            <span className="local-badge">
              <span className="status-dot" />
              סביבת פיתוח מקומית
            </span>
            <button
              className="icon-button"
              type="button"
              aria-label="התחלת שיחה חדשה"
              onClick={startNewChat}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 5v14M5 12h14" />
              </svg>
            </button>
          </div>
        </header>

        {activeView === 'chat' ? (
          <section className="chat-layout" aria-label="צ׳אט לניהול משימות">
          <div className="chat-heading">
            <div className="assistant-avatar" aria-hidden="true">
              <svg viewBox="0 0 24 24">
                <path d="M12 3.5 14.2 9.8 20.5 12l-6.3 2.2L12 20.5l-2.2-6.3L3.5 12l6.3-2.2L12 3.5Z" />
              </svg>
            </div>
            <div>
              <p className="eyebrow">העוזר האישי שלך</p>
              <h1>מה על הפרק היום?</h1>
              <p className="chat-date">
                {new Intl.DateTimeFormat('he-IL', {
                  weekday: 'long',
                  day: 'numeric',
                  month: 'long',
                }).format(new Date())}
              </p>
            </div>
          </div>

          <div className="conversation" ref={conversationRef} aria-live="polite">
            <div className="conversation-divider">
              <span>השיחה שלך</span>
            </div>
            <div className="message-list">
              {messages.map((message) => (
                <article className={`message-row ${message.role}`} key={message.id}>
                  {message.role === 'assistant' && (
                    <span className="message-avatar" aria-hidden="true">✦</span>
                  )}
                  <div className="message-content">
                    <div className="message-bubble">
                      <p>
                        {message.confirmation
                          ? (parseConfirmation(message.text)?.text ?? message.text)
                          : message.text}
                      </p>
                      {message.confirmation && message.id === messages[messages.length - 1].id && (
                        <button
                          className="confirmation-button"
                          type="button"
                          disabled={isSending}
                          onClick={() => {
                            if (message.confirmation) {
                              void sendMessage(message.confirmation, 'אישרתי')
                            }
                          }}
                        >
                          אישור
                        </button>
                      )}
                    </div>
                    <time className="message-time">
                      {new Intl.DateTimeFormat('he-IL', {
                        hour: '2-digit',
                        minute: '2-digit',
                      }).format(message.createdAt)}
                    </time>
                  </div>
                </article>
              ))}
              {isSending && (
                <div className="message-row assistant" aria-label="העוזר כותב">
                  <span className="message-avatar" aria-hidden="true">✦</span>
                  <div className="message-bubble typing-indicator">
                    <span />
                    <span />
                    <span />
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="composer-area">
            {messages.length === 1 && (
              <div className="suggestions" aria-label="הצעות להתחלה">
                <span className="suggestions-label">אפשר להתחיל למשל עם</span>
                <div className="suggestion-list">
                  {suggestedMessages.map((suggestion) => (
                    <button
                      className="suggestion-chip"
                      key={suggestion}
                      type="button"
                      onClick={() => void sendMessage(suggestion)}
                    >
                      {suggestion}
                      <span aria-hidden="true">↗</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <form className="composer" onSubmit={submitMessage}>
              <textarea
                aria-label="כתיבת הודעה"
                placeholder="כתוב הודעה או פקודה בעברית..."
                rows={1}
                maxLength={2000}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={handleComposerKeyDown}
              />
              <div className="composer-footer">
                <span className="composer-hint">Enter לשליחה · Shift+Enter לשורה חדשה</span>
                <button
                  className="send-button"
                  type="submit"
                  disabled={isSending || !draft.trim()}
                  aria-label="שליחת הודעה"
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="m5 12 14-7-4.5 14-3-5-6.5-2Z" />
                    <path d="m11.5 14 4-4" />
                  </svg>
                </button>
              </div>
            </form>
            <p className="privacy-note">
              <span aria-hidden="true">⌑</span>
              צ׳אט מקומי · הפעלת AI שולחת הודעות ל־OpenAI
            </p>
          </div>
          </section>
        ) : (
          <section className="tasks-layout" aria-label="טבלת המשימות">
            <header className="tasks-heading">
              <div>
                <p className="eyebrow">המידע שלך, במקום אחד</p>
                <h1>המשימות שלי</h1>
                <p className="tasks-description">
                  כאן אפשר לחפש ולעקוב אחרי המשימות שנשמרו במרחב האישי שלך.
                </p>
              </div>
              <button
                className="refresh-button"
                type="button"
                onClick={() => setTaskRevision((revision) => revision + 1)}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M20 7v5h-5M4 17v-5h5" />
                  <path d="M5.5 9a7 7 0 0 1 11.7-2L20 12M4 12l2.8 5a7 7 0 0 0 11.7-2" />
                </svg>
                רענון
              </button>
            </header>

            <div className="task-toolbar">
              <label className="task-search">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="10.8" cy="10.8" r="6.8" />
                  <path d="m16 16 4.5 4.5" />
                </svg>
                <input
                  type="search"
                  aria-label="חיפוש משימות"
                  placeholder="חפש לפי שם או הערות..."
                  value={taskSearch}
                  onChange={(event) => {
                    setTaskSearch(event.target.value)
                    setTaskOffset(0)
                  }}
                />
              </label>
              <label className="task-filter">
                <span>סטטוס</span>
                <select
                  aria-label="סינון לפי סטטוס"
                  value={taskStatus}
                  onChange={(event) => {
                    const value = event.currentTarget.value
                    if (
                      value === 'all' ||
                      value === 'todo' ||
                      value === 'in_progress' ||
                      value === 'done'
                    ) {
                      setTaskStatus(value)
                      setTaskOffset(0)
                    }
                  }}
                >
                  <option value="all">כל המשימות</option>
                  <option value="todo">לביצוע</option>
                  <option value="in_progress">בתהליך</option>
                  <option value="done">הושלמו</option>
                </select>
              </label>
              <button
                type="button"
                className="refresh-button"
                onClick={() => {
                  setShowDeleted((current) => !current)
                  setTaskOffset(0)
                  setTasks([])
                  setTaskTotal(0)
                }}
              >
                {showDeleted ? 'הצגת משימות פעילות' : 'הצגת הפח'}
              </button>
              <span className="task-count">{taskTotal} משימות</span>
            </div>

            {taskError && (
              <div className="task-error" role="alert">
                <span>{taskError}</span>
                <button
                  type="button"
                  onClick={() => setTaskRevision((revision) => revision + 1)}
                >
                  לנסות שוב
                </button>
              </div>
            )}

            <div className="task-table-wrap">
              <table className="task-table">
                <thead>
                  <tr>
                    <th scope="col">משימה</th>
                    <th scope="col">תאריך יעד</th>
                    <th scope="col">עדיפות</th>
                    <th scope="col">סטטוס</th>
                    <th scope="col">פעולות</th>
                  </tr>
                </thead>
                <tbody>
                  {isLoadingTasks ? (
                    <tr>
                      <td className="table-state" colSpan={5}>טוען משימות...</td>
                    </tr>
                  ) : tasks.length === 0 ? (
                    <tr>
                      <td className="table-state" colSpan={5}>
                        {taskSearch || taskStatus !== 'all'
                          ? 'לא נמצאו משימות שמתאימות לחיפוש.'
                          : showDeleted
                            ? 'הפח ריק.'
                            : 'עדיין אין משימות. אפשר ליצור אחת דרך הצ׳אט.'}
                      </td>
                    </tr>
                  ) : (
                    tasks.map((task) => (
                      <tr key={task.id}>
                        <td>
                          <div className="task-name">
                            <span className={`task-number status-${task.status}`}>
                              {task.id}
                            </span>
                            <span>
                              <strong>{task.title}</strong>
                              {task.notes && <small>{task.notes}</small>}
                            </span>
                          </div>
                        </td>
                        <td className={task.due_at ? '' : 'muted-cell'}>
                          {formatDueAt(task.due_at)}
                        </td>
                        <td>
                          <span className={`priority-label priority-${task.priority}`}>
                            <span />
                            {priorityLabels[task.priority]}
                          </span>
                        </td>
                        <td>
                          <span className={`status-label status-${task.status}`}>
                            {statusLabels[task.status]}
                          </span>
                        </td>
                        <td>
                          <button
                            type="button"
                            disabled={changingTaskId !== null}
                            onClick={() => void changeDeletion(task)}
                          >
                            {showDeleted ? 'שחזור' : 'העברה לפח'}
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <footer className="task-pagination">
              <span>
                {taskTotal === 0
                  ? 'אין משימות להצגה'
                  : `מציג ${taskOffset + 1}–${Math.min(taskOffset + pageSize, taskTotal)} מתוך ${taskTotal}`}
              </span>
              <div>
                <button
                  type="button"
                  disabled={taskOffset === 0 || isLoadingTasks}
                  onClick={() => setTaskOffset((offset) => Math.max(0, offset - pageSize))}
                >
                  הקודם
                </button>
                <button
                  type="button"
                  disabled={taskOffset + pageSize >= taskTotal || isLoadingTasks}
                  onClick={() => setTaskOffset((offset) => offset + pageSize)}
                >
                  הבא
                </button>
              </div>
            </footer>
          </section>
        )}
      </main>
    </div>
  )
}

export default App
