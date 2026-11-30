import { Suspense } from 'react'
import { redirect } from 'next/navigation'
import { EnergyEntryClient } from '@/components/energy/EnergyEntryClient'
import { EnergyQueryProvider } from '@/components/energy/EnergyQueryProvider'
import styles from '@/components/energy/EnergyWorkspace.module.css'

export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams
  if (params.source === 'feishu-entry-card') {
    return <main className={styles.workspace}>
      <h1>原始数据填写</h1>
      <EnergyQueryProvider>
        <Suspense fallback={<p role="status">正在加载原始数据…</p>}>
          <EnergyEntryClient />
        </Suspense>
      </EnergyQueryProvider>
    </main>
  }
  const query = new URLSearchParams()
  for (const key of ['year', 'month', 'dataset']) {
    const value = params[key]
    if (typeof value === 'string') query.set(key, value)
  }
  if (typeof params.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(params.date)) {
    query.set('year', params.date.slice(0, 4)); query.set('month', String(Number(params.date.slice(5, 7))))
  }
  redirect(`/energy/reports${query.size ? `?${query}` : ''}`)
}
