import { Link } from 'react-router-dom'
import { Arrow } from '../components/Arrow'
import type { Profile } from '../services/api'

export function Personal({user}: {user: Profile}) {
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
  </section>
}
