'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import { Tabs } from 'antd'
import StatinBatchViewFromUrl from '@/components/production/StatinBatchViewFromUrl'
import ProductDataView from '@/components/production/ProductDataView'
import { PRODUCTION_PAGE_KEYS } from '@/components/production/useProductionPermissions'
import { getOverviewProductStages } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'

export default function MevastatinPage() {
  const user = useAuthStore(state => state.user)
  const { fermentation } = getOverviewProductStages(user, 'MV')
  const [tab, setTab] = useViewState<string>('tab', 'fermentation', view.choice(['fermentation', 'registry']))
  const registry = <ProductDataView productName="美伐他汀" pageKey={PRODUCTION_PAGE_KEYS.overview}
    onViewFermentation={fermentation ? () => setTab('fermentation') : undefined} />
  if (!fermentation) return registry

  return (
    <Tabs
      activeKey={tab}
      onChange={setTab}
      tabBarStyle={{ paddingInline: 24, marginBottom: 0 }}
      items={[
        { key: 'fermentation', label: '发酵实绩', children: <StatinBatchViewFromUrl product="MV" /> },
        { key: 'registry', label: '批次台账', children: registry },
      ]}
    />
  )
}
