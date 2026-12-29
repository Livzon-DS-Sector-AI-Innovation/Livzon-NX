import { PageHeading } from '@/components/shared/PageHeading'
import { ProductTable } from '@/components/warehouse/ProductTable'
import { fetchProducts } from '@/lib/api/server/warehouse'
import type { ProductInventory } from '@/types/warehouse'

export const dynamic = 'force-dynamic'

export default async function ProductPage() {
  let initialItems: ProductInventory[] = []

  try {
    initialItems = await fetchProducts()
  } catch (error) {
    console.warn('成品库存页面初始数据加载失败，使用空数据降级:', error)
  }

  return (
    <div>
      <PageHeading className="mb-6" title="成品库存" description="成品库存实时数据" />
      <ProductTable initialItems={initialItems} />
    </div>
  )
}
