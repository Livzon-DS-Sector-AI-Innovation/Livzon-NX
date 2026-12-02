import { notFound, redirect } from 'next/navigation'
import { isEquipmentWorkshopCode } from '@/types/equipment-workshops'

// 旧车间子路径（/equipment/inspection/<车间代码>）收敛到工作台的巡检模块，
// 保持历史链接可用。
export default async function InspectionWorkshopRedirect({
  params,
}: {
  params: Promise<{ workshop: string }>
}) {
  const { workshop } = await params
  if (!isEquipmentWorkshopCode(workshop)) notFound()
  redirect(`/equipment?workshop=${encodeURIComponent(workshop)}&module=inspection`)
}
