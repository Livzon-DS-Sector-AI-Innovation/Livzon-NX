'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import { Tabs } from 'antd'
import ProductDataView from '@/components/production/ProductDataView'
import StatinBatchViewFromUrl from '@/components/production/StatinBatchViewFromUrl'
import { PRODUCTION_PAGE_KEYS } from '@/components/production/useProductionPermissions'
import { getOverviewProductStages } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'

export default function LovastatinPage() {
  const user = useAuthStore(state => state.user)
  const { fermentation } = getOverviewProductStages(user, 'LV')
  const [tab, setTab] = useViewState<string>('tab', 'fermentation', view.choice(['fermentation', 'registry']))
  const registry = <ProductDataView productName="洛伐他汀" pageKey={PRODUCTION_PAGE_KEYS.overview}
    onViewFermentation={fermentation ? () => setTab('fermentation') : undefined} />
  if (!fermentation) return registry
  return <Tabs activeKey={tab} onChange={setTab} tabBarStyle={{ paddingInline: 24, marginBottom: 0 }} items={[
    { key: 'fermentation', label: '发酵实绩', children: <StatinBatchViewFromUrl product="LV" /> },
    { key: 'registry', label: '批次台账', children: registry },
  ]} />
}
