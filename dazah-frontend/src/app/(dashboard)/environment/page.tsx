import Link from 'next/link'

export default function EnvironmentPage() {
  return (
    <section>
      <h1 className="mb-4 text-[22px] font-semibold text-[var(--color-ink)]">环保管理</h1>
      <Link
        href="/environment/monitoring"
        className="block max-w-sm rounded-lg border border-[var(--color-border)] bg-[var(--color-canvas)] p-4 text-[var(--color-ink)]"
      >
        <span className="block text-base font-medium">污染源自动监控</span>
        <span className="mt-1 block text-sm text-[var(--color-text-secondary)]">热动站、污水总排口和 RTO 的监测数据</span>
      </Link>
      <Link
        href="/environment/hazards"
        className="mt-3 block max-w-sm rounded-lg border border-[var(--color-border)] bg-[var(--color-canvas)] p-4 text-[var(--color-ink)]"
      >
        <span className="block text-base font-medium">环保隐患</span>
        <span className="mt-1 block text-sm text-[var(--color-text-secondary)]">每日、周例会、重大和事业部隐患台账</span>
      </Link>
      <Link
        href="/environment/settings"
        className="mt-3 block max-w-sm rounded-lg border border-[var(--color-border)] bg-[var(--color-canvas)] p-4 text-[var(--color-ink)]"
      >
        <span className="block text-base font-medium">环保设置</span>
        <span className="mt-1 block text-sm text-[var(--color-text-secondary)]">自动监控和环保隐患的配置</span>
      </Link>
    </section>
  )
}
