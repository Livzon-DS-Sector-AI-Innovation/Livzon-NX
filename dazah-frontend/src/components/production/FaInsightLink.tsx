'use client'

import { BulbOutlined } from '@ant-design/icons'
import Link from 'next/link'
import { canViewFaInsights } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'

export default function FaInsightLink() {
  const allowed = useAuthStore(state => canViewFaInsights(state.user))
  return allowed ? <Link href="/production/insights"><BulbOutlined /> 智能分析</Link> : null
}
