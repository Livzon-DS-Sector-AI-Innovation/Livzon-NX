/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { WorkshopNavBlocks } from './WorkshopNavBlocks'

const navigation = vi.hoisted(() => ({ replace: vi.fn(), query: '' }))
vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  usePathname: () => '/equipment',
  useSearchParams: () => new URLSearchParams(navigation.query),
}))
vi.mock('next/link', () => ({
  default: ({ onNavigate, prefetch, scroll, ...props }: React.ComponentProps<typeof import('next/link').default>) => (
    <a {...props} href={String(props.href)} data-prefetch={String(prefetch)} data-scroll={String(scroll)} onClick={(event) => {
      event.preventDefault()
      onNavigate?.({ preventDefault: vi.fn() })
    }} />
  ),
}))

const storageKey = 'dazah.equipment.workshop-context'
const workshops = [
  { code: '201-1', name: '201一车间（已改名）', is_enabled: true },
  { code: 'new-1', name: '新增车间', is_enabled: true },
]
let root: Root
let host: HTMLDivElement

beforeEach(() => {
  vi.clearAllMocks()
  navigation.query = ''
  window.localStorage.removeItem(storageKey)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('renders the provided names and selects a workshop while preserving existing query fields', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  navigation.query = 'workshop=201-1&module=maintenance&tab=records'
  act(() => root.render(<WorkshopNavBlocks workshops={workshops} selectedCode="201-1" />))

  const current = host.querySelector<HTMLAnchorElement>('[data-testid="workshop-block:201-1"]')!
  expect(current.getAttribute('aria-current')).toBe('location')
  expect(current.getAttribute('title')).toBe('切换到 201一车间（已改名）')
  expect([...host.querySelectorAll('a')]).toHaveLength(2)

  const target = host.querySelector<HTMLAnchorElement>('[data-testid="workshop-block:new-1"]')!
  expect(target.getAttribute('href')).toBe('/equipment?workshop=new-1&module=maintenance&tab=records')
  expect(target.dataset.prefetch).toBe('false')
  expect(target.dataset.scroll).toBe('false')
  act(() => target.click())
  expect(window.localStorage.getItem(storageKey)).toBe('new-1')
  expect(fetchMock).not.toHaveBeenCalled()
})

it('rewrites a legacy MC URL and keeps its module and filters', () => {
  navigation.query = 'workshop=201-2&module=maintenance&tab=records'
  const mc = { code: '201-2-mc', name: '201二车间（MC）', is_enabled: true }
  act(() => root.render(<WorkshopNavBlocks workshops={[mc]} selectedCode={mc.code} />))
  expect(navigation.replace).toHaveBeenCalledWith('/equipment?workshop=201-2-mc&module=maintenance&tab=records', { scroll: false })
})

it('restores the legacy MC selection only when authorized', () => {
  navigation.query = 'module=inspection'
  window.localStorage.setItem(storageKey, '201-2')
  const mc = { code: '201-2-mc', name: '201二车间（MC）', is_enabled: true }
  act(() => root.render(<WorkshopNavBlocks workshops={workshops} selectedCode="201-1" restoreSelection />))
  expect(navigation.replace).not.toHaveBeenCalled()
  act(() => root.render(<WorkshopNavBlocks workshops={[...workshops, mc]} selectedCode="201-1" restoreSelection />))
  expect(navigation.replace).toHaveBeenCalledWith('/equipment?module=inspection&workshop=201-2-mc', { scroll: false })
  expect(window.localStorage.getItem(storageKey)).toBe('201-2-mc')
})

it('restores a newly registered workshop when the server snapshot authorizes it', () => {
  navigation.query = 'module=inspection'
  window.localStorage.setItem(storageKey, 'new-1')
  act(() => root.render(<WorkshopNavBlocks workshops={workshops} selectedCode="201-1" restoreSelection />))
  expect(navigation.replace).toHaveBeenCalledExactlyOnceWith('/equipment?module=inspection&workshop=new-1', { scroll: false })
})

it.each(['201-1', 'not-allowed'])('keeps the server selection when the saved code is %s', (saved) => {
  window.localStorage.setItem(storageKey, saved)
  act(() => root.render(<WorkshopNavBlocks workshops={workshops} selectedCode="201-1" restoreSelection />))
  expect(navigation.replace).not.toHaveBeenCalled()
})

it('preserves an explicit selection while the saved choice differs', () => {
  navigation.query = 'workshop=201-1&module=inspection'
  window.localStorage.setItem(storageKey, 'new-1')
  act(() => root.render(<WorkshopNavBlocks workshops={workshops} selectedCode="201-1" />))
  expect(navigation.replace).not.toHaveBeenCalled()
})
