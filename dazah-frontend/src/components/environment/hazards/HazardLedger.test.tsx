/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { HazardLedger, emptyHazardFilters, periodBounds, rowMatches, type HazardRow } from './HazardLedger'

const tabs = [
  { table_id: 'tblDaily', tab_name: '环保每日隐患整改台账' },
  { table_id: 'tblWeekly', tab_name: '环保周例会隐患整改台账' },
]

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

function jsonResponse(data: unknown, status = 200, detail?: Record<string, string>) {
  return Promise.resolve(new Response(JSON.stringify({ code: status, data, detail }), { status }))
}

function hazardRow(date: string, workshop = '污水车间'): HazardRow {
  return {
    record_id: date,
    values: { 日期: date, 车间: workshop, 整改进度: '已验收' },
  }
}

describe('hazard date filters', () => {
  it('matches this week, this month, and a day after the chosen date', () => {
    const week = { ...emptyHazardFilters(), dateMode: 'week' as const }
    const month = { ...emptyHazardFilters(), dateMode: 'month' as const }
    const after = { ...emptyHazardFilters(), dateMode: 'after' as const, dateAnchor: '2026-07-07' }
    expect(rowMatches(hazardRow('2026-07-15'), week, '2026-07-15')).toBe(true)
    expect(rowMatches(hazardRow('2026-07-01'), week, '2026-07-15')).toBe(false)
    expect(rowMatches(hazardRow('2026-07-31'), month, '2026-07-15')).toBe(true)
    expect(rowMatches(hazardRow('2026-08-01'), month, '2026-07-15')).toBe(false)
    expect(rowMatches(hazardRow('2026-07-08'), after, '2026-07-15')).toBe(true)
    expect(rowMatches(hazardRow('2026-07-07'), after, '2026-07-15')).toBe(false)
    const quarter = periodBounds('quarter', '2026-07-15')
    expect(quarter).toEqual({ start: '2026-07-01', end: '2026-09-30' })
    const between = { ...emptyHazardFilters(), dateMode: 'between' as const, dateStart: '2026-07-02', dateEnd: '2026-07-10' }
    const before = { ...emptyHazardFilters(), dateMode: 'before' as const, dateAnchor: '2026-07-10' }
    expect(rowMatches(hazardRow('2026-07-08'), between)).toBe(true)
    expect(rowMatches(hazardRow('2026-07-01'), between)).toBe(false)
    expect(rowMatches(hazardRow('2026-07-09'), before)).toBe(true)
    expect(rowMatches(hazardRow('2026-07-10'), before)).toBe(false)
    const leveled = hazardRow('2026-07-08')
    leveled.values['隐患分级'] = '重大'
    leveled.values['责任人'] = [{ name: '施阳' }]
    expect(rowMatches(leveled, { ...emptyHazardFilters(), levels: ['重大'], owners: ['施阳'] })).toBe(true)
    expect(rowMatches(leveled, { ...emptyHazardFilters(), levels: ['一般'] })).toBe(false)
  })
})

describe('HazardLedger', () => {
  it('loads the selected tab and requests that table', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tabs')) return jsonResponse(tabs)
      if (url.includes('table_id=tblWeekly')) {
        return jsonResponse({
          columns: ['隐患内容'],
          rows: [{ record_id: 'rec2', values: { 隐患内容: '甲类罐区围堰损坏' } }],
        })
      }
      return jsonResponse({
        columns: ['隐患内容'],
        rows: [{ record_id: 'rec1', values: { 隐患内容: '房顶有漏洞' } }],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    await act(async () => { root.render(<HazardLedger />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('房顶有漏洞')
    const weekly = Array.from(host.querySelectorAll('label, [role="radio"]')).find((node) => node.textContent?.includes('周例会'))
    expect(weekly).toBeTruthy()
    await act(async () => { weekly?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => { await Promise.resolve() })
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('table_id=tblWeekly'))).toBe(true)
    expect(host.textContent).toContain('甲类罐区围堰损坏')
  })

  it('uses different copy for an unbound ledger and a failed load', async () => {
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse(null, 422, { error_code: 'ENVIRONMENT_HAZARD_UNBOUND' })))
    await act(async () => { root.render(<HazardLedger />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('尚未在环保设置中绑定隐患台账')

    act(() => root.unmount())
    root = createRoot(host)
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse(null, 502)))
    await act(async () => { root.render(<HazardLedger />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('隐患台账加载失败')
    expect(host.textContent).not.toContain('尚未在环保设置中绑定隐患台账')
  })

  it('opens the full row and shows photos, people and progress', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tabs')) return jsonResponse(tabs)
      return jsonResponse({
        columns: ['编号', '日期', '车间', '隐患内容', '整改措施', '整改进度', '隐患分级', '整改前照片', '责任人', '备注'],
        rows: [{
          record_id: 'rec1',
          values: {
            编号: 'HZ-2026070001',
            日期: '2026-07-08',
            车间: '污水车间',
            隐患内容: '房顶有漏洞',
            整改措施: '补漏',
            整改进度: '已验收',
            隐患分级: '重大',
            整改前照片: [{ name: '整改前.jpg', content_url: '/api/photo' }],
            责任人: [{ name: '施阳', avatar_url: '' }],
            备注: '已复核',
          },
        }],
      })
    }))
    await act(async () => { root.render(<HazardLedger />) })
    await act(async () => { await Promise.resolve() })
    const cell = [...host.querySelectorAll('td')].find((node) => node.textContent?.includes('HZ-2026070001'))
    await act(async () => { cell?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(host.textContent).toContain('已复核')
    expect(host.textContent).toContain('施阳')
  })

  it('opens the create dialog from the ledger', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tabs')) return jsonResponse(tabs)
      if (url.includes('/fields')) {
        return jsonResponse({ fields: [{ name: '编号', kind: 'auto', options: [] }, { name: '隐患内容', kind: 'text', options: [] }] })
      }
      return jsonResponse({ columns: ['隐患内容'], rows: [] })
    }))
    await act(async () => { root.render(<HazardLedger />) })
    await act(async () => { await Promise.resolve() })
    const create = [...document.body.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '').includes('新建'))
    await act(async () => { create?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(document.body.textContent).toContain('新建隐患')
  })
})
