'use client'

import Link from 'next/link'
import { Suspense } from 'react'
import { useSearchParams } from 'next/navigation'
import { Empty, Space, Spin, Typography } from 'antd'
import IpcPhotoLedger from '@/components/production/IpcPhotoLedger'
import {
  PRODUCTION_PAGE_KEYS, useIpcPhotoProducts, useProductionPermissions,
} from '@/components/production/useProductionPermissions'
import { IPC_PHOTO_PRODUCTS } from '@/lib/production-overview-sections'
import { canViewProductPhotos, isProductionProductCode } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'

function ProductIntermediate() {
  const user = useAuthStore((state) => state.user)
  const code = useSearchParams()?.get('product') ?? 'FA'
  const selected = IPC_PHOTO_PRODUCTS.find(({ key }) => key === code)
  const allowed = useIpcPhotoProducts()
  const { canOperate, canSync, authorizationKey } = useProductionPermissions(PRODUCTION_PAGE_KEYS.shiftLogQuality)
  if (!user) return <Spin aria-label="正在加载中间体检测" />
  if (!selected || !isProductionProductCode(code) || !allowed.some(({ key }) => key === code)) {
    return <Empty description="未获得该产品中间体检测的查看权限" />
  }
  return (
    <section aria-labelledby="product-intermediate-title">
      <Space wrap className="mb-4">
        <Link href="/production/shift-log/quality">返回中间体质控数据台账</Link>
        <Typography.Title id="product-intermediate-title" level={4} style={{ margin: 0 }}>
          {selected.label} · 中间体检测
        </Typography.Title>
      </Space>
      <IpcPhotoLedger key={`${code}:${authorizationKey}`} products={[selected]}
        canOperate={canOperate && canViewProductPhotos(user, code, 'operate')} canSync={canSync} />
    </section>
  )
}

export default function ProductIntermediatePage() {
  return <Suspense fallback={<Spin aria-label="正在加载中间体检测" />}><ProductIntermediate /></Suspense>
}
