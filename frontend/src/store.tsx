import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { api, clearSession, getStoredUser, setSession } from './api'
import type { User } from './types'

interface ToastItem {
  id: number
  kind: 'success' | 'error' | 'warn' | 'info'
  title: string
  message?: string
}

interface AppState {
  user: User | null
  login: (username: string, password: string) => Promise<User>
  loginAs: (account: { username: string; password: string }) => Promise<User>
  logout: () => void
  toasts: ToastItem[]
  toast: (kind: ToastItem['kind'], title: string, message?: string) => void
  dismissToast: (id: number) => void
  refreshUser: () => Promise<void>
}

const Ctx = createContext<AppState | null>(null)

let toastSeq = 1

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(() => getStoredUser())
  const [toasts, setToasts] = useState<ToastItem[]>([])

  const dismissToast = useCallback((id: number) => {
    setToasts((t) => t.filter((x) => x.id !== id))
  }, [])

  const toast = useCallback((kind: ToastItem['kind'], title: string, message?: string) => {
    const id = toastSeq++
    setToasts((t) => [...t, { id, kind, title, message }])
    window.setTimeout(() => dismissToast(id), 5200)
  }, [dismissToast])

  const login = useCallback(async (username: string, password: string) => {
    const { token, user: u } = await api.login(username, password)
    setSession(token, u)
    setUser(u)
    return u
  }, [])

  const loginAs = useCallback(async (account: { username: string; password: string }) => {
    return login(account.username, account.password)
  }, [login])

  const logout = useCallback(() => {
    clearSession()
    setUser(null)
  }, [])

  const refreshUser = useCallback(async () => {
    try {
      const { user: u } = await api.get<{ user: User }>('/api/auth/me')
      setUser(u)
      const token = localStorage.getItem('printshop_token')
      if (token) setSession(token, u)
    } catch {
      clearSession()
      setUser(null)
    }
  }, [])

  useEffect(() => {
    const onUnauth = () => setUser(null)
    window.addEventListener('printshop:unauthorized', onUnauth)
    return () => window.removeEventListener('printshop:unauthorized', onUnauth)
  }, [])

  const value = useMemo<AppState>(() => ({
    user, login, loginAs, logout, toasts, toast, dismissToast, refreshUser,
  }), [user, login, loginAs, logout, toasts, toast, dismissToast, refreshUser])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useApp(): AppState {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useApp must be used within AppProvider')
  return ctx
}
