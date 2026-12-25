/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MonitoringBoard } from './MonitoringBoard'
import { MONITORING_REFRESH_MS } from './monitoringDashboard'

vi.mock('@/components/shared/ThemedEChart', () => ({ default: () => null }))

const stations = [
  {
    mn: '40164001201528',
    name: '热动站烟气检测数据',
    pollute_type_name: '废气',
    oper_state_name: '在运',
    is_online: true,
    latest_data_time: '2026-12-11 12:45:00',
  },
  {
    mn: '40164001201532',
    name: '污水总排口在线数据',
    pollute_type_name: '废水',
    oper_state_name: '在运',
    is_online: true,
    latest_data_time: '2026-12-11 12:45:00',
  },
  {
    mn: '61510002100979',
    name: 'RTO烟气在线数据',
    pollute_type_name: '废气',
    oper_state_name: '在运',
    is_online: false,
    latest_data_time: '2026-12-02 14:04:00',
  },
]

const readings = {
  is_online: true,
  columns: [{ code: 'a01014', name: '烟气湿度', unit: '%' }],
  rows: [{ data_time: '2026-12-11 12:45:00', values: { a01014: { value: 4.144, flag_label: '正常' } } }],
}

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

function jsonResponse(data: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify({ code: status, data }), { status }))
}

function setDate(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
  input.dispatchEvent(new Event('change', { bubbles: true }))
}

describe('MonitoringBoard', () => {
  it('shows station cards and corrected factor units', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('/notifications')) {
        return jsonResponse([{
          id: 'n1',
          factor_name: '烟气压力',
          factor_code: 'a01013',
          data_time: '2026-12-23 15:00',
          detail: '当前值：-0.12 kPa\n趋势值：-0.45 kPa\n标准：未设定',
          investigation_text: '已核对仪表',
          investigated_name: '张起智',
          investigated_at: '2026-12-23 16:10',
        }])
      }
      return jsonResponse(readings)
    })
    vi.stubGlobal('fetch', fetchMock)
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('热动站烟气检测数据')
    expect(host.textContent).toContain('已调查：已核对仪表')
    expect(host.textContent).toContain('当前值 -0.12 kPa')
    expect(host.textContent).toContain('趋势值 -0.45 kPa')
    expect(host.textContent).toContain('标准 未设定')
    const noticeButton = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('烟气压力'))
    await act(async () => { noticeButton?.click() })
    expect(document.body.textContent).toContain('异常详情')
    expect(document.body.textContent).toContain('当前值：-0.12 kPa')
    expect(document.body.textContent).toContain('调查说明：张起智 · 已核对仪表')
    expect(host.textContent).toContain('污水总排口在线数据')
    expect(host.textContent).toContain('烟气湿度')
    expect(host.textContent).toContain('%')
    expect(host.textContent).toContain('4.144')
    expect(host.textContent).toContain('历史趋势')
    const noticeAt = host.textContent?.indexOf('异常通知') ?? -1
    const dashboardAt = host.textContent?.indexOf('烟气湿度') ?? -1
    const historyAt = host.textContent?.indexOf('历史趋势') ?? -1
    expect(noticeAt).toBeGreaterThan(-1)
    expect(dashboardAt).toBeGreaterThan(noticeAt)
    expect(historyAt).toBeGreaterThan(dashboardAt)
  })

  it('splits emission figures from operating conditions and keeps the last offline reading', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('40164001201532')) {
        return jsonResponse({
          is_online: true,
          columns: [
            { code: 'w01018', name: '化学需氧量', unit: 'mg/L' },
            { code: 'w21003', name: '氨氮', unit: 'mg/L' },
            { code: 'w01001', name: 'pH', unit: '无量纲' },
            { code: 'w00000', name: '废水流量', unit: 'm³/h' },
          ],
          rows: [{
            data_time: '2026-12-11 13:42:00',
            values: {
              w01018: { value: 36.2, flag_label: '正常' },
              w21003: { value: 0.4772, flag_label: '正常' },
              w01001: { value: 6.671, flag_label: '正常' },
              w00000: { value: 48.7732, flag_label: '正常' },
            },
          }],
        })
      }
      if (url.includes('61510002100979')) {
        return jsonResponse({
          is_online: false,
          columns: [{ code: 'a00000', name: '废气流量', unit: 'm³/h' }],
          rows: [{
            data_time: '2026-12-02 14:04:00',
            values: { a00000: { value: 13.349, flag_label: '正常' } },
          }],
        })
      }
        return jsonResponse({
        is_online: true,
        columns: [
          { code: 'a21002', name: '氮氧化物', unit: 'mg/m³' },
          { code: 'ZSa21002', name: '氮氧化物折算', unit: 'mg/m³' },
          { code: 'a01012', name: '烟气温度', unit: '℃' },
        ],
        rows: [{
          data_time: '2026-12-11 13:42:00',
          values: {
            a21002: { value: 24.854, flag_label: '正常' },
            ZSa21002: { value: 83.783, flag_label: '正常' },
            a01012: { value: 86.1, flag_label: '正常' },
          },
        }],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    const text = host.textContent ?? ''
    expect(text.indexOf('排放指标')).toBeGreaterThan(-1)
    expect(text.indexOf('工况参数')).toBeGreaterThan(text.indexOf('排放指标'))
    expect(text).toContain('氮氧化物')
    expect(text).toContain('a21002')
    const rawOxides = [...host.querySelectorAll('article')].find((node) => node.textContent?.includes('a21002') && !node.textContent?.includes('折算'))
    const convertedOxides = [...host.querySelectorAll('article')].find((node) => node.textContent?.includes('氮氧化物折算'))
    expect(rawOxides?.textContent).not.toContain('标准')
    expect(convertedOxides?.textContent).toContain('标准 ≤200')
    expect(convertedOxides?.textContent).toContain('基准氧含量 9%')
    expect(text).toContain('mg/m³')
    expect(text).toContain('24.854')
    expect(text).toContain('正常')
    const emission = [...host.querySelectorAll('article')].find((node) => node.textContent?.includes('氮氧化物'))
    const condition = [...host.querySelectorAll('article')].find((node) => node.textContent?.includes('烟气温度'))
    expect(emission?.parentElement?.className).not.toBe(condition?.parentElement?.className)

    const wastewater = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('污水总排口'))
    await act(async () => { wastewater?.click() })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('水质指标')
    expect(host.textContent).toContain('36.2')
    expect(host.textContent).toContain('标准 ≤200')
    expect(host.textContent).toContain('标准 ≤25')
    expect(host.textContent).toContain('标准 6～9')
    expect(host.textContent).toContain('标准 ≤312.5')
    expect(host.textContent).toContain('日排放 7500 m³')
    expect(host.textContent).not.toContain('基准氧含量 9%')

    const rto = [...host.querySelectorAll('button')].find((node) => node.textContent?.includes('RTO'))
    await act(async () => { rto?.click() })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('离线，显示最后一条')
    expect(host.textContent).toContain('2026-12-02 14:04:00')
    expect(host.textContent).toContain('13.349')
    expect(host.textContent).not.toContain('标准 ≤312.5')
    expect(host.textContent).not.toContain('标准 ≤200')
    expect(host.textContent).not.toContain('基准氧含量 9%')
    expect(host.textContent).not.toContain('地图')
    expect(host.textContent).not.toContain('视频')
  })

  it('shows analysis text for an abnormal point on the trend', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('/monitoring/trend')) {
        return jsonResponse({
          points: [{
            time: '2026-12-11 15:00:00',
            factor: '氮氧化物',
            code: 'a21002',
            unit: 'mg/m³',
            value: 80,
            flag_label: '故障',
          }],
          findings: [{
            time: '2026-12-11 15:00:00',
            factor: '氮氧化物',
            code: 'a21002',
            condition: 'anomaly',
            label: '故障',
            text: '热动站的氮氧化物在2026-12-11 15:00:00标记为故障',
          }],
        })
      }
      return jsonResponse(readings)
    })
    vi.stubGlobal('fetch', fetchMock)
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('正负 6 倍标准差')
    expect(host.textContent).toContain('随数据增加重算')
    expect(host.textContent).toContain('热动站的氮氧化物在2026-12-11 15:00:00标记为故障')
  })

  it('replaces the open dashboard when a later reading arrives', async () => {
    vi.useFakeTimers()
    let humidity = 4.144
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('/trend')) return jsonResponse({ points: [], findings: [] })
      return jsonResponse({
        ...readings,
        rows: [{ data_time: '2026-12-11 12:45:00', values: { a01014: { value: humidity, flag_label: '正常' } } }],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(host.textContent).toContain('4.144')
    humidity = 9.5
    await act(async () => { await vi.advanceTimersByTimeAsync(MONITORING_REFRESH_MS) })
    expect(host.textContent).toContain('9.5')
    expect(host.textContent).not.toContain('4.144')
    vi.useRealTimers()
  })

  it('keeps many notices in a short list until one is opened', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('/notifications')) {
        return jsonResponse([
          {
            id: 'n1',
            factor_name: '烟气压力',
            factor_code: 'a01013',
            data_time: '2026-12-23 15:00',
            detail: '当前值：-0.12 kPa',
            investigation_text: '没问题',
            investigated_name: '张起智',
            investigated_at: '2026-12-23 16:35',
          },
          {
            id: 'n2',
            factor_name: '烟气温度',
            factor_code: 'a01012',
            data_time: '2026-12-23 14:00',
            detail: '当前值：80',
            investigation_text: '',
            investigated_name: '',
            investigated_at: null,
          },
          {
            id: 'n3',
            factor_name: '烟气湿度',
            factor_code: 'a01014',
            data_time: '2026-12-23 13:00',
            detail: '当前值：4',
            investigation_text: '',
            investigated_name: '',
            investigated_at: null,
          },
          {
            id: 'n4',
            factor_name: '氧含量',
            factor_code: 'a19001',
            data_time: '2026-12-23 12:00',
            detail: '当前值：8',
            investigation_text: '',
            investigated_name: '',
            investigated_at: null,
          },
        ])
      }
      return jsonResponse(readings)
    })
    vi.stubGlobal('fetch', fetchMock)
    vi.useFakeTimers()
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('异常通知 · 4')
    expect([...host.querySelectorAll('button')].filter((node) => node.textContent?.includes('待调查说明') || node.textContent?.includes('已调查')).length).toBe(4)
    const track = host.querySelector('[class*="noticeTrack"]') as HTMLDivElement
    const list = host.querySelector('[class*="noticeList"]') as HTMLDivElement
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(track.style.transform).toBe('translateY(-56px)')
    await act(async () => { list.dispatchEvent(new MouseEvent('mouseover', { bubbles: true })) })
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(track.style.transform).toBe('translateY(-56px)')
    vi.useRealTimers()
    expect(host.textContent).toContain('历史记录长期保存')
    const lookup = [...host.querySelectorAll('button')].find((node) => node.textContent === '调阅历史')
    await act(async () => { lookup?.click() })
    expect(document.body.textContent).toContain('调阅历史调查')
    const historyDates = [...document.body.querySelectorAll('input[type="date"]')]
    expect(historyDates.length).toBeGreaterThanOrEqual(4)
    const query = [...document.body.querySelectorAll('button')].find((node) => node.textContent === '查询')
    await act(async () => { query?.click() })
    await act(async () => { await Promise.resolve() })
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('history=true'))).toBe(true)
    expect(document.body.textContent).toContain('调查说明：张起智 · 没问题')
    expect(host.textContent).toContain('已调查：没问题')
    expect(host.textContent).toContain('待调查说明')
    expect(host.textContent).not.toContain('当前值：-0.12 kPa')
    expect(host.textContent).not.toContain('当前值：80')
  })

  it('shows a load failure separately from an empty result', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 502 })))
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('服务暂时不可用，请稍后重试')
    expect(host.textContent).toContain('加载失败')
    expect(host.textContent).not.toContain('该时间范围内没有数据')
  })

  it('keeps the station list when the latest reading fails', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      return Promise.resolve(new Response('', { status: 502 }))
    }))
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    expect(host.textContent).toContain('热动站烟气检测数据')
    expect(host.textContent).toContain('服务暂时不可用，请稍后重试')
  })

  it('rejects a reversed history range and reports a failed history lookup', async () => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/stations')) return jsonResponse(stations)
      if (url.includes('/notifications') && url.includes('begin=2026-12-01')) {
        return Promise.resolve(new Response(JSON.stringify({ code: 502, message: '历史查询失败' }), { status: 502 }))
      }
      if (url.includes('/notifications')) return jsonResponse([])
      return jsonResponse(readings)
    }))
    await act(async () => { root.render(<MonitoringBoard />) })
    await act(async () => { await Promise.resolve() })
    const dates = [...host.querySelectorAll('input[type="date"]')] as HTMLInputElement[]
    await act(async () => {
      setDate(dates[0], '2026-12-02')
      setDate(dates[1], '2026-12-03')
    })
    const lookup = [...host.querySelectorAll('button')].find((node) => node.textContent === '调阅历史')
    await act(async () => { lookup?.click() })
    const historyDates = [...document.body.querySelectorAll('input[type="date"]')] as HTMLInputElement[]
    await act(async () => {
      setDate(historyDates[historyDates.length - 2], '2026-12-20')
      setDate(historyDates[historyDates.length - 1], '2026-12-10')
    })
    const query = [...document.body.querySelectorAll('button')].find((node) => node.textContent === '查询')
    await act(async () => { query?.click() })
    expect(document.body.textContent).toContain('开始日期不能晚于结束日期')
    await act(async () => {
      setDate(historyDates[historyDates.length - 2], '2026-12-01')
      setDate(historyDates[historyDates.length - 1], '2026-12-02')
    })
    await act(async () => { query?.click() })
    await act(async () => { await Promise.resolve() })
    expect(document.body.textContent).toContain('服务暂时不可用，请稍后重试')
  })
})
