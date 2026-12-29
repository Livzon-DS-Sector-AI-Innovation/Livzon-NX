import { PageHeading } from '@/components/shared/PageHeading'
import { PackagingTable } from '@/components/warehouse/PackagingTable'
import { fetchPackagingMaterials } from '@/lib/api/server/warehouse'
import type { PackagingMaterial } from '@/types/warehouse'

export const dynamic = 'force-dynamic'

export default async function PackagingPage() {
  let initialItems: PackagingMaterial[] = []

  try {
    initialItems = await fetchPackagingMaterials()
  } catch (error) {
    console.warn('包材库存页面初始数据加载失败，使用空数据降级:', error)
  }

  return (
    <div>
      <PageHeading className="mb-6" title="包材库存" description="包材库存实时数据" />
      <PackagingTable initialItems={initialItems} />
    </div>
  )
}
