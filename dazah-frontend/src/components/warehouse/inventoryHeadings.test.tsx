import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'
import ProductPage from '@/app/(dashboard)/warehouse/product/page'
import PackagingPage from '@/app/(dashboard)/warehouse/packaging/page'
import RawMaterialPage from '@/app/(dashboard)/warehouse/raw-material/page'

vi.mock('@/lib/api/server/warehouse', () => ({
  fetchProducts: async () => [],
  fetchPackagingMaterials: async () => [],
  fetchRawMaterials: async () => [],
}))
vi.mock('./ProductTable', () => ({ ProductTable: () => <table /> }))
vi.mock('./PackagingTable', () => ({ PackagingTable: () => <table /> }))
vi.mock('./RawMaterialTable', () => ({ RawMaterialTable: () => <table /> }))

it.each([
  ['成品库存', ProductPage],
  ['包材库存', PackagingPage],
  ['原辅料库存', RawMaterialPage],
] as const)('renders the %s heading above the table even with no stock', async (name, page) => {
  const html = renderToStaticMarkup(await page())
  expect(html).toContain('>' + name + '</h1>')
  expect(html).toContain('>' + name + '实时数据</p></header><table')
})
