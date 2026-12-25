'use client'

import { BulbOutlined } from '@ant-design/icons'
import Link from 'next/link'
import { allowedInsights, insightKey } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'

export default function FaInsightLink({ product }: { product?: string }) {
  const scope = useAuthStore(state => allowedInsights(state.user).find(item => product
    ? item.product === product : insightKey(item) === '103/FA'))
  return scope ? <Link href={'/production/insights?scope=' + encodeURIComponent(insightKey(scope))}><BulbOutlined /> 智能分析</Link> : null
}
