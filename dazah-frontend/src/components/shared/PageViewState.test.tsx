/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import { PageViewState, useViewState, view } from './PageViewState'

vi.mock('next/navigation', () => ({
  usePathname: () => location.pathname,
  useSearchParams: () => new URLSearchParams(location.search),
}))

function Example() {
  const [name, set] = useViewState('product', 'FA', view.choice(['FA', 'DR', 'MC']))
  const [page, number] = useViewState('page', 1, view.page)
  return <button onClick={() => { set('MC'); number(3) }}>{name}/{page}</button>
}

const root = () => createRoot(document.createElement('div'))
let app = root()
const user = (id: string) => useAuthStore.getState().setUser({ id, name: '测试' })
async function load(path: string, id = 'a') {
  act(() => app.unmount())
  history.replaceState(null, '', path)
  const host = document.createElement('div')
  app = createRoot(host)
  await act(async () => {
    if (id) user(id)
    app.render(<PageViewState><Example /></PageViewState>)
  })
  return host
}
afterEach(() => {
  act(() => useAuthStore.getState().clearUser())
  sessionStorage.clear()
  vi.restoreAllMocks()
})

it('等待权限，刷新用本标签页网址，空入口按账号和页面独立恢复', async () => {
  const first = await load('/production?product=DR&page=-3#board', '')
  expect(first.textContent).toBe('')
  await act(async () => user('a'))
  expect(first.textContent).toBe('DR/1')
  await act(async () => first.querySelector('button')!.click())
  expect(location.hash).toBe('#board')
  expect(new URLSearchParams(location.search).get('product')).toBe('MC')
  expect((await load(location.href)).textContent).toBe('MC/3')
  expect((await load('/production/scheduling')).textContent).toBe('FA/1')
  expect((await load('/production')).textContent).toBe('MC/3')
  expect((await load('/production', 'b')).textContent).toBe('FA/1')
  expect((await load('/production?product=DR')).textContent).toBe('DR/1')
})

it('无效条件不进入查询，存储不可用时仍支持网址', async () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('disabled') })
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('disabled') })
  expect((await load('/production?product=XX&page=0')).textContent).toBe('FA/1')
  expect((await load('/production')).textContent).toBe('FA/1')
  expect((await load('/production?product=MC&page=4')).textContent).toBe('MC/4')
})

it('忽略畸形日期、倒序区间、异常分页和过多对比批次', () => {
  expect(view.date.read('2026-02-29')).toBeUndefined()
  expect(view.date.read('2028-02-29')).toBe('2028-02-29')
  expect(view.month.read('2026-13')).toBeUndefined()
  expect(view.month.read('2026-09')).toBe('2026-09')
  expect(view.calendar.write(view.calendar.read('2026-09')!)).toBe('2026-09')
  expect(view.dates('2026-01-08,2026-01-06')).toBeUndefined()
  expect(view.dates('2026-01-08,2026-01-10,2026-01-12')).toBeUndefined()
  expect(view.range.write(view.dates('2026-01-08,2026-01-09'))).toBe('2026-01-08,2026-01-09')
  expect(view.page.read('2e2')).toBeUndefined()
  expect(view.size.read('9999')).toBeUndefined()
  expect(view.list(3).read('A,B,C,D')).toBeUndefined()
  expect(view.list(3).read('A,B,C')).toEqual(['A', 'B', 'C'])
  expect(view.list().write([])).toBeUndefined()
  expect(view.text.read('a'.repeat(201))).toBeUndefined()
})
