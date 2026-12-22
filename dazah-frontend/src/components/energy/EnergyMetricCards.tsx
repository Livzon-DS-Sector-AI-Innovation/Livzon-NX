import type { ReactNode } from 'react'
import { FireOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { Button, Typography } from 'antd'
import { DAILY_USAGE_GROUPS, type DailyUsageField } from './dashboard-summary'
import styles from './EnergyDashboard.module.css'

export function EnergyMetricCards({ selected, onSelect, children }: {
  selected: DailyUsageField['key']
  onSelect: (key: DailyUsageField['key']) => void
  children: (field: DailyUsageField) => ReactNode
}) {
  return <div className={styles.metricGroups}>{DAILY_USAGE_GROUPS.map((group, index) =>
    <section key={group.label} aria-label={group.label} className={styles.metricGroup}>
      <Typography.Title level={5} className={styles.groupHeading}>
        {index === 0 ? <FireOutlined aria-hidden /> : <ThunderboltOutlined aria-hidden />}
        {group.label}
      </Typography.Title>
      <div className={`${styles.metrics} ${index === 0 ? styles.steamMetrics : styles.otherMetrics}`}>
        {group.fields.map(field =>
          <Button type="text" key={field.key} className={styles.metric} data-agent-record aria-pressed={selected === field.key} onClick={() => onSelect(field.key)}>
            <span className={styles.metricLabel}>{field.label}</span>
            {children(field)}
          </Button>
        )}
      </div>
    </section>
  )}</div>
}
