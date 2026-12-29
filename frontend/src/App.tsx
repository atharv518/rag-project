import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Landscape } from './components/Landscape'
import { AuthProvider } from './features/auth/AuthProvider'
import { useAuth } from './features/auth/useAuth'
import { AccountForm } from './features/auth/AccountForm'
import { Guest } from './pages/Guest'
import { Workspace } from './pages/Workspace'

function Screens() {
  const { checking, user, error, reload } = useAuth()
  const { pathname } = useLocation()
  if (!checking && user) return <Workspace key={user.id + pathname} user={user} path={pathname}/>
  return <main>
    <Landscape/>
    <div className="content">
      {checking ? <p role="status">Checking your session…</p> :
        <Routes>
          <Route path="/login" element={<AccountForm key="login"/>}/>
          <Route path="/register" element={<AccountForm key="register" register/>}/>
          <Route path="/personal" element={error ? <section><h1>Workspace unavailable</h1><p role="alert">{error}</p>
            <button className="action" onClick={reload}>Try again</button></section> : <Navigate to="/login" replace/>}/>
          <Route path="/guest" element={<Guest/>}/>
          <Route path="*" element={<Navigate to={user ? '/personal' : '/login'} replace/>}/>
        </Routes>}
    </div>
  </main>
}

export default function App() {
  return <BrowserRouter><AuthProvider><Screens/></AuthProvider></BrowserRouter>
}
