/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { InspectionBoard } from './InspectionBoard'

vi.mock('@/components/shared/ThemedEChart', () => ({ default: () => <div>曲线</div> }))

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

function json(data: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(data), { status }))
}

function setDate(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
  input.dispatchEvent(new Event('change', { bubbles: true }))
}

it('shows the unsynced state', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tabs')) {
      return json({ data: [{ table_id: 'tblA', tab_name: '201二车间' }] })
    }
    return json({
      code: 422,
      message: '巡查台账尚未同步',
      detail: { error_code: 'ENVIRONMENT_INSPECTION_UNSYNCED' },
    }, 422)
  }))
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('巡查台账尚未同步')
})

it('shows the unbound state', async () => {
  vi.stubGlobal('fetch', vi.fn(() => json({
    code: 422,
    message: '尚未在环保设置中绑定巡查台账',
    detail: { error_code: 'ENVIRONMENT_INSPECTION_UNBOUND' },
  }, 422)))
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('设施巡查')
  expect(host.textContent).toContain('尚未在环保设置中绑定巡查台账')
})

it('draws a position curve and keeps the rule when explanation fails', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tabs')) {
      return json({ data: [{ table_id: 'tblA', tab_name: '201二车间' }] })
    }
    if (url.includes('/records')) {
      return json({
        data: {
          columns: ['日期', '原文', '汇报人 (人员 )'],
          rows: [{
            record_id: 'r1',
            values: {
              日期: '2026-11-05',
              原文: '喷淋异常',
              '汇报人 (人员 )': [{ name: '景文成', avatar_url: 'https://cdn.example/a.png' }],
            },
          }],
        },
      })
    }
    if (url.includes('/series')) {
      return json({
        data: {
          numeric: [
            { name: '喷淋pH实测', unit: '', points: [{ date: '2026-11-05', value: 7.2, outlier: true }] },
            { name: '一部喷淋塔已运行小时', unit: '', points: [{ date: '2026-11-05', value: 65 }] },
            { name: 'A塔时长min', unit: 'min', points: [{ date: '2026-11-05', value: 126 }] },
          ],
          status: [{ name: '尾气喷淋运行', points: [{ date: '2026-11-05', value: '异常', tone: 'abnormal' }] }],
        },
      })
    }
    if (url.includes('/notifications')) {
      return json({
        data: [{
          id: 'n1',
          workshop: '201二车间',
          notify_day: '2026-12-14',
          detail: '车间：201二车间\n日期：2026-12-14\n超出标准\n时间：2026-12-14\n项目：喷淋pH实测\n当前值：7.2\n判定：超出标准\n标准：10–14',
          investigation_text: '已核对喷淋',
          investigated_name: '张起智',
          investigated_at: '2026-12-14 18:10',
        }],
      })
    }
    return json({ data: {} })
  }))
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('喷淋pH实测')
  expect(host.textContent).toContain('1 个超出趋势')
  expect(host.textContent).toContain('曲线')
  expect(host.textContent).toContain('已调查：已核对喷淋')
  expect(host.textContent).toContain('超出标准 1 项')
  expect(host.textContent).toContain('历史记录长期保存')
  expect(host.textContent).toContain('调阅历史')
  const noticeButton = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('已调查：已核对喷淋'))
  await act(async () => { noticeButton?.click() })
  expect(document.body.textContent).toContain('异常详情')
  expect(document.body.textContent).toContain('当前值：7.2')
  expect(document.body.textContent).toContain('调查说明：张起智 · 已核对喷淋')
  const lookup = [...host.querySelectorAll('button')].find((node) => node.textContent === '调阅历史')
  await act(async () => { lookup?.click() })
  expect(document.body.textContent).toContain('调阅历史调查')
  const query = [...document.body.querySelectorAll('button')].find((node) => node.textContent === '查询')
  await act(async () => { query?.click() })
  await act(async () => { await Promise.resolve() })
  expect(document.body.textContent).toContain('调查说明：张起智 · 已核对喷淋')
  expect(host.textContent).toContain('景文成')
  expect(host.textContent).not.toContain('原文')
  expect(host.textContent).not.toContain('喷淋异常')
  expect(host.textContent).not.toContain('异常分析')
  expect(host.textContent).not.toContain('已运行小时')
  expect(host.textContent).not.toContain('时长')
  const card = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('喷淋pH实测'))
  await act(async () => { card?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  expect(document.body.textContent).toContain('2026-11-05 至 2026-11-05')
})

it('does not draw an empty chart for the thermal station', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tabs')) {
      return json({ data: [{ table_id: 'tblHot', tab_name: '热动站' }] })
    }
    if (url.includes('/series')) {
      return json({ data: { numeric: [], status: [{ name: 'A炉状态', points: [{ date: '2026-12-13', value: '运行正常', tone: 'normal' }] }] } })
    }
    if (url.includes('/records')) return json({ data: { columns: ['日期'], rows: [] } })
    if (url.includes('/notifications')) return json({ data: [] })
    return json({ data: { hits: [] } })
  }))
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('热动站没有数值列')
  expect(host.textContent).toContain('还没有发出的异常通知')
  expect(host.textContent).toContain('历史记录长期保存')
  expect(host.textContent).toContain('调阅历史')
  expect(host.textContent).not.toContain('曲线')
  expect(host.textContent).not.toContain('异常分析')
})

it('shows notice failures and rejects a reversed history range', async () => {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tabs')) {
      return json({ data: [{ table_id: 'tblA', tab_name: '201二车间' }] })
    }
    if (url.includes('/records')) return json({ data: { columns: ['日期'], rows: [] } })
    if (url.includes('/series')) return json({ data: { numeric: [], status: [] } })
    if (url.includes('/notifications')) {
      return json({ code: 502, message: '通知读取失败' }, 502)
    }
    return json({ data: {} })
  }))
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  expect(host.textContent).toContain('服务暂时不可用，请稍后重试')

  const lookup = [...host.querySelectorAll('button')].find((node) => node.textContent === '调阅历史')
  await act(async () => { lookup?.click() })
  const dates = [...document.body.querySelectorAll('input[type="date"]')] as HTMLInputElement[]
  const historyBegin = dates[dates.length - 2]
  const historyEnd = dates[dates.length - 1]
  await act(async () => {
    setDate(historyBegin, '2026-12-20')
    setDate(historyEnd, '2026-12-10')
  })
  const query = [...document.body.querySelectorAll('button')].find((node) => node.textContent === '查询')
  await act(async () => { query?.click() })
  expect(document.body.textContent).toContain('开始日期不能晚于结束日期')
})

it('keeps notice scrolling paused and reports a failed history lookup', async () => {
  const notices = [1, 2, 3, 4].map((index) => ({
    id: `n${index}`,
    workshop: '201二车间',
    notify_day: '2026-12-14',
    detail: `项目：喷淋${index}`,
    investigation_text: '',
    investigated_name: '',
    investigated_at: null,
  }))
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tabs')) {
      return json({ data: [{ table_id: 'tblA', tab_name: '201二车间' }] })
    }
    if (url.includes('/records')) return json({ data: { columns: ['日期'], rows: [] } })
    if (url.includes('/series')) return json({ data: { numeric: [], status: [] } })
    if (url.includes('/notifications') && url.includes('begin=2026-12-01')) {
      return json({ code: 502, message: '历史查询失败' }, 502)
    }
    if (url.includes('/notifications')) return json({ data: notices })
    return json({ data: {} })
  }))
  vi.useFakeTimers()
  await act(async () => { root.render(<InspectionBoard />) })
  await act(async () => { await Promise.resolve() })
  await act(async () => { await Promise.resolve() })
  const list = host.querySelector('[class*="noticeList"]') as HTMLDivElement
  const track = host.querySelector('[class*="noticeTrack"]') as HTMLDivElement
  await act(async () => { list.dispatchEvent(new MouseEvent('mouseover', { bubbles: true })) })
  await act(async () => { list.dispatchEvent(new WheelEvent('wheel', { bubbles: true, deltaY: 40 })) })
  expect(track.style.transform).toBe('translateY(-56px)')
  await act(async () => { list.dispatchEvent(new MouseEvent('mouseleave', { bubbles: true })) })
  const notice = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('待调查说明'))
  await act(async () => { notice?.click() })
  expect(document.body.textContent).toContain('待调查说明')
  const close = document.body.querySelector('.ant-modal-close') as HTMLButtonElement | null
  await act(async () => { close?.click() })
  const lookup = [...host.querySelectorAll('button')].find((node) => node.textContent === '调阅历史')
  await act(async () => { lookup?.click() })
  const dates = [...document.body.querySelectorAll('input[type="date"]')] as HTMLInputElement[]
  await act(async () => {
    setDate(dates[0], '2026-12-01')
    setDate(dates[dates.length - 2], '2026-12-01')
  })
  const query = [...document.body.querySelectorAll('button')].find((node) => node.textContent === '查询')
  await act(async () => { query?.click() })
  await act(async () => { await Promise.resolve() })
  expect(document.body.textContent).toContain('服务暂时不可用，请稍后重试')
  vi.useRealTimers()
})
