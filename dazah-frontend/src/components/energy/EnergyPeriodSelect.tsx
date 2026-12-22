'use client'

import { Select } from 'antd'
import { useId } from 'react'
import styles from './EnergyWorkspace.module.css'

export function EnergyPeriodSelect({ year, month, onYear, onMonth, hideMonth, size }: { year: number; month: number; onYear: (year: number) => void; onMonth: (month: number) => void; hideMonth?: boolean; size?: 'small' }) {
  const id = useId()
  return <><label className={`${styles.filterField} ${styles.filterFieldCompact}`} htmlFor={`${id}-year`}>年份<Select size={size} id={`${id}-year`} aria-label="年份" showSearch value={year} onChange={onYear} options={Array.from({ length: 101 }, (_, index) => ({ value: 2000 + index, label: `${2000 + index}年` }))} /></label>{!hideMonth && <label className={`${styles.filterField} ${styles.filterFieldCompact}`} htmlFor={`${id}-month`}>月份<Select size={size} id={`${id}-month`} aria-label="月份" value={month} onChange={onMonth} options={Array.from({ length: 12 }, (_, index) => ({ value: index + 1, label: `${index + 1}月` }))} /></label>}</>
}
