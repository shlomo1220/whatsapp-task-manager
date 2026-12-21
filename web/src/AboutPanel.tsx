import { useState } from 'react'
import type { FormEvent } from 'react'

function readStringProperty(value: unknown, key: string): string | null {
  if (typeof value !== 'object' || value === null || !(key in value)) {
    return null
  }
  const field: unknown = Reflect.get(value, key)
  return typeof field === 'string' ? field : null
}

export default function AboutPanel() {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [isSending, setIsSending] = useState(false)

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (!text || isSending) {
      return
    }

    setIsSending(true)
    setAnswer(null)
    setError(null)
    try {
      const response = await fetch('/api/about', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: text }),
      })
      const payload: unknown = await response.json()
      if (!response.ok) {
        setError(
          readStringProperty(payload, 'detail') ??
            'לא ניתן לעבד את השאלה. בדוק את אורכה ונסה שוב.',
        )
        return
      }

      const reply = readStringProperty(payload, 'reply')
      if (reply === null) {
        setError('התקבלה תשובה לא תקינה מהשרת המקומי.')
        return
      }
      setAnswer(reply)
    } catch {
      setError('לא הצלחתי להתחבר לשרת המקומי. בדוק שהוא פועל ונסה שוב.')
    } finally {
      setIsSending(false)
    }
  }

  return (
    <section className="about-panel" aria-label="אודות האתר">
      <h2>אודות האתר</h2>
      <p>כאן תוכלו לשאול ולקבל מידע על האתר.</p>
      <form className="about-form" onSubmit={(event) => void submitQuestion(event)}>
        <label className="about-label" htmlFor="about-question">שאלה על האתר</label>
        <input
          id="about-question"
          type="text"
          placeholder="למשל: איך פועלות תזכורות?"
          maxLength={1000}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button type="submit" disabled={isSending || !question.trim()}>
          {isSending ? 'מחפש תשובה…' : 'שאלו'}
        </button>
      </form>
      <p className="about-notice">
        השאלה נשלחת לספק AI ועשויה לעלות כסף. אין להזין פרטים רגישים.
      </p>
      {answer !== null && <p className="about-result" aria-live="polite">{answer}</p>}
      {error !== null && <p className="about-error" role="alert">{error}</p>}
    </section>
  )
}
