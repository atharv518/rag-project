import { useState, type FormEvent } from 'react'
import type { Profile } from '../services/api'
import type { Submit } from './Workspace'
import { Documents } from './Documents'
import { Chat } from './Chat'

type Role = 'admin' | 'manager' | 'employee'
export interface Company { id: string; name: string; slug: string; role: Role }
interface Member { id: string; email: string; role: Role }
interface Invitation extends Member { expires_at: string }
export interface Team { members: Member[]; invitations: Invitation[] }

function Roles() {
  return <>
    <option value="employee">Employee</option>
    <option value="manager">Manager</option>
    <option value="admin">Admin</option>
  </>
}

function InvitationCode({code}: {code: string}) {
  const [state, setState] = useState('Copy code')
  return <div className="notice" role="status">
    <strong>Share this code privately with the recipient.</strong>
    <p>It’s shown once and expires in 48 hours.</p>
    <code>{code}</code>
    <button type="button" onClick={async () => {
      try { await navigator.clipboard.writeText(code); setState('Copied') }
      catch { setState('Select the code above to copy it manually') }
    }}>{state}</button>
  </div>
}

function Administration({team, user, path, busy, submit}: {
  team: Team; user: Profile; path: string; busy: boolean; submit: Submit
}) {
  const [issued, setIssued] = useState<Invitation & {code:string}>()
  function invite(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const data = new FormData(form)
    void submit<Invitation & {code:string}>(path + '/invitations',
      {email: data.get('email'), role: data.get('role')}, result => {
        setIssued(result)
        form.reset()
      })
  }
  const single = team.members.filter(m => m.role === 'admin').length === 1
  return <>
    <h2>Invite a teammate</h2>
    <form className="invite" onSubmit={invite}>
      <label>Email address<input name="email" type="email" placeholder="teammate@example.com" required maxLength={254}/></label>
      <label>Role<select name="role" defaultValue="employee"><Roles/></select></label>
      <button className="action" disabled={busy}>Create code</button>
    </form>
    {issued && team.invitations.some(i => i.id === issued.id) && <InvitationCode key={issued.id} code={issued.code}/>}
    {!!team.invitations.length && <>
      <h2>Pending invitations</h2>
      {team.invitations.map(i => <div className="person" key={i.id}>
        <span>{i.email}<small>{i.role} · Expires {new Date(i.expires_at).toLocaleString()}</small></span>
        <button className="danger" disabled={busy} onClick={() => {
          if (window.confirm('Revoke the invitation for ' + i.email + '?'))
            void submit(path + '/invitations/' + i.id + '/revoke', {})
        }}>Revoke</button>
      </div>)}
    </>}
    <h2>Members ({team.members.length})</h2>
    {team.members.map(m => {
      const locked = single && m.role === 'admin'
      const endpoint = path + '/members/' + m.id
      return <div className="person" key={m.id}>
        <span>{m.email}{user.id === m.id && ' (you)'}{locked && <small>Promote a second admin before changing this role.</small>}</span>
        <select aria-label={'Role for ' + m.email} disabled={locked || busy} value={m.role}
          onChange={e => {
            const role = e.target.value
            if (window.confirm('Change ' + m.email + ' to ' + role + '?'))
              void submit(endpoint + '/role', { role })
          }}><Roles/></select>
        <button className="danger" disabled={locked || busy} onClick={() => {
          if (window.confirm('Remove ' + m.email + ' from this company?'))
            void submit(endpoint + '/remove', {})
        }}>Remove</button>
      </div>
    })}
  </>
}

export function Organization({company, team, user, busy, submit}: {
  company: Company; team?: Team; user: Profile; busy: boolean; submit: Submit
}) {
  return <section className="company">
    <p className="eyebrow">Organization · /{company.slug}</p>
    <h1>{company.name}</h1>
    <div className="company-info">
      <span className="badge">{company.role}</span>
      <span>Company ID <code>{company.id}</code></span>
    </div>
    <Chat key={'chat-' + company.role} path={'/org/' + company.id} account={user.id} refresh={busy}/>
    <Documents key={company.role} role={company.role} path={'/org/' + company.id}
      account={user.id} busy={busy} submit={submit}/>
    {company.role === 'admin' && team ?
      <Administration team={team} user={user} path={'/org/' + company.id} busy={busy} submit={submit}/>
      : <p className="detail">You’re a member of {company.name}. Contact an admin for invitations or role changes.</p>}
  </section>
}
