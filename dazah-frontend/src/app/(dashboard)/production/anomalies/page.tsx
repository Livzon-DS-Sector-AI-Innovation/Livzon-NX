'use client'

import { useViewState, useViewFields, view } from '@/components/shared/PageViewState'
import { getOverviewProductStages } from '@/lib/production-workbench'

import { Suspense, useMemo } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import BatchArchiveDrawer from '@/components/production/BatchArchiveDrawer'
import Alert from '@/components/shared/PlatformNotice'
import BoardNavBlocks from '@/components/production/board-nav-blocks'
import ScheduleDailyTable from '@/components/production/ScheduleDailyTable'
import {
  hasProductionAnomalyProduct,
  PRODUCTION_PAGE_KEYS,
  useProductionPermissions,
} from '@/components/production/useProductionPermissions'
import { PRODUCTION_SCHEDULING_SECTIONS } from '@/lib/production-overview-sections'
import { useBoardProduct } from '@/components/production/useBoardProduct'
import { useAuthStore } from '@/stores/auth'

// 历史记录与排产共用产品口径：汇总无排产业务、FL 为合成预混工艺
const ANOMALY_HIDE_CODES: readonly string[] = ['SUMMARY', 'FL']

type AnomalyView = 'batch' | 'daily' | 'ledger'

export default function ProductionAnomaliesPage() {
  return <Suspense><HistoryPage /></Suspense>
}

function HistoryPage() {
  const user = useAuthStore((state) => state.user)
  const { canQuery, canOperate, canExport } = useProductionPermissions(
    PRODUCTION_PAGE_KEYS.anomalies,
  )
  const [activeView, setView] = useViewState<AnomalyView>('view', 'batch', view.choice(['batch', 'daily', 'ledger']))
  const visibleProducts = useMemo(
    () =>
      PRODUCTION_SCHEDULING_SECTIONS.filter((section) =>
        hasProductionAnomalyProduct(user, section.key),
      ),
    [user],
  )
  const fields = useViewFields()
  const params = useSearchParams()
  const router = useRouter()
  const targetProduct = params.get('product')
  const targetTank = (params.get('tank') ?? '').trim().slice(0, 64)
  const allDates = params.get('all') === '1'
  const targetBatch = (params.get('batch') ?? '').slice(0, 64)
  const { product: productCode, select } = useBoardProduct(visibleProducts.map(p => p.key), targetProduct)
  const hideCodes = useMemo(
    () => [
      ...ANOMALY_HIDE_CODES,
      ...PRODUCTION_SCHEDULING_SECTIONS.filter(
        (item) => !hasProductionAnomalyProduct(user, item.key),
      ).map((item) => item.key),
    ],
    [user],
  )

  if (!canQuery || visibleProducts.length === 0) {
    return (
      <div className="p-6">
        <Alert
          type="warning"
          showIcon
          title="未获得历史记录查看权限，请联系管理员配置页面权限。"
        />
      </div>
    )
  }

  return (
    <div className="p-6" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <BoardNavBlocks hideCodes={hideCodes} product={productCode} onProduct={code => {
        if (code === productCode) return
        for (const key of ['archive', 'ledgerBatch', 'ledgerDates', 'anomaly', 'voided', 'ledgerPage']) {
          fields?.save(key, undefined, true)
        }
        select(code)
      }} />
      {params.get('archive') === '1' && targetBatch && targetProduct === productCode &&
        <BatchArchiveDrawer key={productCode + '/' + targetBatch} product={productCode} batch={targetBatch} onClose={() => {
          const remaining = new URLSearchParams(params.toString())
          remaining.delete('archive')
          router.replace('/production/anomalies?' + remaining, { scroll: false })
        }} />}
      <ScheduleDailyTable
        key={fields ? productCode : [productCode, targetProduct, targetBatch, targetTank, allDates].join(':')}
        initialTank={targetProduct === productCode ? targetTank : ''}
        allDates={targetProduct === productCode && allDates}
        initialBatch={targetProduct === productCode ? targetBatch : ''}
        mode={activeView}
        onViewChange={setView}
        productCode={productCode}
        visibleProducts={visibleProducts}
        canOperate={canOperate}
        canExport={canExport}
        canReadActuals={getOverviewProductStages(user, productCode).fermentation}
      />
    </div>
  )
}
