/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { ContractLedgerClient } from './ContractLedgerClient'

vi.mock('@/actions/purchasing', () => ({
  createProcurementContractLedger: vi.fn(),
  deleteProcurementContractLedger: vi.fn(),
}))
vi.mock('@/lib/api/purchasing', () => ({
  fetchContractLedger: vi.fn(),
}))

import { deleteProcurementContractLedger } from '@/actions/purchasing'
import { fetchContractLedger } from '@/lib/api/purchasing'

let root: Root
let host: HTMLDivElement

const row = {
  id: 'row-1',
  sheet_id: 's1',
  sheet_name: '2024年至今',
  source_row: 2,
  serial_no: '1',
  signed_on: '2024-03-01',
  signed_on_text: '2024-03-01',
  year: 2024,
  month: 3,
  contract_name: '黄豆饼粉采购合同',
  counterparty: '供应商甲',
  contract_number: 'HT-1',
  total_amount: '1000',
  amount_excluding_tax: '10619.4690265487',
  taxpayer_id: '',
  signer: '张三',
  remark: '',
  tax_rate: '13%',
}

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('shows the unbound hint when the ledger has not been configured', async () => {
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient initialResponse={null} />
      </App>,
    )
  })
  expect(host.textContent).toContain('合同台账尚未绑定')
  const create = [...host.querySelectorAll('button')].find(
    (node) => node.textContent?.replace(/\s/g, '') === '新建',
  )
  await act(async () => {
    create?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
})

it('lists a synced contract and reloads every year', async () => {
  vi.mocked(fetchContractLedger).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: [row],
    meta: {
      total: 1,
      configured: true,
      selected_year: null,
      all_years: true,
      years: [2024, 2023],
      months: [3],
      signers: ['张三'],
      synced_at: '2026-12-14T06:10:00Z',
    },
  })
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient
          initialResponse={{
            code: 200,
            message: 'ok',
            data: [row],
            meta: {
              total: 1,
              configured: true,
              selected_year: 2024,
              all_years: false,
              years: [2024, 2023],
              months: [3],
              signers: ['张三'],
              synced_at: '2026-12-14T06:10:00Z',
            },
          }}
        />
      </App>,
    )
  })
  expect(host.textContent).toContain('黄豆饼粉采购合同')
  expect(host.textContent).toContain('10619.47')
  expect(host.textContent).not.toContain('10619.469')
  expect(host.textContent).toContain('2024')
  const allYears = [...host.querySelectorAll('button')].find(
    (node) => node.textContent?.replace(/\s/g, '') === '全部年份',
  )
  await act(async () => {
    allYears?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await act(async () => {
    await Promise.resolve()
  })
  expect(fetchContractLedger).toHaveBeenCalled()
})

it('marks the list failed when a reload rejects', async () => {
  vi.mocked(fetchContractLedger).mockRejectedValue(new Error('offline'))
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient
          initialResponse={{
            code: 200,
            message: 'ok',
            data: [row],
            meta: {
              total: 1,
              configured: true,
              selected_year: 2024,
              all_years: false,
              years: [2024],
              months: [],
              signers: [],
            },
          }}
        />
      </App>,
    )
  })
  const year = [...host.querySelectorAll('button')].find((node) => node.textContent === '2024')
  await act(async () => {
    year?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await act(async () => {
    await Promise.resolve()
  })
  expect(host.textContent).toContain('合同台账加载失败')
})

it('keeps only the five newest years as buttons', async () => {
  const manyYears = [2028, 2027, 2026, 2025, 2024, 2023, 2022, 2019]
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient
          initialResponse={{
            code: 200,
            message: 'ok',
            data: [{ ...row, year: 2028 }],
            meta: {
              total: 1,
              configured: true,
              selected_year: 2028,
              all_years: false,
              years: manyYears,
              months: [],
              signers: [],
            },
          }}
        />
      </App>,
    )
  })
  const yearButtons = [...host.querySelectorAll('button')]
    .map((node) => node.textContent?.trim() ?? '')
    .filter((text) => /^\d{4}$/.test(text))
  expect(yearButtons).toEqual(['2028', '2027', '2026', '2025', '2024'])
  expect(host.textContent).toContain('更早')
  expect(yearButtons).not.toContain('2019')
})

it('asks before deleting a contract row', async () => {
  vi.mocked(deleteProcurementContractLedger).mockResolvedValue({
    code: 200,
    message: '合同已从飞书台账删除',
    data: null,
  })
  vi.mocked(fetchContractLedger).mockResolvedValue({
    code: 200,
    message: 'ok',
    data: [],
    meta: {
      total: 0,
      configured: true,
      selected_year: 2024,
      all_years: false,
      years: [2024],
      months: [],
      signers: [],
    },
  })
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient
          initialResponse={{
            code: 200,
            message: 'ok',
            data: [row],
            meta: {
              total: 1,
              configured: true,
              selected_year: 2024,
              all_years: false,
              years: [2024],
              months: [3],
              signers: ['张三'],
            },
          }}
        />
      </App>,
    )
  })
  const trigger = [...document.querySelectorAll('button')].find(
    (node) => node.textContent?.replace(/\s/g, '') === '删除',
  )
  await act(async () => {
    trigger?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  expect(deleteProcurementContractLedger).not.toHaveBeenCalled()
  const confirm = [...document.querySelectorAll('button')].find(
    (node) => node !== trigger && node.textContent?.replace(/\s/g, '') === '删除',
  )
  await act(async () => {
    confirm?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await act(async () => {
    await Promise.resolve()
  })
  expect(deleteProcurementContractLedger).toHaveBeenCalledWith('row-1')
})

it('shows a load failure that can be refreshed', async () => {
  await act(async () => {
    root.render(
      <App>
        <ContractLedgerClient initialResponse={null} initialLoadFailed />
      </App>,
    )
  })
  expect(host.textContent).toContain('合同台账加载失败')
})
