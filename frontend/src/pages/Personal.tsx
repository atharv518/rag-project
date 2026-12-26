import { useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { Arrow } from '../components/Arrow'
import { useAuth } from '../features/auth/AuthProvider'
import { messageFor } from '../services/api'

export function Personal() {
  const { user, error: connectionError, reload, logout } = useAuth()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  if (connectionError) return <section><h1>Workspace unavailable</h1><p role="alert">{connectionError}</p>
    <button className="action" onClick={reload}>Try again</button></section>
  if (!user) return <Navigate to="/login" replace/>
  return <section>
    <p className="eyebrow">Personal workspace</p>
    <h1>Welcome{user.full_name ? ', ' + user.full_name : ''}</h1>
    <p className="lead">Your personal space is ready. No organization is required.</p>
    <dl className="profile">
      <dt>Email address</dt><dd>{user.email}</dd>
      <dt>Member since</dt><dd>{new Date(user.created_at).toLocaleDateString(undefined, { dateStyle: 'long' })}</dd>
    </dl>
    <p className="detail">Document uploads and chat are coming later. You can explore sample questions in the public preview.</p>
    <Link className="action" to="/guest">Open public preview <Arrow/></Link>
    {error && <p role="alert">{error}</p>}
    <button className="action secondary" disabled={pending} onClick={async () => {
      setPending(true)
      try { await logout() } catch (e) { setError(messageFor(e)); setPending(false) }
    }}>{pending ? 'Signing out…' : 'Sign out'}</button>
  </section>
}
