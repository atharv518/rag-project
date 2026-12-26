import { useState, type FormEvent } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { Arrow } from '../../components/Arrow'
import { messageFor, request } from '../../services/api'
import { useAuth } from './AuthProvider'

export function AccountForm({ register = false }: { register?: boolean }) {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const state = useLocation().state
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (user) return <Navigate to="/personal" replace />
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const email = String(data.get('email')).trim()
    const password = String(data.get('password'))
    setBusy(true)
    setError('')
    try {
      if (register) {
        const result = await request<{message:string}>('/auth/register', { email, password, full_name: data.get('name') })
        navigate('/login', { replace: true, state: { email, notice: result.message } })
      } else {
        await login(email, password)
        navigate('/personal', { replace: true })
      }
    } catch (e) {
      setError(messageFor(e))
    } finally {
      setBusy(false)
    }
  }

  return <section className="form-panel">
    <h1>{register ? 'Create an account' : 'Welcome back'}</h1>
    <p className="lead">{register ? 'Start a personal workspace with your email.' : 'Sign in to your NovaKnowledge workspace.'}</p>
    {!register && state?.notice && <p className="notice" role="status">{state.notice}</p>}
    <form onSubmit={submit}>
      {register && <label>Full name <span className="optional">(optional)</span>
        <input name="name" autoComplete="name" placeholder="Your name" maxLength={100}/>
      </label>}
      <label>Email address
        <input name="email" type="email" autoComplete="email" placeholder="you@example.com" required
          maxLength={254} defaultValue={register ? '' : state?.email ?? ''} />
      </label>
      <div>
        <label htmlFor="password">Password</label>
        <div className="password">
          <input id="password" name="password" type={visible ? 'text' : 'password'}
            autoComplete={register ? 'new-password' : 'current-password'}
            minLength={register ? 8 : 1} maxLength={128} required
            placeholder={register ? 'At least 8 characters' : 'Enter your password'} />
          <button type="button" aria-label={visible ? 'Hide password' : 'Show password'} onClick={() => setVisible(!visible)}>
            <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
              <path d="M2 12Q12 -3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/>
              {visible && <path d="M3 3L21 21"/>}
            </svg>
          </button>
        </div>
      </div>
      {error && <p role="alert">{error}</p>}
      <button className="action" disabled={busy}>
        {busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'} <Arrow/>
      </button>
    </form>
    <p className="switch">{register ? 'Already have an account?' : 'New to NovaKnowledge?'}{' '}
      <Link to={register ? '/login' : '/register'}>{register ? 'Sign in' : 'Create account'}</Link>
    </p>
    {!register && <>
      <div className="divider">or</div>
      <Link className="action secondary" to="/guest">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" aria-hidden="true">
          <circle cx="12" cy="12" r="9"/><path d="M3 12H21M12 3C6 8 6 16 12 21C18 16 18 8 12 3"/>
        </svg>Continue as guest
      </Link>
    </>}
  </section>
}
