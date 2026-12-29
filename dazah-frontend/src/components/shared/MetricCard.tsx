import type { CSSProperties, ReactNode } from 'react'
import styles from './DashboardCard.module.css'

interface MetricCardProps {
  label: string
  icon: ReactNode
  value: ReactNode
  color: string
  variant?: 'compact' | 'standard' | 'featured'
  hint?: string
  onClick?: () => void
  className?: string
}

export function MetricCard({
  label, icon, value, color, variant = 'standard', hint, onClick, className = '',
}: MetricCardProps) {
  const compact = variant === 'compact'
  const featured = variant === 'featured'
  const surface = compact
    ? 'items-center px-4 py-3 shadow-sm'
    : `items-start p-4 shadow-sm hover:shadow-lg ${styles.lift}`
  const iconSize = featured ? 'h-11 w-11 text-[20px]' : 'h-10 w-10 text-[18px]'
  const valueStyle = compact
    ? 'text-[20px] font-semibold leading-7 text-[var(--color-charcoal)]'
    : `mt-1 font-bold leading-none ${styles.value} ${featured ? 'text-[24px] tracking-tight' : 'text-[20px]'}`
  const interactive = onClick ? 'cursor-pointer focus-visible:outline-2 focus-visible:outline-[var(--color-primary)]' : ''
  const Tag = onClick ? 'button' : 'div'
  const style: CSSProperties & { '--metric-accent': string } = { '--metric-accent': color }

  return (
    <Tag
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      style={style}
      className={`flex min-w-0 gap-3 rounded-xl border border-[var(--color-hairline)] bg-[var(--color-canvas)] text-left ${surface} ${featured ? styles.featured : ''} ${className} ${interactive}`}
    >
      <span
        aria-hidden="true"
        className={`flex shrink-0 items-center justify-center rounded-lg ${iconSize} ${compact ? styles.compactIcon : styles.icon}`}
      >
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[12px] font-medium text-[var(--color-steel)]">{label}</span>
        <span className={`block break-words ${valueStyle}`}>{value}</span>
        {(onClick || hint) && (
          <span className={`block truncate text-[11px] ${featured ? 'mt-1.5' : 'mt-1'} ${onClick ? 'text-[var(--color-primary)]' : 'text-[var(--color-steel)]'}`}>
            {onClick ? '点击查看明细' : hint}
          </span>
        )}
      </span>
    </Tag>
  )
}
