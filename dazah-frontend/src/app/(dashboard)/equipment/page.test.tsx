import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// next/navigation 的跳转信号：真实实现抛出内部错误终止渲染，这里用同样的方式中断
const navigation = vi.hoisted(() => ({
  redirect: vi.fn((url: string) => {
    throw new Error(`REDIRECT:${url}`)
  }),
  notFound: vi.fn(() => {
    throw new Error('NOT_FOUND')
  }),
  useRouter: () => ({ refresh: vi.fn() }),
}))
const auth = vi.hoisted(() => ({ getCurrentSession: vi.fn() }))
const registry = vi.hoisted(() => ({ readEnabledEquipmentWorkshops: vi.fn() }))

vi.mock('next/navigation', () => navigation)
vi.mock('@/lib/auth', () => auth)
vi.mock('@/lib/equipment-workshop-registry', () => registry)
vi.mock('@/components/equipment/EquipmentQueryFailure', () => ({
  EquipmentQueryFailure: ({ status }: { status: number }) => <div data-denied={status} />,
}))
// 三个功能模块的页面各自有测试；这里只关心入口页把哪个模块、哪个车间交给它们
vi.mock('./_modules/assets-view', () => ({
  default: ({ workshopCode }: { workshopCode: string }) => (
    <div data-testid="assets-view" data-workshop={workshopCode} />
  ),
}))
vi.mock('./_modules/inspection-view', () => ({
  default: ({ workshopCode, workshopLabel }: { workshopCode: string; workshopLabel: string }) => (
    <div data-testid="inspection-view" data-workshop={workshopCode} data-label={workshopLabel} />
  ),
}))
vi.mock('./_modules/repair-view', () => ({
  default: ({ workshopCode, workshopLabel }: { workshopCode: string; workshopLabel: string }) => (
    <div data-testid="repair-view" data-workshop={workshopCode} data-label={workshopLabel} />
  ),
}))
vi.mock('./_modules/summary-view', () => ({
  default: ({ workshops }: { workshops: { code: string }[] | null }) => (
    <div data-testid="summary-view" data-workshops={workshops?.map(({ code }) => code).join(',') ?? 'unavailable'} />
  ),
}))
vi.mock('@/components/equipment', () => ({
  WorkshopNavBlocks: ({ workshops, selectedCode }: { workshops: { code: string }[]; selectedCode?: string }) => (
    <nav data-testid="workshop-blocks" data-workshops={workshops.map(({ code }) => code).join(',')} data-selected={selectedCode} />
  ),
}))

import AssetsRedirect from './assets/page'
import EquipmentConsolePage from './page'
import InspectionRedirect from './inspection/page'
import InspectionWorkshopRedirect from './inspection/[workshop]/page'

const renderPage = async (searchParams: Record<string, string | undefined>) =>
  renderToStaticMarkup(
    await EquipmentConsolePage({ searchParams: Promise.resolve(searchParams) }),
  )

const redirectTarget = async (render: () => Promise<unknown>) => {
  try {
    await render()
  } catch (error) {
    return (error as Error).message
  }
  return 'NO_REDIRECT'
}

const grant = (pageKey: string) => ({
  id: 'u-1',
  role: 'user',
  page_permissions: [{ page_key: pageKey, module_code: 'equipment', permissions: ['access', 'query'] }],
})

beforeEach(() => {
  vi.clearAllMocks()
  auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { id: 'u-1', role: 'admin' } })
  registry.readEnabledEquipmentWorkshops.mockResolvedValue({
    status: 'ready',
    workshops: [
      { code: '101-1', name: '101一车间（已改名）', is_enabled: true },
      { code: '201-1', name: '201一车间', is_enabled: true },
      { code: '201-2-dr', name: '201二车间（DR）', is_enabled: true },
      { code: 'ab-12', name: '新增车间', is_enabled: true },
    ],
  })
})

describe('EquipmentConsolePage（设备工作台入口）', () => {
  it('resolves old MC links before applying the authorized workshop scope', async () => {
    const mc = '201-2-mc'
    registry.readEnabledEquipmentWorkshops.mockResolvedValue({
      status: 'ready',
      workshops: [{ code: mc, name: '201二车间（MC）', is_enabled: true }],
    })
    auth.getCurrentSession.mockResolvedValue({
      status: 'authenticated',
      user: { id: 'mc-user', role: 'user', page_permissions: [{
        page_key: 'equipment:assets', module_code: 'equipment', permissions: ['access', 'query'], visible_sections: [mc],
      }] },
    })
    const html = await renderPage({ module: 'assets', workshop: '201-2' })
    expect(html).toContain('data-testid="assets-view" data-workshop="201-2-mc"')
    expect(await renderPage({ module: 'assets', workshop: '201-2-dr' })).toContain('data-denied="403"')
  })

  it('renders the ledger and navigation from the same authorized workshop snapshot', async () => {
    const html = await renderPage({ workshop: '101-1', module: 'assets' })

    expect(html).toContain('data-testid="assets-view" data-workshop="101-1"')
    expect(html).toContain('data-workshops="101-1,201-1,201-2-dr,ab-12" data-selected="101-1"')
    expect(registry.readEnabledEquipmentWorkshops).toHaveBeenCalledOnce()
  })

  it('renders the inspection and repair modules with the workshop label', async () => {
    const inspection = await renderPage({ workshop: '101-1', module: 'inspection' })
    expect(inspection).toContain('data-testid="inspection-view" data-workshop="101-1" data-label="101一车间（已改名）"')

    const repair = await renderPage({ workshop: '201-2-dr', module: 'maintenance' })
    expect(repair).toContain('data-testid="repair-view"')
    expect(repair).toContain('data-label="201二车间（DR）"')
  })

  it('uses registered custom codes and only falls back to an enabled default for malformed query values', async () => {
    const custom = await renderPage({ workshop: 'ab-12', module: 'assets' })
    expect(custom).toContain('data-workshop="ab-12"')

    const fallback = await renderPage({ workshop: '../etc', module: 'assets' })
    expect(fallback).toContain('data-workshop="201-1"')

    const missing = await renderPage({ workshop: 'missing-1', module: 'assets' })
    expect(missing).toContain('该车间当前不可用，请选择其他车间。')
    expect(missing).not.toContain('data-testid="assets-view"')
  })

  it('filters the registry on the server and rejects an explicit unauthorized workshop', async () => {
    auth.getCurrentSession.mockResolvedValue({
      status: 'authenticated',
      user: { id: 'restricted-user', role: 'user', page_permissions: [{
        page_key: 'equipment:assets', module_code: 'equipment', permissions: ['access', 'query'], visible_sections: ['ab-12'],
      }] },
    })
    expect(await renderPage({ module: 'assets', workshop: '101-1' })).toContain('data-denied="403"')
    expect(registry.readEnabledEquipmentWorkshops).not.toHaveBeenCalled()
    const html = await renderPage({ module: 'assets' })
    expect(html).toContain('data-workshops="ab-12" data-selected="ab-12"')
    expect(html).toContain('data-testid="assets-view" data-workshop="ab-12"')
  })

  it('denies the summary when its grant explicitly allows no workshops', async () => {
    auth.getCurrentSession.mockResolvedValue({
      status: 'authenticated',
      user: { id: 'restricted-user', role: 'user', page_permissions: [{
        page_key: 'equipment:summary', module_code: 'equipment',
        permissions: ['access', 'query'], visible_sections: [],
      }] },
    })
    expect(await renderPage({ module: 'summary' })).toContain('data-denied="403"')
    expect(registry.readEnabledEquipmentWorkshops).not.toHaveBeenCalled()
  })

  it('distinguishes an empty registry from enabled workshops outside the page grant', async () => {
    auth.getCurrentSession.mockResolvedValue({
      status: 'authenticated',
      user: { id: 'restricted-user', role: 'user', page_permissions: [{
        page_key: 'equipment:assets', module_code: 'equipment',
        permissions: ['access', 'query'], visible_sections: ['201-3'],
      }] },
    })
    registry.readEnabledEquipmentWorkshops.mockResolvedValueOnce({ status: 'ready', workshops: [] })
    const empty = await renderPage({ module: 'assets', workshop: '201-3' })
    expect(empty).toContain('暂无启用车间。')
    expect(empty).not.toContain('data-testid="assets-view"')
    expect(await renderPage({ module: 'assets' })).toContain('data-denied="403"')
  })

  it('distinguishes an empty registry from a failed read and retains summary data during an outage', async () => {
    registry.readEnabledEquipmentWorkshops.mockResolvedValueOnce({ status: 'ready', workshops: [] })
    const empty = await renderPage({ workshop: '201-1', module: 'assets' })
    expect(empty).toContain('暂无启用车间。')
    expect(empty).not.toContain('data-testid="assets-view"')

    registry.readEnabledEquipmentWorkshops.mockResolvedValue({ status: 'unavailable' })
    const failed = await renderPage({ workshop: '201-1', module: 'assets' })
    expect(failed).toContain('重新加载车间')
    expect(failed).not.toContain('data-testid="assets-view"')
    expect(await renderPage({ module: 'summary' })).toContain('data-testid="summary-view" data-workshops="unavailable"')
  })

  it('redirects to the first module the user may enter when the module is missing or unknown', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: grant('equipment:assets') })

    expect(await redirectTarget(() => renderPage({ workshop: '101-1' })))
      .toBe('REDIRECT:/equipment?module=assets&workshop=101-1')
    expect(await redirectTarget(() => renderPage({ workshop: '101-1', module: 'personnel' })))
      .toBe('REDIRECT:/equipment?module=assets&workshop=101-1')
  })

  it('lands on the summary first for administrators and visitors without any grant', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { id: 'u-1', role: 'admin', page_permissions: [] } })
    expect(await redirectTarget(() => renderPage({ workshop: '203' })))
      .toBe('REDIRECT:/equipment?module=summary&workshop=203')

    auth.getCurrentSession.mockResolvedValue({ status: 'anonymous', user: null })
    expect(await redirectTarget(() => renderPage({}))).toBe('REDIRECT:/equipment?module=summary')
  })

  it('requires the summary grant for the summary and otherwise selects the first permitted module', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: grant('equipment:maintenance') })
    expect(await redirectTarget(() => renderPage({}))).toBe('REDIRECT:/equipment?module=maintenance')

    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: grant('equipment:inspection') })
    expect(await redirectTarget(() => renderPage({}))).toBe('REDIRECT:/equipment?module=inspection')
  })

  it('opens the summary by default for a user with only the summary grant', async () => {
    auth.getCurrentSession.mockResolvedValue({
      status: 'authenticated', user: grant('equipment:summary'),
    })
    expect(await redirectTarget(() => renderPage({}))).toBe('REDIRECT:/equipment?module=summary')
  })
})

describe('旧设备路径收敛到工作台对应模块', () => {
  it('redirects /equipment/inspection to the inspection module and keeps the workshop', async () => {
    expect(await redirectTarget(() => InspectionRedirect({ searchParams: Promise.resolve({ workshop: '101-1' }) })))
      .toBe('REDIRECT:/equipment?module=inspection&workshop=101-1')
    expect(await redirectTarget(() => InspectionRedirect({ searchParams: Promise.resolve({}) })))
      .toBe('REDIRECT:/equipment?module=inspection')
  })

  it('rejects a malformed workshop segment in the old inspection path', async () => {
    expect(await redirectTarget(() => InspectionWorkshopRedirect({ params: Promise.resolve({ workshop: 'not a code' }) })))
      .toBe('NOT_FOUND')
    expect(await redirectTarget(() => InspectionWorkshopRedirect({ params: Promise.resolve({ workshop: '103' }) })))
      .toBe('REDIRECT:/equipment?workshop=103&module=inspection')
  })

  it('keeps legacy ledger links pointing at the ledger module', async () => {
    expect(await redirectTarget(() => AssetsRedirect({ searchParams: Promise.resolve({ workshop: '101-2' }) })))
      .toBe('REDIRECT:/equipment?workshop=101-2&module=assets')
    expect(await redirectTarget(() => AssetsRedirect({ searchParams: Promise.resolve({}) })))
      .toBe('REDIRECT:/equipment?module=assets')
  })
})
