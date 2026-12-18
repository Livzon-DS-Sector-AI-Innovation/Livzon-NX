'use client'

import { Suspense, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { Spin } from 'antd'
import LvFermentationBatchView from './LvFermentationBatchView'
import MvFermentationBatchView from './MvFermentationBatchView'
import type { StatinProduct } from '@/lib/statin-batches'

function BatchView({ product }: { product: StatinProduct }) {
  const params = useSearchParams()
  const [batch] = useState(() => params?.get('batch')?.trim().slice(0, 64) || undefined)
  const [compare] = useState(() => params?.get('compare') === '1')
  return product === 'MV' ? <MvFermentationBatchView key={batch ?? ''} requestedBatch={batch} />
    : <LvFermentationBatchView key={`${batch ?? ''}:${compare}`} requestedBatch={batch} openComparison={compare} />
}

export default function StatinBatchViewFromUrl({ product }: { product: StatinProduct }) {
  return <Suspense fallback={<Spin aria-label="正在加载发酵批次" />}><BatchView product={product} /></Suspense>
}
