import { createContext, useContext } from 'react'
import type { Profile } from '../../services/api'

interface Identity {
  user: Profile | null
  checking: boolean
  error: string
  reload: () => void
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

export const AuthContext = createContext<Identity | null>(null)

export function useAuth() {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('AuthProvider is required')
  return auth
}
