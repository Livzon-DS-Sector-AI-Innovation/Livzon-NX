'use client'

import { useMemo, useState } from 'react'
import { Tabs } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import BoardNavBlocks from '@/components/production/board-nav-blocks'
import ScheduleAnomalyLedger from '@/components/production/ScheduleAnomalyLedger'
import ScheduleDailyTable from '@/components/production/ScheduleDailyTable'
import {
  hasProductionAnomalyProduct,
  PRODUCTION_PAGE_KEYS,
  useProductionPermissions,
} from '@/components/production/useProductionPermissions'
import { PRODUCTION_SCHEDULING_SECTIONS } from '@/lib/production-overview-sections'
import { useAuthStore } from '@/stores/auth'

// 异常记录与排产共用产品口径：汇总无排产业务、FL 为合成预混工艺
const ANOMALY_HIDE_CODES: readonly string[] = ['SUMMARY', 'FL']

// 按日期汇总看"哪天变了、原因补了没有"；异常记录是逐条的登记台账
type AnomalyView = 'daily' | 'ledger'

export default function ProductionAnomaliesPage() {
  const user = useAuthStore((state) => state.user)
  const { canQuery, canOperate, canExport } = useProductionPermissions(
    PRODUCTION_PAGE_KEYS.anomalies,
  )
  const [view, setView] = useState<AnomalyView>('daily')
  const visibleProducts = useMemo(
    () =>
      PRODUCTION_SCHEDULING_SECTIONS.filter((section) =>
        hasProductionAnomalyProduct(user, section.key),
      ),
    [user],
  )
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
          title="未获得异常记录查看权限，请联系管理员配置页面权限。"
        />
      </div>
    )
  }

  return (
    <div className="p-6" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <BoardNavBlocks hideCodes={hideCodes} />
      <Tabs
        activeKey={view}
        onChange={(key) => setView(key as AnomalyView)}
        // 切走即卸载：切回来时按当前产品重新拉取
        destroyOnHidden
        items={[
          {
            key: 'daily',
            label: '按日期汇总',
            children: (
              <ScheduleDailyTable canOperate={canOperate} canExport={canExport} />
            ),
          },
          {
            key: 'ledger',
            label: '异常记录',
            children: (
              <ScheduleAnomalyLedger
                visibleProducts={visibleProducts}
                canOperate={canOperate}
                canExport={canExport}
              />
            ),
          },
        ]}
      />
    </div>
  )
}
