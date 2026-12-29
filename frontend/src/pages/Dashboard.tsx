import type { Company, Team } from './Organization'
import type { Submit } from './Workspace'
import './dashboard.css'

type Group = {label:string; total:number; current:number|null; previous:number|null}
type Activity = {actor_id:string; action:string; target_id:string|null; outcome:string; created_at:string; role:string|null}
export type Report = {
  department:string|null; questions:number; current:number; unanswered:number
  gaps:Group[]; feedback:Group[]; activity?:Activity[]; assignments?:{topic:string; user_id:string}[]
}

function Metric({row}: {row:Group}) {
  return <span>{row.label.replace(/_/g, ' ')} · {row.total}
    <small>{row.current === null ? 'Weekly split hidden' : row.current + ' this week · ' + row.previous + ' previous week'}</small>
  </span>
}

export function Dashboard({report, team, company, submit, busy, refresh}: {
  report:Report; team?:Team; company:Company; submit:Submit; busy:boolean; refresh:()=>void
}) {
  const path = '/org/' + company.id
  const person = (id:string) => team?.members.find(m => m.id === id)?.email || id
  return <div className="overview">
    <div className="report-head"><strong>{team ? 'Company overview' : 'Team · ' + report.department}</strong>
      <button disabled={busy} onClick={refresh}>Refresh</button></div>
    <div className="metrics">
      {team && <div><b>{team.members.length}</b>Members</div>}
      <div><b>{report.questions}</b>Questions · 14 days</div>
      <div><b>{report.current}</b>Last 7 days</div>
      <div><b>{report.unanswered}</b>Unanswered · 14 days</div>
    </div>
    <details>
      <summary>Knowledge gaps and feedback</summary>
      <small>Last 14 days. Categories and weekly counts require three distinct people. Chat text and identities stay private.</small>
      <h3>Unanswered topics</h3>
      {!report.gaps.length && <small>No common gaps to display.</small>}
      {report.gaps.map(g => <div className="report-line" key={g.label}>
        <Metric row={g}/>
        {team && <select aria-label={'Assign ' + g.label} disabled={busy}
          value={report.assignments?.find(a => a.topic === g.label)?.user_id || ''}
          onChange={e => void submit(path + '/assignments', {topic:g.label, user_id:e.target.value || null})}>
          <option value="">Assign update…</option>
          {team.members.map(m => <option key={m.id} value={m.id}>{m.email}</option>)}
        </select>}
      </div>)}
      {report.assignments?.map(a => <div key={a.topic} className="report-line">
        <span>{a.topic} · {person(a.user_id)}</span>
        <button disabled={busy} onClick={() => void submit(path + '/assignments',{topic:a.topic,user_id:null})}>Close update</button>
      </div>)}
      <h3>Answer feedback</h3>
      {!report.feedback.length && <small>No common ratings to display.</small>}
      {report.feedback.map(g => <div className="report-line" key={g.label}><Metric row={g}/></div>)}
    </details>
    {team && <>
      <details><summary>Recent activity</summary>
        <div className="activity">{report.activity?.map((a,i) => <div className="report-line" key={i}>
          <span>{a.action} · {a.outcome}{a.role && ' · ' + a.role}
            <small>{person(a.actor_id)} · {new Date(a.created_at).toLocaleString()}</small>
            {a.target_id && <small>Target · {person(a.target_id)}</small>}
          </span>
        </div>)}</div>
      </details>
      <details><summary>Company settings</summary>
        <form onSubmit={e => {
          e.preventDefault()
          void submit(path + '/settings', {name:new FormData(e.currentTarget).get('companyName')})
        }}>
          <label>Company name<input name="companyName" defaultValue={company.name} required maxLength={100}/></label>
          <button disabled={busy}>Save name</button>
        </form>
      </details>
    </>}
  </div>
}
