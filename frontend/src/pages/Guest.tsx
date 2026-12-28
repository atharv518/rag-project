import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Arrow } from '../components/Arrow'
import { useAuth } from '../features/auth/AuthProvider'
import { messageFor, request, type Quota } from '../services/api'
import { Chat } from './Chat'

const topics = {
  workspaces: 'Do I need a company account?',
  sources: 'What is a citation?',
  privacy: 'What happens when I sign in?',
}

export function Guest() {
  const { user } = useAuth()
  const [quota, setQuota] = useState<Quota>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const active = useRef<AbortController>()
  async function open() {
    setBusy(true)
    setError('')
    const signal = active.current?.signal
    try {
      const next = await request<Quota>('/public/session', {}, signal)
      if (!signal?.aborted) setQuota(next)
    }
    catch (e) { if (!signal?.aborted) setError(messageFor(e)) }
    finally { if (!signal?.aborted) setBusy(false) }
  }
  useEffect(() => {
    const controller = new AbortController()
    active.current = controller
    queueMicrotask(() => { if (!controller.signal.aborted) void open() })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!quota) return
    const untilReset = new Date(quota.resets_at).getTime() - Date.now()
    const timer = window.setTimeout(() => {
      setQuota(undefined)
      void open()
    }, Math.max(1000, untilReset + 500))
    return () => window.clearTimeout(timer)
  }, [quota])

  return <section>
    <p className="eyebrow">Guest access</p>
    <h1>Public AI</h1>
    <p className="lead">Ask about the public NovaKnowledge guide. Guest history expires at midnight UTC.</p>
    {quota && <>
      <div className="quota" role="status">{quota.remaining} of {quota.limit} questions left today</div>
      <Chat path="/public" quota={quota} onQuota={setQuota} prompts={Object.values(topics)}/>
      {!quota.remaining && <p className="detail">The preview limit for this network resets at {new Date(quota.resets_at).toLocaleString()}.</p>}
    </>}
    {error && <p role="alert">{error}</p>}
    {!quota && (busy ? <p role="status">Opening preview…</p> : <button className="action secondary" onClick={open}>Try again</button>)}
    <Link className="action" to={user ? '/personal' : '/login'}>{user ? 'Back to personal workspace' : 'Sign in'}<Arrow/></Link>
    {!user && <p className="switch">New here? <Link to="/register">Create account</Link></p>}
  </section>
}
