import { ApiError, base, type Quota } from './api'

export interface Question {
  request_id: string
  conversation_id?: string
  question: string
}

export interface Reference {
  id: string
  name: string
  version: number
  page_number: number | null
  section: string | null
}

export interface Turn {
  key: string
  feedback: string | null
  conversation_id: string
  created_at: string
  messages: { role: 'user' | 'assistant'; content: string }[]
  sources: Reference[]
  unavailable: boolean
}

export async function streamChat(path: string, form: Question, signal: AbortSignal,
  account: string | undefined, onText: (text: string) => void, onQuota?: (quota: Quota) => void) {
  const response = await fetch(base + path + '/chat', {
    method: 'POST', signal, credentials: 'include', cache: 'no-store',
    headers: {
      'X-Nova-Client': 'web', 'Content-Type': 'application/json', Accept: 'text/event-stream',
      ...(account ? { 'X-Nova-Account': account } : {}),
    },
    body: JSON.stringify(form),
  })
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null)
    throw new ApiError(response.status, body?.error?.message || 'Unable to open chat.')
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  let text = ''
  try {
    while (true) {
      const {value, done} = await reader.read()
      if (done) throw new ApiError(502, 'The answer was interrupted. Try again.')
      pending += value
      const events = pending.split(/\r?\n\r?\n/)
      pending = events.pop() || ''
      for (const frame of events) {
        const [event, data] = frame.split(/\r?\n/)
        if (!data?.startsWith('data: ')) continue
        const payload = JSON.parse(data.slice(6))
        if (signal.aborted) throw signal.reason
        if (event === 'event: error') throw new ApiError(502, payload.message)
        if (event === 'event: start' && payload.quota) onQuota?.(payload.quota)
        if (event === 'event: delta') {
          text += payload.text
          onText(text)
        }
        if (event === 'event: done') return payload as Turn
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}
