import { useEffect, useState, type FormEvent } from 'react'
import { messageFor, request, Upload } from '../services/api'
import type { Submit } from './Workspace'

interface DocumentInfo {
  id: string
  name: string
  version: number
  audience: 'personal' | 'members' | 'admins'
  chunks: number
  status: string
  replacement: string | null
  replacement_name: string | null
  failure: string | null
}

const audienceNames = { personal: 'Only you', members: 'All members', admins: 'Admins only' }
const failures: Record<string, string> = {
  NO_EXTRACTABLE_TEXT: 'No text found. Choose a file with selectable text.',
  PRIVACY_POLICY_VIOLATION: 'The embedding provider lacks approval for this file.',
  TOO_MANY_CHUNKS: 'Split this document into smaller files.',
  SOURCE_MISMATCH: 'The stored file has changed. Replace it to continue.',
}
const pending = (doc: DocumentInfo) => ['processing', 'pending'].includes(doc.replacement || doc.status)

export function Documents({ path, account, role, busy, submit }: {
  path: string; account: string; role?: string; busy: boolean; submit: Submit
}) {
  const endpoint = path + '/documents'
  const canManage = path === '/personal' || role === 'admin'
  const [items, setItems] = useState<DocumentInfo[]>([])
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
        const docs = await request<DocumentInfo[]>(endpoint, undefined, signal, account)
        if (signal.aborted) return
        setItems(docs)
        setError('')
        if (docs.some(pending)) delay = 1500
      } catch (e) {
        if (signal.aborted) return
        setItems([])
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
  }, [account, busy, endpoint])

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const file = fields.get('file')
    if (!(file instanceof File) || (replace && !selected)) return
    const audience = fields.get('audience')?.toString()
    const target = selected ? endpoint + '/' + selected.id + '/replace' : endpoint
    void submit(target, new Upload(file, audience), () => {
      form.reset()
      setReplace('')
    })
  }

  return <section className={role ? 'documents company' : 'documents'} aria-label="Documents">
    <h2>Documents</h2>
    {canManage && <form key={replace} onSubmit={upload}>
      <label>{selected ? 'Replace ' + selected.name : 'Upload a document'}
        <input type="file" name="file" required accept=".txt,.md,.pdf,.docx" disabled={busy}/>
        <small>PDF, DOCX, TXT or Markdown · Synthetic demo files only</small>
      </label>
      {role && !replace && <label>Who can read this file?
        <select name="audience" defaultValue="admins" disabled={busy}>
          <option value="admins">Admins only</option>
          <option value="members">All members</option>
        </select>
      </label>}
      <div className="document-actions">
        <button className="action" disabled={busy || (!!replace && !selected)}>
          {replace ? 'Upload replacement' : 'Upload'}
        </button>
        {replace && <button type="button" disabled={busy} onClick={() => setReplace('')}>Cancel</button>}
      </div>
    </form>}
    {error && <p role="alert">{error}</p>}
    <div aria-live="polite">
      {!canManage && !items.length && !error && <p>No documents shared yet.</p>}
      {items.map(doc => {
        const url = endpoint + '/' + doc.id
        return <div className="document-row" key={doc.id}>
          <div><strong>{doc.name}</strong>
            <small>{audienceNames[doc.audience]} · v{doc.version} · {doc.status}
              {doc.status === 'indexed' && ' · ' + doc.chunks + (doc.chunks === 1 ? ' passage' : ' passages')}
            </small>
            {doc.replacement && <small>Replacement {doc.replacement_name} · {doc.replacement}</small>}
            {doc.failure && <small>{failures[doc.failure] || 'Indexing failed. Retry or replace the file.'}</small>}
          </div>
          {canManage && <div className="document-actions">
            {doc.failure && <button disabled={busy} onClick={() => void submit(url + '/retry', {})}>Retry</button>}
            {!pending(doc) && <button disabled={busy} onClick={() => {
              setReplace(doc.id)
              document.querySelector('.documents h2')?.scrollIntoView({ block: 'center' })
            }}>Replace</button>}
            <button className="danger" disabled={busy} onClick={() => {
              if (window.confirm('Delete ' + doc.name + ' and all its indexed passages?'))
                void submit(url + '/delete', {}, () => { if (replace === doc.id) setReplace('') })
            }}>Delete</button>
          </div>}
        </div>
      })}
    </div>
  </section>
}
