import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, Navigate, NavLink, useNavigate } from 'react-router-dom'
import { Landscape } from '../components/Landscape'
import { Arrow } from '../components/Arrow'
import { useAuth } from '../features/auth/useAuth'
import { ApiError, messageFor, request, type Profile } from '../services/api'
import { Guest } from './Guest'
import { Chat } from './Chat'
import { Documents } from './Documents'
import { Personal } from './Personal'
import { Organization, type Company, type Team, type Access } from './Organization'
import type { Report } from './Dashboard'
import './workspace.css'

type Selection = { companies: Company[]; company?: Company; team?: Team; access?: Access; report?: Report }
export type Submit = <T>(path: string, data: unknown, success?: (result: T) => void) => Promise<void>

// The parent keys this entire tree by account and path. No private state survives a switch.
export function Workspace({ user, path }: {user: Profile; path: string}) {
  const navigate = useNavigate()
  const { logout, reload } = useAuth()
  const org = path.startsWith('/org/')
  const [selection, setSelection] = useState<Selection>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const read = useRef<AbortController>()
  const write = useRef<AbortController>()
  const [version, setVersion] = useState(0)
  const retry = () => setVersion(v => v + 1)

  useEffect(() => {
    async function load() {
      if (write.current || document.hidden) return
      read.current?.abort()
      const controller = new AbortController()
      read.current = controller
      const { signal } = controller
      try {
        const companies = await request<Company[]>('/organizations', undefined, signal, user.id)
        if (signal.aborted) return
        setSelection(previous => {
          const current = companies.find(c => c.id === previous?.company?.id)
          if (!current || current.role !== previous?.company?.role) return { companies }
          return { ...previous, companies }
        })
        let company, team, access, report
        if (org && /^\/org\/[a-f0-9-]{36}$/.test(path)) {
          company = await request<Company>(path, undefined, signal, user.id)
          access = await request<Access>(path + '/access', undefined, signal, user.id)
          if (company.role === 'admin') team = await request<Team>(path + '/team', undefined, signal, user.id)
          if (company.role === 'admin' || (company.role === 'manager' && access.department))
            report = await request<Report>(path + '/report', undefined, signal, user.id)
        }
        if (signal.aborted) return
        setSelection({ companies, company, team, access, report })
        setFailure('')
      } catch (e) {
        if (signal.aborted) return
        setSelection(undefined)
        setFailure(messageFor(e))
        if (e instanceof ApiError && e.status === 401) reload()
      }
    }
    const visible = () => {
      if (document.hidden) {
        read.current?.abort()
      } else void load()
    }
    void load()
    const timer = window.setInterval(load, 30000)
    document.addEventListener('visibilitychange', visible)
    window.addEventListener('pageshow', visible)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', visible)
      window.removeEventListener('pageshow', visible)
      read.current?.abort()
      write.current?.abort()
    }
  }, [org, path, version, reload, user.id])

  const submit: Submit = async <T,>(endpoint: string, data: unknown, success?: (result: T) => void) => {
    if (write.current) return
    read.current?.abort()
    const controller = new AbortController()
    write.current = controller
    setBusy(true)
    setError('')
    try {
      const result = await request<T>(endpoint, data, controller.signal, user.id)
      if (!controller.signal.aborted) success?.(result)
    } catch (e) {
      if (controller.signal.aborted) return
      setError(messageFor(e))
      if (e instanceof ApiError && (e.status === 403 || e.status === 404)) setSelection(undefined)
      if (e instanceof ApiError && e.status === 401) reload()
    } finally {
      if (!controller.signal.aborted) {
        write.current = undefined
        setBusy(false)
        retry()
      }
    }
  }

  if (!org && !['/personal','/guest','/create','/join'].includes(path)) return <Navigate to="/personal" replace/>
  const join = path === '/join'
  function connect(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const body = join ? { code: String(data.get('code')).trim() }
      : { name: data.get('name'), slug: String(data.get('slug')).trim().toLowerCase() }
    void submit<Company>(join ? '/invitations/accept' : '/organizations', body,
      company => navigate('/org/' + company.id, {replace:true}))
  }

  return <main className="workspace">
    <div className="rail">
      <Landscape/>
      <nav aria-label="Workspaces">
        <NavLink to="/personal"><span className="monogram">{(user.full_name || user.email)[0]}</span>Personal</NavLink>
        <NavLink to="/guest"><span className="monogram" aria-hidden="true">✧</span>Public AI</NavLink>
        <h2 className="eyebrow">Organizations</h2>
        {selection?.companies.map(c => <NavLink key={c.id} to={'/org/' + c.id}>
          <span className="monogram">{c.name[0]}</span><span>{c.name}<small>/{c.slug}</small></span>
          <small className="role">{c.role}</small>
        </NavLink>)}
        <div className="workspace-links">
          <NavLink to="/create">Create company</NavLink>
          <NavLink to="/join">Join with code</NavLink>
        </div>
      </nav>
      <div className="account"><span>{user.email}</span>
        <button disabled={busy} onClick={async () => {
          setBusy(true)
          try { await logout() } catch (e) { setError(messageFor(e)); setBusy(false) }
        }}>Sign out</button>
      </div>
    </div>
    <div className="desk">
      {error && <p role="alert">{error}</p>}
      {failure && <div role="alert">{failure} <button onClick={retry}>Try again</button>
        {org && <Link to="/personal">Return to personal</Link>}</div>}
      {path === '/personal' && <Personal user={user}/>}
      {path === '/personal' && <Chat path={path} account={user.id} refresh={busy}/>}
      {path === '/personal' && <Documents path={path} account={user.id} busy={busy} submit={submit}/>}
      {path === '/guest' && <Guest/>}
      {org && !failure && (selection?.company
        ? <Organization company={selection.company} team={selection.team} user={user} busy={busy} submit={submit}
            access={selection.access} report={selection.report} refresh={retry}/>
        : <p role="status">{!/^\/org\/[a-f0-9-]{36}$/.test(path) ? 'Workspace unavailable.' : 'Opening workspace…'}</p>)}
      {(join || path === '/create') && <section>
        <p className="eyebrow">Organizations</p>
        <h1>{join ? 'Join a company' : 'Create a company'}</h1>
        <p className="lead">{join ? 'Use the private code your admin shared with you. Sign in with the invited email address.'
          : 'You’ll be the first admin. Invite teammates and manage their roles from this workspace.'}</p>
        <form onSubmit={connect}>
          {join ? <label>Invitation code<input name="code" required autoComplete="off" maxLength={128}/></label> : <>
            <label>Company name<input name="name" required maxLength={100} placeholder="NovaTech"/></label>
            <label>Company slug<input name="slug" required minLength={2} maxLength={60} pattern="[A-Za-z0-9]+(-[A-Za-z0-9]+)*" placeholder="nova-tech"/>
              <small>Use letters, numbers and single hyphens. This name must be unique.</small></label>
          </>}
          <button className="action" disabled={busy}>{join ? 'Join company' : 'Create workspace'} <Arrow/></button>
        </form>
      </section>}
    </div>
  </main>
}
