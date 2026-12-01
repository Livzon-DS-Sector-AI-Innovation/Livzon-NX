import { MaterialPricePlanClient } from '@/components/purchasing'

export const dynamic = 'force-dynamic'

export default async function MaterialPricePage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string }>
}) {
  const { tab } = await searchParams
  return <MaterialPricePlanClient initialTab={tab === 'plan' ? 'plan' : 'price'} />
}
