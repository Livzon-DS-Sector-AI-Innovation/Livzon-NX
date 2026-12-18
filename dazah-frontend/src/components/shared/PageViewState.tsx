'use client'

import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { usePathname, useSearchParams } from 'next/navigation'
import dayjs, { type Dayjs } from 'dayjs'
import { useAuthStore } from '@/stores/auth'

type Codec<T> = {
  read: (raw: string) => T | undefined
  write: (value: T) => string | undefined
}

function integer(min: number, max: number): Codec<number> {
  return {
    read: raw => /^\d+$/.test(raw) && Number(raw) >= min && Number(raw) <= max ? Number(raw) : undefined,
    write: String,
  }
}

function choice<const T extends string>(options: readonly T[]) {
  return { read: (raw: string) => options.find(option => option === raw), write: (value: string | undefined) => value }

}

function text(raw: string) {
  return raw.length <= 200 && !/[\r\n]/.test(raw) ? raw : undefined
}

function date(raw: string) {
  return /^\d{4}-\d\d-\d\d$/.test(raw) && dayjs(raw).format('YYYY-MM-DD') === raw ? raw : undefined
}

function month(raw: string) {
  return /^\d{4}-(0[1-9]|1[0-2])$/.test(raw) ? raw : undefined
}

function dates(raw: string): [Dayjs, Dayjs] | undefined {
  const [from, to, ...extra] = raw.split(',')
  if (!extra.length && date(from) && date(to) && from <= to) return [dayjs(from), dayjs(to)]
}

function list(max = 50): Codec<string[]> {
  return {
    read: raw => {
      const items = raw.split(',')
      return items.length <= max && items.every(item => text(item)) ? items : undefined
    },
    write: values => values.length ? values.join(',') : undefined,
  }
}

export const view = {
  integer, choice, list, dates,
  page: integer(1, 1000000),
  size: integer(1, 200),
  text: { read: text, write: (value: string | null | undefined) => value || undefined },
  flag: { read: (raw: string) => raw === '1', write: (value: boolean) => value ? '1' : undefined },
  date: { read: date, write: String },
  month: { read: month, write: String },
  calendar: {
    read: (raw: string) => month(raw) ? dayjs(raw + '-01') : undefined,
    write: (value: Dayjs) => value.format('YYYY-MM'),
  },
  range: {
    read: dates,
    write: (value: [Dayjs | null, Dayjs | null] | null | undefined) =>
      value?.[0] && value[1] ? value.map(d => d?.format('YYYY-MM-DD')).join(',') : undefined,
  },
}

function scope(path: string, params: URLSearchParams) {
  return path === '/equipment'
    ? [path, params.get('module'), params.get('workshop')].join('/')
    : path
}

// Only fields explicitly registered by the page are remembered. Never copy a whole
// incoming link (which may include a one-off action, an archive or a return address).
function pageFields(path: string, query: string, account: string, hydrated = true) {
  const params = new URLSearchParams(query)
  const route = scope(path, params)
  const storageKey = 'dazah.view.' + encodeURIComponent(account) + ':' + route
  const bare = [...params.keys()].every(key => path === '/equipment' && ['module', 'workshop'].includes(key))
  let saved = new URLSearchParams()
  if (bare && hydrated) {
    try { saved = new URLSearchParams(sessionStorage.getItem(storageKey) ?? '') } catch { /* 仅使用网址 */ }
  }
  const initial = bare ? saved : params
  const current = new URLSearchParams(initial)
  const changes = new Map<string, string | undefined>()
  const remember = new URLSearchParams(saved)
  let selfQuery = query
  function flush() {
    const url = new URL(window.location.href)
    if (scope(url.pathname, url.searchParams) !== route) return
    for (const [key, value] of changes) {
      if (value === undefined) url.searchParams.delete(key)
      else url.searchParams.set(key, value)
    }
    changes.clear()
    if (url.href !== window.location.href) {
      selfQuery = url.searchParams.toString()
      window.history.replaceState(null, '', url)
    }
    try {
      if (remember.size) sessionStorage.setItem(storageKey, remember.toString())
      else sessionStorage.removeItem(storageKey)
    } catch { /* 禁用存储时仍可用网址刷新 */ }
  }
  return {
    account,
    hasMemory: saved.size > 0,
    owns: (next: string) => next === selfQuery,
    get: (key: string) => current.get(key) ?? undefined,
    save(key: string, value: string | undefined, transient: boolean) {
      if (!hydrated) return
      if (value === undefined) current.delete(key)
      else current.set(key, value)
      if (transient || value === undefined) remember.delete(key)
      else remember.set(key, value)
      // Merge simultaneous filter changes and pagination resets into one history entry.
      if (!changes.size) queueMicrotask(flush)
      changes.set(key, value)
    },
  }
}

const Fields = createContext<ReturnType<typeof pageFields> | null>(null)

const subscribe = () => () => {}

function View({ path, query, account, children }: {
  path: string; query: string; account: string; children: ReactNode
}) {
  // Native history writes must not remount the page (an input may still have focus).
  // A new link to the same route, including a different batch, must be applied afresh.
  const hydrated = useSyncExternalStore(subscribe, () => true, () => false)
  const [current, setCurrent] = useState(() => ({
    query, fields: pageFields(path, query, account, hydrated), revision: 0, hydrated,
  }))
  if (!current.hydrated && hydrated) {
    const fields = pageFields(path, query, account)
    setCurrent({ query, fields, hydrated, revision: fields.hasMemory ? 1 : 0 })
  } else if (current.query !== query) {
    setCurrent(current.fields.owns(query) ? { ...current, query } :
      { query, fields: pageFields(path, query, account), revision: current.revision + 1, hydrated })
  }
  return <Fields.Provider key={current.revision} value={current.fields}>{children}</Fields.Provider>
}

export function PageViewState({ children, serverAccount }: { children: ReactNode; serverAccount?: string }) {
  const user = useAuthStore(state => state.user)
  const path = usePathname()
  const params = useSearchParams()
  // Equipment assets already have a server-authorized snapshot. Keep the same
  // subtree across hydration so a first click or keystroke cannot be discarded.
  const assets = path === '/equipment' && params.get('module') === 'assets'
  const account = user?.id ?? (assets ? serverAccount : undefined)
  if (!account) return null
  const route = scope(path, new URLSearchParams(params))
  return <View key={account + ':' + route} path={path} query={params.toString()} account={account}>{children}</View>
}

export function useViewFields() {
  return useContext(Fields)
}

export function useSaveField(key: string, value: string | undefined, transient = false) {
  const fields = useViewFields()
  useEffect(() => { fields?.save(key, value, transient) }, [fields, key, value, transient])
}

export function useViewState<T>(key: string, fallback: T, codec: Codec<NoInfer<T>>, transient = false) {
  const fields = useViewFields()
  const [value, setValue] = useState<T>(() => {
    const raw = fields?.get(key)
    if (raw === undefined) return fallback
    const decoded = codec.read(raw)
    return decoded === undefined ? fallback : decoded
  })
  useSaveField(key, codec.write(value), transient)
  return [value, setValue] as const
}
