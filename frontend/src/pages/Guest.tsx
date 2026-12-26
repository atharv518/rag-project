import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Arrow } from '../components/Arrow'
import { useAuth } from '../features/auth/AuthProvider'
import { ApiError, messageFor, request, type Quota } from '../services/api'

const topics = {
  workspaces: 'Do I need a company account?',
  sources: 'What is a citation?',
  privacy: 'What happens when I sign in?',
}

export function Guest() {
  const { user } = useAuth()
  const [quota, setQuota] = useState<Quota>()
  const [result, setResult] = useState<{question:string; answer:string}>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const retry = useRef<{topic:string; request_id:string}>()
  const started = useRef(false)
  async function open() {
    setBusy(true)
    setError('')
    try { setQuota(await request<Quota>('/public/session', {})) }
    catch (e) { setError(messageFor(e)) }
    finally { setBusy(false) }
  }
  useEffect(() => {
    if (!started.current) { started.current = true; void open() }
  }, [])

  useEffect(() => {
    if (!quota) return
    const untilReset = new Date(quota.resets_at).getTime() - Date.now()
    const timer = window.setTimeout(() => {
      retry.current = undefined
      setResult(undefined)
      void open()
    }, Math.max(1000, untilReset + 500))
    return () => window.clearTimeout(timer)
  }, [quota])

  async function ask(topic: keyof typeof topics) {
    setBusy(true)
    setError('')
    try {
      if (retry.current?.topic !== topic) retry.current = { topic, request_id: crypto.randomUUID() }
      const response = await request<Quota & {answer:string}>('/public/preview', retry.current)
      retry.current = undefined
      setQuota(response)
      setResult({ question: topics[topic], answer: response.answer })
    } catch (e) {
      if (e instanceof ApiError && [401, 429].includes(e.status)) await open()
      setError(messageFor(e))
    } finally { setBusy(false) }
  }

  return <section>
    <p className="eyebrow">Guest access</p>
    <h1>Public preview</h1>
    <p className="lead">Choose a sample question. These answers are written examples, separate from your personal workspace.</p>
    {quota && <>
      <div className="quota" role="status">{quota.remaining} of {quota.limit} questions left today</div>
      <div className="questions">
        {(Object.keys(topics) as (keyof typeof topics)[]).map(topic =>
          <button key={topic} disabled={busy || !quota.remaining} onClick={() => ask(topic)}>{topics[topic]}<Arrow/></button>)}
      </div>
      {result && <div className="notice" aria-live="polite"><strong>{result.question}</strong><p>{result.answer}</p></div>}
      {!quota.remaining && <p className="detail">The preview limit for this network resets at {new Date(quota.resets_at).toLocaleString()}.</p>}
    </>}
    {error && <p role="alert">{error}</p>}
    {!quota && (busy ? <p role="status">Opening preview…</p> : <button className="action secondary" onClick={open}>Try again</button>)}
    <Link className="action" to={user ? '/personal' : '/login'}>{user ? 'Back to personal workspace' : 'Sign in'}<Arrow/></Link>
    {!user && <p className="switch">New here? <Link to="/register">Create account</Link></p>}
  </section>
}
