import { Link } from 'react-router-dom'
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
    <Link to="/guest">Open public preview</Link>
  </section>
}
