'use client'

import { Suspense } from 'react'
import { useSearchParams } from 'next/navigation'
import { Spin } from 'antd'
import LvFermentationBatchView from './LvFermentationBatchView'
import MvFermentationBatchView from './MvFermentationBatchView'
import type { StatinProduct } from '@/lib/statin-batches'

function BatchView({ product }: { product: StatinProduct }) {
  const batch = useSearchParams()?.get('batch')?.trim().slice(0, 64) || undefined
  return product === 'MV' ? <MvFermentationBatchView key={batch ?? ''} requestedBatch={batch} />
    : <LvFermentationBatchView key={batch ?? ''} requestedBatch={batch} />
}

export default function StatinBatchViewFromUrl({ product }: { product: StatinProduct }) {
  return <Suspense fallback={<Spin aria-label="正在加载发酵批次" />}><BatchView product={product} /></Suspense>
}
