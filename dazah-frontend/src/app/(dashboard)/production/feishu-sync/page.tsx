'use client'

import YieldRecords, { yieldProducts } from '@/components/production/YieldRecords'
import { PRODUCTION_PAGE_KEYS, hasProductionSchedulingProduct, useProductionPermissions } from '@/components/production/useProductionPermissions'
import { useAuthStore } from '@/stores/auth'
import FeishuSyncDashboard from '@/components/shared/FeishuSyncDashboard'

export default function FeishuSyncPage() {
  const user = useAuthStore(state => state.user)
  const { canSync } = useProductionPermissions(PRODUCTION_PAGE_KEYS.scheduling)
  const products = yieldProducts.filter(({ key }) => hasProductionSchedulingProduct(user, key)).map(({ key }) => key)
  return <FeishuSyncDashboard domain="production" extra={canSync && products.length > 0 &&
    <YieldRecords key={products.join(',')} product={products[0]} products={products} />
  } />
}
