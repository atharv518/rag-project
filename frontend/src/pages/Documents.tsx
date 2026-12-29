import { useEffect, useState, type FormEvent } from 'react'
import { messageFor, request, Upload } from '../services/api'
import type { Submit } from './Workspace'
import type { Team, Access } from './Organization'

interface Publication {
  version: number
  active: boolean
  effective_date: string | null
  indexed_at: string | null
}

interface DocumentInfo extends Publication {
  id: string
  name: string
  connector: string | null
  origin: string | null
  audience: string
  recipient_id: string | null
  chunks: number
  status: string
  replacement: string | null
  replacement_name: string | null
  failure: string | null
}

const audienceNames: Record<string,string> = { personal: 'Only you', members: 'All members', admins: 'Admins only', grant:'Individual grant + admins' }
const failures: Record<string, string> = {
  NO_EXTRACTABLE_TEXT: 'No text found. Choose a file with selectable text.',
  PRIVACY_POLICY_VIOLATION: 'The embedding provider lacks approval for this file.',
  TOO_MANY_CHUNKS: 'Split this document into smaller files.',
  SOURCE_MISMATCH: 'The stored file has changed. Replace it to continue.',
}
const pending = (doc: DocumentInfo) => ['processing', 'pending'].includes(doc.replacement || doc.status)
type Connections = Record<string, {kind: string; url: string}>

function Dates({ item }: { item: Publication }) {
  return <small>{item.active ? 'Active' : 'Replaced'}
    {item.effective_date && ' · Effective ' + item.effective_date}
    {item.indexed_at && ' · Indexed ' + new Date(item.indexed_at).toLocaleString()}
    {!item.indexed_at && ' · Dates unavailable for this earlier version'}
  </small>
}

function Versions({ doc, account, url }: { doc: DocumentInfo; account: string; url: string }) {
  const [open, setOpen] = useState(false)
  const [versions, setVersions] = useState<Publication[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    request<Publication[]>(url + '/versions', undefined, controller.signal, account)
      .then(data => { if (!controller.signal.aborted) { setVersions(data); setError('') } })
      .catch(e => { if (!controller.signal.aborted) { setVersions([]); setError(messageFor(e)) } })
    return () => controller.abort()
  }, [account, open, url])
  return <>
    <Dates item={doc}/>
    {doc.version > 1 && <details onToggle={e => setOpen(e.currentTarget.open)}>
      <summary>Version history</summary>
      {error ? <small role="alert">{error}</small> : !versions.length ? <small>Loading…</small> :
        versions.map(v => <div key={v.version}>v{v.version}<Dates item={v}/></div>)}
    </details>}
  </>
}

export function Documents({ path, account, role, busy, submit, team, access }: {
  team?: Team; access?: Access
  path: string; account: string; role?: string; busy: boolean; submit: Submit
}) {
  const endpoint = path + '/documents'
  const canManage = path === '/personal' || role === 'admin'
  const departments = [...new Set((team ? team.members.map(m => m.department) : [access?.department]).filter(Boolean))]
  const canUpload = canManage || (role === 'manager' && (departments.length > 0 || access?.can_publish))
  const [items, setItems] = useState<DocumentInfo[]>([])
  const [connections, setConnections] = useState<Connections>({})
  const [notice, setNotice] = useState('')
  const options = <>
    {canManage && <option value="admins">Admins only</option>}
    {departments.map(d => <option key={d} value={'department:' + d}>Department · {d}</option>)}
    {(canManage || access?.can_publish) && <option value="members">All members</option>}
    {canManage && <>
      <option value="role:manager">Managers</option>
      <option value="role:employee">Employees</option>
      {team?.members.map(m => <option key={m.id} value={'grant:' + m.id}>Only {m.email} + admins</option>)}
    </>}
  </>
  const [edit, setEdit] = useState('')
  const [replace, setReplace] = useState('')
  const [error, setError] = useState('')
  const selected = items.find(item => item.id === replace)

  useEffect(() => {
    if (busy) return
    let timer: number
    let read: AbortController | undefined
    async function load() {
      window.clearTimeout(timer)
      read?.abort()
      if (document.hidden) return
      read = new AbortController()
      const { signal } = read
      let delay = 30000
      try {
        const [docs, approved] = await Promise.all([
          request<DocumentInfo[]>(endpoint, undefined, signal, account),
          role === 'admin' ? request<Connections>(path + '/connectors', undefined, signal, account) : {},
        ])
        if (signal.aborted) return
        setConnections(approved)
        setItems(docs)
        setError('')
        if (docs.some(pending)) delay = 1500
      } catch (e) {
        if (signal.aborted) return
        setItems([])
        setConnections({})
        setError(messageFor(e))
      }
      timer = window.setTimeout(load, delay)
    }
    void load()
    document.addEventListener('visibilitychange', load)
    return () => {
      document.removeEventListener('visibilitychange', load)
      window.clearTimeout(timer)
      read?.abort()
    }
  }, [account, busy, endpoint, path, role])

  function sync(key: string) {
    setNotice('')
    void submit<{status: string}>(path + '/connectors/' + key + '/sync', {}, result => {
      if (result.status === 'removed') setNotice(key + ' is unavailable. Its index has been removed.')
      if (result.status === 'unchanged') setNotice(key + ' is up to date.')
    })
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const file = fields.get('file')
    if (!(file instanceof File) || (replace && !selected)) return
    const audience = fields.get('audience')?.toString()
    const target = selected ? endpoint + '/' + selected.id + '/replace' : endpoint
    void submit(target, new Upload(file, audience, fields.get('effective')?.toString()), () => {
      form.reset()
      setReplace('')
    })
  }

  return <section className={role ? 'documents company' : 'documents'} aria-label="Documents">
    <h2>Documents</h2>
    {canUpload && <form key={replace} onSubmit={upload}>
      <label>{selected ? 'Replace ' + selected.name : 'Upload a document'}
        <input type="file" name="file" required accept=".txt,.md,.pdf,.docx" disabled={busy}/>
        <small>PDF, DOCX, TXT or Markdown · Synthetic demo files only</small>
      </label>
      <label>Effective date (optional)
        <input type="date" name="effective" max={new Date().toISOString().slice(0,10)} disabled={busy}/>
        <small>Defaults to the publication date in UTC. Files become searchable once indexed.</small>
      </label>
      {role && !replace && <label>Who can read this file?
        <select name="audience" disabled={busy}>
          {options}
        </select>
        <small>Admins can read all company files. Keep private records in Personal.</small>
      </label>}
      <div className="document-actions">
        <button className="action" disabled={busy || (!!replace && !selected)}>
          {replace ? 'Upload replacement' : 'Upload'}
        </button>
        {replace && <button type="button" disabled={busy} onClick={() => setReplace('')}>Cancel</button>}
      </div>
    </form>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {role === 'admin' && Object.entries(connections).map(([key, source]) =>
      !items.some(doc => doc.connector === key) && <div className="document-row" key={key}>
        <div><strong>{key}</strong><small>{source.kind} · {source.url}</small>
          <small>New connections start as admins only.</small></div>
        <button disabled={busy} onClick={() => sync(key)}>Connect</button>
      </div>)}
    <div aria-live="polite">
      {!canManage && !items.length && !error && <p>No documents shared yet.</p>}
      {items.map(doc => {
        const url = endpoint + '/' + doc.id
        return <div className="document-row" key={doc.id}>
          <div><strong>{doc.name}</strong>
            <small>{doc.audience === 'grant' && team
              ? (team.members.find(m => m.id === doc.recipient_id)?.email || 'Removed member') + ' + admins'
              : audienceNames[doc.audience] || doc.audience.replace(':', ' · ') + ' + admins'} · v{doc.version} · {doc.status}
              {doc.status === 'indexed' && ' · ' + doc.chunks + (doc.chunks === 1 ? ' passage' : ' passages')}
            </small>
            {doc.origin && <small>Source · {doc.origin}</small>}
            {doc.active && <Versions key={doc.version} doc={doc} url={url} account={account}/>}
            {doc.replacement && <small>Replacement {doc.replacement_name} · {doc.replacement}</small>}
            {doc.failure && <small>{failures[doc.failure] || 'Indexing failed.'}
              {doc.active && ' The active version is still searchable.'}</small>}
          </div>
          {canManage && <div className="document-actions">
            {team && <button disabled={busy} onClick={() => setEdit(edit === doc.id ? '' : doc.id)}>
              {edit === doc.id ? 'Cancel' : 'Change audience'}
            </button>}
            {doc.connector && <button disabled={busy || pending(doc)} onClick={() => sync(doc.connector!)}>
              {connections[doc.connector] ? 'Sync source' : 'Remove unapproved source'}
            </button>}
            {!doc.connector && doc.status === 'indexed' && !doc.replacement && <button disabled={busy}
              onClick={() => void submit(url + '/reindex', {})}>Re-index</button>}
            {!doc.connector && doc.failure && <button disabled={busy} onClick={() => void submit(url + '/retry', {})}>Retry</button>}
            {!doc.connector && !pending(doc) && <button disabled={busy} onClick={() => {
              setReplace(doc.id)
              document.querySelector('.documents h2')?.scrollIntoView({ block: 'center' })
            }}>Replace</button>}
            <button className="danger" disabled={busy} onClick={() => {
              if (window.confirm('Delete ' + doc.name + ' and all its indexed passages?'))
                void submit(url + '/delete', {}, () => { if (replace === doc.id) setReplace('') })
            }}>Delete</button>
          </div>}
          {team && edit === doc.id && <form onSubmit={e => {
            e.preventDefault()
            const audience = new FormData(e.currentTarget).get('audience')
            if (window.confirm('Apply this audience to ' + doc.name + ' and its citations?'))
              void submit(url + '/audience', {audience}, () => setEdit(''))
          }}>
            <label>New audience<select name="audience" required defaultValue="">
              <option value="" disabled>Choose audience</option>{options}
            </select></label>
            <button disabled={busy}>Save audience</button>
          </form>}
        </div>
      })}
    </div>
  </section>
}
