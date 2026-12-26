import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Landscape } from './components/Landscape'
import { AuthProvider, useAuth } from './features/auth/AuthProvider'
import { AccountForm } from './features/auth/AccountForm'
import { Guest } from './pages/Guest'
import { Personal } from './pages/Personal'

function Screens() {
  const { checking, user } = useAuth()
  return <main>
    <Landscape/>
    <div className="content">
      {checking ? <p role="status">Checking your session…</p> :
        <Routes>
          <Route path="/login" element={<AccountForm key="login"/>}/>
          <Route path="/register" element={<AccountForm key="register" register/>}/>
          <Route path="/personal" element={<Personal/>}/>
          <Route path="/guest" element={<Guest/>}/>
          <Route path="*" element={<Navigate to={user ? '/personal' : '/login'} replace/>}/>
        </Routes>}
    </div>
  </main>
}

export default function App() {
  return <BrowserRouter><AuthProvider><Screens/></AuthProvider></BrowserRouter>
}
