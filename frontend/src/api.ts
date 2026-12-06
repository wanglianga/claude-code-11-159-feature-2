// 轻量 fetch 封装：令牌注入、错误规范化、JSON 解析。
import type { ApiErrorBody, User } from './types'

const TOKEN_KEY = 'printshop_token'
const USER_KEY = 'printshop_user'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}
export function setSession(token: string, user: User) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}
export function getStoredUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? (JSON.parse(raw) as User) : null
  } catch {
    return null
  }
}
export function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

export class ApiError extends Error {
  code: string
  status: number
  extra: Record<string, unknown>
  constructor(status: number, body: ApiErrorBody | null) {
    super(body?.error?.message || `请求失败（${status}）`)
    this.status = status
    this.code = body?.error?.code || 'UNKNOWN'
    this.extra = body?.error ?? {}
  }
}

async function request<T>(method: string, path: string, body?: unknown, isForm = false): Promise<T> {
  const token = getToken()
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload: BodyInit | undefined
  if (isForm) {
    payload = body as FormData
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(path, { method, headers, body: payload })
  if (res.status === 401 && path !== '/api/auth/login') {
    clearSession()
    window.dispatchEvent(new CustomEvent('printshop:unauthorized'))
  }
  const text = await res.text()
  let json: unknown = null
  if (text) {
    try {
      json = JSON.parse(text)
    } catch {
      json = null
    }
  }
  if (!res.ok) {
    throw new ApiError(res.status, json as ApiErrorBody | null)
  }
  return json as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown) => request<T>('POST', path, body),
  upload: <T>(path: string, form: FormData, idempotencyKey?: string) => {
    const token = getToken()
    const headers: Record<string, string> = {}
    if (token) headers.Authorization = `Bearer ${token}`
    if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey
    return fetch(path, { method: 'POST', headers, body: form }).then(async (res) => {
      const text = await res.text()
      let json: unknown = null
      try { json = JSON.parse(text) } catch { /* ignore */ }
      if (!res.ok) throw new ApiError(res.status, json as ApiErrorBody | null)
      return json as T
    })
  },
  login: (username: string, password: string) =>
    request<{ token: string; user: User }>('POST', '/api/auth/login', { username, password }),
}
