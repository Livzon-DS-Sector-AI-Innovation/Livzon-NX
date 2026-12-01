'use client'

import { Tabs } from 'antd'
import { HardwarePlanCheckClient } from './HardwarePlanCheckClient'
import { MaterialPriceClient } from './MaterialPriceClient'

/**
 * 物料价格计划查询：价格查询（含表格补价）与五金计划库存核对两个子页共用一个入口，
 * 通过页签切换。initialTab 由页面从 URL 读取传入，支持 ?tab=plan 深链。
 */
export function MaterialPricePlanClient({
  initialTab = 'price',
}: {
  initialTab?: string
}) {
  return (
    <Tabs
      defaultActiveKey={initialTab}
      items={[
        {
          key: 'price',
          label: '价格查询',
          children: <MaterialPriceClient />,
        },
        {
          key: 'plan',
          label: '计划库存核对',
          children: <HardwarePlanCheckClient />,
        },
      ]}
    />
  )
}
