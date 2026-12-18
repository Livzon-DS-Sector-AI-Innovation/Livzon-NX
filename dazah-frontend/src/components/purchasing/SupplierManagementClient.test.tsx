/* @vitest-environment happy-dom */
import React from 'react'
import { App } from 'antd'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/actions/purchasing', () => ({ importSupplierTable: vi.fn() }))
vi.mock('@/lib/api/purchasing', () => ({ fetchSuppliers: vi.fn() }))
vi.mock('next/navigation', () => ({
  usePathname: () => '/purchasing/supplier',
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))
import { SupplierManagementClient } from './SupplierManagementClient'

afterEach(() => useAuthStore.getState().clearUser())

it('points table upload to procurement settings and keeps the profile columns', () => {
  useAuthStore.getState().setUser({ id: 'reader', name: '只读用户',
    page_permission_rollouts: { procurement: 'enforced' }, page_permissions: [] })
  const html = renderToStaticMarkup(<App><SupplierManagementClient initialRecords={[]}
    initialTotal={0} initialColumns={[]} /></App>)
  expect(html).not.toContain('表格上传在采购设置里')
  expect(html).toContain('供应商全称')
  expect(html).toContain('统一社会信用代码')
  expect(html).not.toContain('ant-upload')
})
