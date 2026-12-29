import { useEffect, useRef, useState } from 'react'
import { ApiError, messageFor, request, type Quota } from '../services/api'
import { streamChat, type Question, type Reference, type Turn } from '../services/chat'
import { useAuth } from '../features/auth/useAuth'
import './chat.css'

type Passage = Reference & {content: string}
type Props = {
  path: string
  account?: string
  quota?: Quota
  onQuota?: (next: Quota) => void
  prompts?: string[]
  refresh?: boolean
}

function location(source: Reference) {
  return [source.name, 'v' + source.version, source.page_number && 'Page ' + source.page_number,
    source.section].filter(Boolean).join(' · ')
}

function Highlight({text, answer}: {text: string; answer: string}) {
  const start = text.indexOf(answer)
  if (start < 0) return <>{text}</>
  return <>{text.slice(0, start)}<mark>{answer}</mark>{text.slice(start + answer.length)}</>
}

export function Chat({path, account, quota, onQuota, prompts, refresh}: Props) {
  const { reload } = useAuth()
  const [turns, setTurns] = useState<Turn[]>([])
  const [selected, setSelected] = useState('')
  const [question, setQuestion] = useState('')
  const [current, setCurrent] = useState<Question>()
  const [answer, setAnswer] = useState('')
  const [error, setError] = useState('')
  const [retry, setRetry] = useState<Question>()
  const [passage, setPassage] = useState<{source: Passage; answer: string}>()
  const [version, setVersion] = useState(0)
  const dialog = useRef<HTMLDialogElement>(null)
  const transcript = useRef<HTMLDivElement>(null)
  const active = useRef<AbortController>()
  const reading = useRef<AbortController>()
  const citation = useRef<AbortController>()
  const exhausted = quota?.remaining === 0
  const conversations = new Map<string, string>()
  for (const turn of turns) {
    if (!conversations.has(turn.conversation_id))
      conversations.set(turn.conversation_id, turn.messages[0]?.content || 'Unavailable conversation')
  }

  function cancel() {
    active.current?.abort()
    active.current = undefined
    citation.current?.abort()
    setCurrent(undefined)
    setAnswer('')
    setPassage(undefined)
    setRetry(undefined)
    setError('')
  }

  useEffect(() => () => {
    active.current?.abort()
    citation.current?.abort()
  }, [])

  useEffect(() => {
    async function load() {
      reading.current?.abort()
      if (active.current || document.hidden) return
      const controller = new AbortController()
      reading.current = controller
      try {
        const rows = await request<Turn[]>(path + '/conversations', undefined, controller.signal, account)
        if (controller.signal.aborted) return
        setTurns(rows)
        setPassage(old => old && rows.some(t => t.sources.some(s => s.id === old.source.id)) ? old : undefined)
      } catch (e) {
        if (controller.signal.aborted) return
        setTurns([])
        setPassage(undefined)
        setError(messageFor(e))
        if (account && e instanceof ApiError && e.status === 401) reload()
      }
    }
    void load()
    const timer = window.setInterval(load, 15000)
    document.addEventListener('visibilitychange', load)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', load)
      reading.current?.abort()
    }
  }, [account, path, version, refresh, reload])

  useEffect(() => {
    const panel = transcript.current
    if (panel) panel.scrollTop = panel.scrollHeight
  }, [selected, current, answer])

  useEffect(() => {
    if (passage) dialog.current?.showModal()
    else dialog.current?.close()
  }, [passage])

  async function open(ref: Reference, text: string) {
    citation.current?.abort()
    const controller = new AbortController()
    citation.current = controller
    try {
      const source = await request<Passage>(path + '/citations/' + ref.id, undefined, controller.signal, account)
      if (!controller.signal.aborted && source.version === ref.version) setPassage({source, answer:text})
    } catch (e) {
      if (controller.signal.aborted) return
      setError(messageFor(e))
      setVersion(v => v + 1)
    }
  }

  async function send(form: Question) {
    if (active.current || !form.question) return
    reading.current?.abort()
    const controller = new AbortController()
    active.current = controller
    setCurrent(form)
    setQuestion('')
    setError('')
    setAnswer('')
    setRetry(undefined)
    try {
      const turn = await streamChat(path, form, controller.signal, account, setAnswer, onQuota)
      if (controller.signal.aborted) return
      setTurns(old => [...old.filter(t => t.created_at !== turn.created_at), turn])
      setSelected(turn.conversation_id)
    } catch (e) {
      if (controller.signal.aborted) return
      setError(messageFor(e))
      if (e instanceof ApiError && e.status === 401 && account) reload()
      if (e instanceof ApiError && e.status === 429 && quota) onQuota?.({...quota, remaining:0})
      else setRetry(form)
    } finally {
      if (!controller.signal.aborted) {
        active.current = undefined
        setCurrent(undefined)
        setAnswer('')
        setVersion(v => v + 1)
      }
    }
  }

  async function rate(key: string, rating: string) {
    try {
      await request(path + '/feedback/' + key, {rating}, undefined, account)
      setTurns(rows => rows.map(t => t.key === key ? {...t, feedback:rating} : t))
    } catch (e) { setError(messageFor(e)) }
  }

  function ask(text: string) {
    void send({ request_id: crypto.randomUUID(), question:text.trim(), conversation_id:selected || undefined })
  }

  function select(id: string) {
    cancel()
    setQuestion('')
    setSelected(id)
    setVersion(v => v + 1)
  }

  return <div className="chat" aria-label="Workspace chat">
    <div className="chat-head">
      <strong>Chat</strong>
      <select aria-label="Chat history" value={selected} onChange={e => select(e.target.value)}>
        <option value="">History</option>
        {[...conversations].reverse().map(([id, title]) =>
          <option key={id} value={id}>{title.slice(0, 64)}</option>)}
      </select>
      <button onClick={() => select('')}>New chat</button>
    </div>
    {prompts && !selected && !current && <div className="questions">
      {prompts.map(text => <button key={text} disabled={exhausted} onClick={() => ask(text)}>{text}</button>)}
    </div>}
    <div className="transcript" ref={transcript} aria-live="polite">
      {turns.filter(t => t.conversation_id === selected).map(turn => turn.unavailable
        ? <p key={turn.created_at}>This exchange is unavailable because its source or permissions changed.</p>
        : <article key={turn.created_at}>
          <p className="question">{turn.messages[0].content}</p>
          <p className="answer">{turn.messages[1].content}</p>
          {turn.sources.map(ref => <button className="source" key={ref.id}
            onClick={() => void open(ref, turn.messages[1].content)}>{location(ref)}</button>)}
          <div className="review">
            <select aria-label="Rate this answer" value={turn.feedback || ''}
              onChange={e => void rate(turn.key, e.target.value)}>
              <option value="" disabled>Rate this answer</option>
              <option value="helpful">Helpful</option>
              <option value="unhelpful">Unhelpful</option>
              <option value="incorrect">Incorrect answer</option>
              <option value="wrong_citation">Wrong citation</option>
              <option value="outdated">Outdated information</option>
              <option value="missing_evidence">Missing evidence</option>
            </select>
            {!turn.sources.length && <button disabled={!!current || exhausted}
              onClick={() => ask(turn.messages[0].content)}>Recheck question</button>}
          </div>
        </article>)}
      {current && <article><p className="question">{current.question}</p>
        <p className="answer">{answer || 'Searching documents…'}</p></article>}
    </div>
    {error && <div role="alert">{error} {retry && <button onClick={() => void send(retry)}>Retry</button>}</div>}
    <form className="composer" onSubmit={e => { e.preventDefault(); ask(question) }}>
      <textarea rows={2} maxLength={1500} aria-label="Ask a question" disabled={!!current || exhausted}
        placeholder={quota ? 'Ask about NovaKnowledge…' : 'Ask about your documents…'}
        value={question} onChange={e => setQuestion(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            ask(question)
          }
        }}/>
      {current ? <button type="button" className="action" onClick={cancel}>Stop</button>
        : <button className="action" disabled={!question.trim() || exhausted}>Ask</button>}
    </form>
    <dialog ref={dialog} onClose={() => setPassage(undefined)} aria-label="Source passage">
      {passage && <><button onClick={() => setPassage(undefined)}>Close</button>
        <strong>{location(passage.source)}</strong>
        <p><Highlight text={passage.source.content} answer={passage.answer}/></p></>}
    </dialog>
  </div>
}
