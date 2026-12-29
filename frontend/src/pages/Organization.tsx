import { useState, type FormEvent } from 'react'
import type { Profile } from '../services/api'
import type { Submit } from './Workspace'
import { Documents } from './Documents'
import { Chat } from './Chat'
import { Dashboard, type Report } from './Dashboard'

type Role = 'admin' | 'manager' | 'employee'
export interface Company { id: string; name: string; slug: string; role: Role }
interface Permissions { department: string | null; can_publish: boolean; can_invite: boolean }
export interface Access extends Permissions { tasks: {topic:string}[] }
interface Member extends Permissions { id: string; email: string; role: Role }
interface Invitation extends Member { expires_at: string }
export interface Team { members: Member[]; invitations: Invitation[] }

function Roles() {
  return <>
    <option value="employee">Employee</option>
    <option value="manager">Manager</option>
    <option value="admin">Admin</option>
  </>
}

function InvitationCode({code, delivery}: {code: string; delivery:string}) {
  const [state, setState] = useState('Copy code')
  return <div className="notice" role="status">
    <strong>{delivery === 'sent' ? 'Invitation sent to the mail server.' :
      (delivery === 'manual' ? '' : 'Email was not sent. ') + 'Share this code privately with the recipient.'}</strong>
    <p>It’s shown once and expires in 48 hours.</p>
    <code>{code}</code>
    <button type="button" onClick={async () => {
      try { await navigator.clipboard.writeText(code); setState('Copied') }
      catch { setState('Select the code above to copy it manually') }
    }}>{state}</button>
  </div>
}

type Issued = Invitation & {code:string; delivery:string}

function Invitations({team, path, busy, submit}: {
  team?: Team; path: string; busy: boolean; submit: Submit
}) {
  const [issued, setIssued] = useState<Issued>()
  function invite(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const data = new FormData(form)
    void submit<Issued>(path + '/invitations',
      {email: data.get('email'), role: data.get('role'), deliver:data.has('deliver')}, result => {
        setIssued(result)
        form.reset()
      })
  }
  return <>
    <h2>Invite a teammate</h2>
    <form className="invite" onSubmit={invite}>
      <label>Email address<input name="email" type="email" placeholder="teammate@example.com" required maxLength={254}/></label>
      <label>Role<select name="role" defaultValue="employee">{team ? <Roles/> : <option value="employee">Employee</option>}</select></label>
      <button className="action" disabled={busy}>Create code</button>
      <label className="toggle"><input type="checkbox" name="deliver"/> Also send by email</label>
    </form>
    {issued && (!team || team.invitations.some(i => i.id === issued.id)) &&
      <InvitationCode key={issued.id} code={issued.code} delivery={issued.delivery}/>}
  </>
}

function Administration({team, user, path, busy, submit}: {
  team: Team; user: Profile; path: string; busy: boolean; submit: Submit
}) {
  const single = team.members.filter(m => m.role === 'admin').length === 1
  return <>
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
      return <div key={m.id}><div className="person">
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
      <details className="permissions">
        <summary>Access · {m.department || 'No department'}{m.can_invite && ' · Invite'}{m.can_publish && ' · Publish'}</summary>
        <form key={JSON.stringify(m)} onSubmit={e => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          void submit(endpoint + '/access', {department: String(data.get('department')).trim().toLowerCase() || null,
            can_invite:data.has('invite'), can_publish:data.has('publish')})
        }}>
          <label>Department<input name="department" defaultValue={m.department || ''} maxLength={48}
            pattern="[a-zA-Z0-9][a-zA-Z0-9\-]*" placeholder="e.g. operations"/></label>
          {m.role === 'manager' && <>
            <label className="toggle"><input type="checkbox" name="invite" defaultChecked={m.can_invite}/> Invite employees</label>
            <label className="toggle"><input type="checkbox" name="publish" defaultChecked={m.can_publish}/> Publish company-wide</label>
          </>}
          <button disabled={busy}>Save access</button>
        </form>
      </details></div>
    })}
  </>
}

export function Organization({company, team, user, busy, submit, access, report, refresh}: {
  access?: Access; report?: Report; refresh: () => void
  company: Company; team?: Team; user: Profile; busy: boolean; submit: Submit
}) {
  return <section className="company">
    <p className="eyebrow">Organization · /{company.slug}</p>
    <h1>{company.name}</h1>
    <div className="company-info">
      <span className="badge">{company.role}</span>
      <span>Company ID <code>{company.id}</code></span>
    </div>
    {access?.department && <small>Department · {access.department}</small>}
    {access?.tasks.map(task => <p className="notice" key={task.topic}>Your documentation update · {task.topic}</p>)}
    {report && <Dashboard report={report} company={company} team={team} submit={submit} busy={busy} refresh={refresh}/>}
    <small>Company reports count questions, feedback and common unanswered topics. They exclude chat text.</small>
    <Chat key={'chat-' + company.role} path={'/org/' + company.id} account={user.id} refresh={busy}/>
    <Documents key={company.role} role={company.role} path={'/org/' + company.id}
      account={user.id} busy={busy} submit={submit} team={team} access={access}/>
    {(team || access?.can_invite) && <Invitations team={team} path={'/org/' + company.id} busy={busy} submit={submit}/>}
    {company.role === 'admin' && team ?
      <Administration team={team} user={user} path={'/org/' + company.id} busy={busy} submit={submit}/>
      : <p className="detail">You’re a member of {company.name}. Contact an admin for invitations or role changes.</p>}
  </section>
}
