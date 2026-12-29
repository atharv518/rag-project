import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { messageFor, request, restoreProfile, withSessionLock, type Profile } from '../../services/api'

interface Identity {
  user: Profile | null
  checking: boolean
  error: string
  reload: () => void
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

const Context = createContext<Identity | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Profile | null>(null)
  const [checking, setChecking] = useState(true)
  const [error, setError] = useState('')
  const version = useRef(0)
  const channel = useRef<BroadcastChannel>()

  const reload = useCallback(() => {
    const attempt = ++version.current
    restoreProfile().then(profile => {
      if (attempt === version.current) {
        setError('')
        setUser(profile)
      }
    }).catch(err => {
      if (attempt === version.current) {
        setUser(null)
        setError(messageFor(err))
      }
    }).finally(() => {
      if (attempt === version.current) setChecking(false)
    })
  }, [])

  useEffect(() => {
    reload()
    const events = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('nova-auth') : undefined
    channel.current = events
    if (events) events.onmessage = () => { setUser(null); setChecking(true); reload() }
    const visible = () => { if (!document.hidden) reload() }
    document.addEventListener('visibilitychange', visible)
    return () => {
      events?.close()
      document.removeEventListener('visibilitychange', visible)
    }
  }, [reload])

  useEffect(() => {
    if (!user) return
    const timer = window.setInterval(() => { if (!document.hidden) reload() }, 5 * 60_000)
    return () => window.clearInterval(timer)
  }, [user, reload])

  async function login(email: string, password: string) {
    const profile = await withSessionLock(() => request<Profile>('/auth/login', { email, password }))
    version.current++
    setError('')
    setUser(profile)
    channel.current?.postMessage('changed')
  }

  async function logout() {
    await withSessionLock(() => request('/auth/logout', {}))
    version.current++
    setUser(null)
    channel.current?.postMessage('changed')
  }

  return <Context.Provider value={{ user, checking, error, reload, login, logout }}>{children}</Context.Provider>
}

export function useAuth() {
  const auth = useContext(Context)
  if (!auth) throw new Error('AuthProvider is required')
  return auth
}
