import { notFound, redirect } from 'next/navigation'
import { isEquipmentWorkshopCode } from '@/types/equipment-workshops'

// 旧车间子路径（/equipment/assets/<车间代码>）收敛到统一工作台：
// 重定向到 /equipment?workshop=<车间代码>&module=assets，保持历史链接可用。
export default async function AssetsWorkshopRedirect({
  params,
}: {
  params: Promise<{ workshop: string }>
}) {
  const { workshop } = await params
  if (!isEquipmentWorkshopCode(workshop)) notFound()
  redirect(`/equipment?workshop=${encodeURIComponent(workshop)}&module=assets`)
}
