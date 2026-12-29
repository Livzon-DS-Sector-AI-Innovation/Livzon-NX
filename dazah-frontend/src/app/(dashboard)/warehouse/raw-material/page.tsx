import { PageHeading } from '@/components/shared/PageHeading'
import { RawMaterialTable } from '@/components/warehouse/RawMaterialTable'
import { fetchRawMaterials } from '@/lib/api/server/warehouse'
import type { RawMaterial } from '@/types/warehouse'

export const dynamic = 'force-dynamic'

export default async function RawMaterialPage() {
  let initialItems: RawMaterial[] = []

  try {
    initialItems = await fetchRawMaterials()
  } catch (error) {
    console.warn('原辅料库存页面初始数据加载失败，使用空数据降级:', error)
  }

  return (
    <div>
      <PageHeading className="mb-6" title="原辅料库存" description="原辅料库存实时数据" />
      <RawMaterialTable initialItems={initialItems} />
    </div>
  )
}
