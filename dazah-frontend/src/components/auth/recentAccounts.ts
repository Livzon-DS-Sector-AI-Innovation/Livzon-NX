import { useSyncExternalStore } from 'react'

const KEY = 'dazah.feishu.accounts.v1'
const PENDING = 'dazah.feishu.expectedAccount'
const LIMIT = 5

export type RecentAccount = { id: string; name: string }

function read() {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}

function parse(raw: string | null) {
  const accounts: RecentAccount[] = []
  if (!raw) return accounts
  try {
    const values: unknown = JSON.parse(raw)
    if (!Array.isArray(values)) return accounts
    for (const value of values) {
      if (!value || typeof value !== 'object' || !('id' in value) || !('name' in value)) continue
      const { id, name } = value
      if (
        typeof id !== 'string' ||
        !id.trim() ||
        id.length > 128 ||
        typeof name !== 'string' ||
        !name.trim() ||
        name.length > 128 ||
        accounts.some((account) => account.id === id)
      )
        continue
      accounts.push({ id, name })
      if (accounts.length === LIMIT) break
    }
  } catch {
    // An unreadable history must never prevent a new login.
  }
  return accounts
}

function subscribe(refresh: () => void) {
  window.addEventListener('storage', refresh)
  window.addEventListener(KEY, refresh)
  return () => {
    window.removeEventListener('storage', refresh)
    window.removeEventListener(KEY, refresh)
  }
}

export function useRecentAccounts() {
  return parse(useSyncExternalStore(subscribe, read, () => null))
}

function save(accounts: RecentAccount[]) {
  try {
    if (accounts.length) localStorage.setItem(KEY, JSON.stringify(accounts.slice(0, LIMIT)))
    else localStorage.removeItem(KEY)
    window.dispatchEvent(new Event(KEY))
    return true
  } catch {
    return false
  }
}

export function rememberAccount(id: string, name: string) {
  if (!id || !name) return
  save([{ id, name }, ...parse(read()).filter((account) => account.id !== id)])
}

export function forgetAccount(id: string) {
  return save(parse(read()).filter((account) => account.id !== id))
}

// Only needed when a blocked popup forces a full-page OAuth round trip.
export function expectRedirectAccount(id?: string) {
  try {
    if (id) sessionStorage.setItem(PENDING, id)
    else sessionStorage.removeItem(PENDING)
    return true
  } catch {
    return false
  }
}

export function takeRedirectAccount() {
  try {
    const id = sessionStorage.getItem(PENDING)
    sessionStorage.removeItem(PENDING)
    return id || undefined
  } catch {
    return undefined
  }
}
