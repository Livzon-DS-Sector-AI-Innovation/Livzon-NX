/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { HazardLedger, emptyHazardFilters, rowMatches, type HazardRow } from './HazardLedger'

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
})
