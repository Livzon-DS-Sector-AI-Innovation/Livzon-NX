/* @vitest-environment happy-dom */

import { PageViewState } from '@/components/shared/PageViewState'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App as AntApp } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

const api = vi.hoisted(() => ({
  fetchInspectionFeishuRecords: vi.fn(),
  fetchInspectionFeishuDevices: vi.fn(),
  fetchInspectionFeishuSyncStatus: vi.fn(),
  fetchInspectionFeishuTodaySummary: vi.fn(),
  triggerInspectionFeishuSync: vi.fn(),
  fetchInspectionFeishuConfig: vi.fn(),
  updateInspectionFeishuConfig: vi.fn(),
  testInspectionFeishuConfig: vi.fn(),
}))

vi.mock('@/lib/api/inspection-feishu', () => api)
vi.mock('next/navigation', () => ({
  usePathname: () => location.pathname,
  useSearchParams: () => new URLSearchParams(location.search),
}))

import { FeishuInspectionPage } from './FeishuInspectionPage'

const todayRecord = {
  id: 'rec-1',
  source: 'today',
  record_date: '2026-10-10',
  equipment_name: '酸化罐 1',
  equipment_no: 'XT1-1-1-028',
  am_clean: '√',
  am_lubrication: '√',
  am_fastening: '√',
  am_sealing: '√',
  am_vibration: '√',
  am_sound: '√',
  am_surface: '√',
  pm_clean: '×',
  pm_lubrication: '√',
  pm_fastening: '√',
  pm_sealing: '√',
  pm_vibration: '√',
  pm_sound: '√',
  pm_surface: '√',
  anomaly_note: '下午清洁异常',
  process_status: null,
  has_abnormal: true,
  raw_fields: {
    填报人: [{ id: 'ou_test_reporter', name: '王巡检' }],
  },
}

// 多项异常行：徽章只直书前两项，其余收敛为「等 N 项」
const multiFailRecord = {
  ...todayRecord,
  id: 'rec-multi',
  equipment_name: '酸化罐 2',
  equipment_no: 'XT1-1-1-030',
  pm_clean: '×',
  pm_lubrication: '×',
  pm_sealing: '×',
  anomaly_note: null,
}

// 上午未填报行
const emptyAmRecord = {
  ...todayRecord,
  id: 'rec-empty-am',
  equipment_name: '酸化罐 3',
  equipment_no: 'XT1-1-1-032',
  am_clean: null,
  am_lubrication: null,
  am_fastening: null,
  am_sealing: null,
  am_vibration: null,
  am_sound: null,
  am_surface: null,
  pm_clean: null,
  pm_lubrication: null,
  pm_fastening: null,
  pm_sealing: null,
  pm_vibration: null,
  pm_sound: null,
  pm_surface: null,
  anomaly_note: null,
  has_abnormal: false,
}

const device = {
  record_id: 'dev-1',
  equipment_name: '酸化罐 1',
  equipment_no: 'XT1-1-1-028',
  model: 'PJ-3000L',
  location_name: '201二车间',
  in_ledger: true,
  today_status: 'abnormal',
  last_inspected_date: '2026-10-09',
}

function paged(items: unknown[]) {
  return { items, total: items.length, page: 1, page_size: 20 }
}

async function flush(ms = 80) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms))
  })
}

describe('FeishuInspectionPage', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    useAuthStore.getState().setUser({ id: 'equipment-admin', name: '设备管理员', role: 'admin' })
    api.fetchInspectionFeishuRecords.mockResolvedValue(
      paged([todayRecord, multiFailRecord, emptyAmRecord]),
    )
    api.fetchInspectionFeishuDevices.mockResolvedValue({
      date: '2026-10-10',
      items: [device],
    })
    api.fetchInspectionFeishuSyncStatus.mockResolvedValue({
      enabled: true,
      tables: [
        {
          table_key: 'today',
          total_rows: 48,
          last_run_at: '2026-10-10T08:00:00Z',
          last_status: 'success',
          last_message: null,
        },
        {
          table_key: 'history',
          total_rows: 50,
          last_run_at: '2026-10-10T08:00:00Z',
          last_status: 'failed',
          last_message: '飞书访问失败',
        },
      ],
    })
    api.fetchInspectionFeishuTodaySummary.mockResolvedValue({
      date: '2026-10-10',
      total_devices: 49,
      inspected: 46,
      abnormal: 2,
      am_inspected: 46,
      pm_inspected: 45,
    })
    api.triggerInspectionFeishuSync.mockResolvedValue({
      today: { synced: 2, total: 48 },
    })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    useAuthStore.getState().clearUser()
    container.remove()
    vi.clearAllMocks()
  })

  it('restores the inspection tab and submits only that workshop’s filters', async () => {
    const path = '/equipment?module=inspection&workshop=201-1&tab=history'
    history.replaceState(null, '', path + '&historyKeyword=A301&historyDates=2026-12-01,2026-12-05&historyAbnormal=1&historyPage=2')
    try {
      await act(async () => root.render(<PageViewState><AntApp>
        <FeishuInspectionPage workshopCode="201-1" workshopLabel="201一车间" />
      </AntApp></PageViewState>))
      expect(container.querySelector('.ant-tabs-tab-active')?.textContent).toContain('巡检记录')
      expect(container.querySelector<HTMLInputElement>('input[placeholder="搜索设备名称 / 编号"]')?.value).toBe('A301')
      expect(api.fetchInspectionFeishuRecords).toHaveBeenCalledWith(expect.objectContaining({
        workshop: '201-1', source: 'history', keyword: 'A301', page: 2,
        date_from: '2026-12-01', date_to: '2026-12-05', abnormal_only: true,
      }))
      expect(api.triggerInspectionFeishuSync).not.toHaveBeenCalled()
    } finally {
      history.replaceState(null, '', '/')
      sessionStorage.clear()
    }
  })

  function renderPage() {
    act(() => {
      root.render(
        <AntApp>
          <FeishuInspectionPage workshopCode="201-1" workshopLabel="201一车间" />
        </AntApp>,
      )
    })
    return flush()
  }

  function findButton(text: string) {
    const button = [...document.body.querySelectorAll('button')].find((b) =>
      b.textContent?.replace(/\s/g, '').includes(text.replace(/\s/g, '')),
    ) as HTMLButtonElement | undefined
    expect(button, `button not found: ${text}`).toBeTruthy()
    return button!
  }

  it('renders the sync bar, summary card and today table', async () => {
    await renderPage()
    const text = document.body.textContent || ''
    // 页面标题/副标题已由统一工作台的模块 Tab 取代，这里从同步条开始断言
    expect(text).toContain('巡检数据在飞书多维表格录入，平台按车间同步设置更新')
    expect(text).toContain('最近同步')
    expect(text).toContain('镜像 98 行')
    expect(text).toContain('查看原因')
    expect(text).toContain('今日进度（2026-10-10）')
    // 同步条在「今日进度」卡片右侧，不再独占标题下的一行
    const syncButton = findButton('飞书同步')
    const summaryCard = syncButton.closest('.ant-card')
    expect(summaryCard?.textContent).toContain('今日进度')
    // 填报人列从镜像原始字段（飞书人员字段）提取姓名展示
    expect(text).toContain('填报人')
    expect(text).toContain('王巡检')
    // 上午/下午 14 列收敛为状态徽章：全正常、单项异常直书、多项异常收敛「等 N 项」
    expect(text).toContain('✓ 7 项正常')
    expect(text).toContain('✗ 清洁')
    expect(text).toContain('✗ 清洁、润滑 等3项')
    expect(text).toContain('未填报')
    expect(text).toContain('46 / 49')
    expect(text).toContain('上午 46/49 · 下午 45/49')
    expect(text).toContain('含异常')
    expect(text).toContain('酸化罐 1')
    expect(text).toContain('XT1-1-1-028')
    expect(text).toContain('下午清洁异常')
    expect(api.fetchInspectionFeishuSyncStatus).toHaveBeenCalledWith('201-1')
    expect(api.fetchInspectionFeishuTodaySummary).toHaveBeenCalledWith('201-1')
    expect(api.fetchInspectionFeishuRecords).toHaveBeenCalledWith(
      expect.objectContaining({ workshop: '201-1', source: 'today' }),
    )
    // 今日巡检只展示当天记录（后端口径），不提供日期范围筛选
    expect(document.body.querySelector('.ant-picker-range')).toBeNull()
    // 同步说明跟随同步栏，位于「飞书同步 / 配置」按钮之后
    const syncCaption = [...document.body.querySelectorAll('p')].find((p) =>
      p.textContent?.includes('按车间同步设置更新'),
    )
    expect(syncCaption).toBeTruthy()
    expect(
      (syncCaption!.compareDocumentPosition(findButton('配置'))
        & Node.DOCUMENT_POSITION_PRECEDING),
    ).toBeTruthy()
  })

  it('allows a workshop operator to sync without changing Feishu settings', async () => {
    useAuthStore.getState().setUser({
      id: 'equipment-operator', name: '设备操作员', role: 'user',
      page_permissions: [{ page_key: 'equipment:inspection', module_code: 'equipment',
        permissions: ['access', 'query', 'operate'], sensitive_actions: ['sync_config'],
        visible_sections: ['201-1'], data_scope: { scope_type: 'not_applicable' }, source: 'user' }],
    })
    await renderPage()
    expect([...container.querySelectorAll('button')].some((button) => button.textContent === '配置')).toBe(false)
    await act(async () => findButton('飞书同步').click())
    expect(api.triggerInspectionFeishuSync).toHaveBeenCalledWith('201-1')
  })

  it('triggers a manual sync and refreshes the page data', async () => {
    await renderPage()
    await act(async () => {
      findButton('飞书同步').click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(api.triggerInspectionFeishuSync).toHaveBeenCalledWith('201-1')
    expect(document.body.textContent).toContain('飞书同步完成，本次更新 2 条')
  })

  it('shows the unconfigured state when the mirror is disabled', async () => {
    api.fetchInspectionFeishuSyncStatus.mockResolvedValue({
      enabled: false,
      tables: [],
    })
    await renderPage()
    expect(document.body.textContent).toContain('飞书镜像同步未配置')
  })

  it('switches to the history tab with the process status column', async () => {
    api.fetchInspectionFeishuRecords.mockResolvedValue(
      paged([{ ...todayRecord, source: 'history', process_status: '已拆分' }]),
    )
    await renderPage()
    const historyTab = [...document.body.querySelectorAll('.ant-tabs-tab')].find(
      (t) => t.textContent?.includes('巡检记录'),
    ) as HTMLElement | undefined
    expect(historyTab).toBeTruthy()
    await act(async () => {
      historyTab!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(api.fetchInspectionFeishuRecords).toHaveBeenLastCalledWith(
      expect.objectContaining({ workshop: '201-1', source: 'history' }),
    )
    const text = document.body.textContent || ''
    expect(text).toContain('处理状态')
    expect(text).toContain('已拆分')
    // 历史记录保留日期范围筛选
    expect(document.body.querySelector('.ant-picker-range')).not.toBeNull()
  })

  it('lists mirrored devices with ledger links and today status', async () => {
    await renderPage()
    const devicesTab = [...document.body.querySelectorAll('.ant-tabs-tab')].find(
      (t) => t.textContent?.includes('巡检设备'),
    ) as HTMLElement | undefined
    expect(devicesTab).toBeTruthy()
    await act(async () => {
      devicesTab!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      for (let i = 0; i < 20 && api.fetchInspectionFeishuDevices.mock.calls.length === 0; i += 1) {
        await new Promise((r) => setTimeout(r, 50))
      }
    })
    expect(api.fetchInspectionFeishuDevices).toHaveBeenCalledWith('201-1', undefined)
    const text = document.body.textContent || ''
    expect(text).toContain('已关联')
    expect(text).toContain('PJ-3000L')
    expect(text).toContain('201二车间')
    expect(text).toContain('异常')
    // 今日状态列头带口径日期，最近巡检为独立列
    expect(text).toContain('今日状态（10-10）')
    expect(text).toContain('最近巡检')
    expect(text).toContain('10-09')
  })

  it('reports sync failures with a readable message', async () => {
    api.triggerInspectionFeishuSync.mockRejectedValue(
      new Error('同步失败（HTTP 500）'),
    )
    await renderPage()
    await act(async () => {
      findButton('飞书同步').click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent).toContain('同步失败（HTTP 500）')
  })
})
