/**
 * Safety 模块共享样式工具
 *
 * 使用方式：
 *   import { statusPill, actionLink, pillTab } from '@/components/safety/shared-styles'
 *
 *   // 状态标签
 *   <span style={statusPill('#1aae39', '#d9f3e1')}>正常</span>
 *
 *   // 操作按钮
 *   <span role="button" onClick={...} style={actionLink('#0075de')}>
 *     <EditOutlined />编辑
 *   </span>
 *
 *   // 筛选 pill tab
 *   <button style={pillTab(active)}>待执行</button>
 */

import type React from 'react'

// ── 状态/结果标签 pill ──
export const statusPill = (color: string, bg: string): React.CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  gap: 4,
  padding: '2px 10px',
  borderRadius: 4,
  fontSize: 12,
  fontWeight: 600,
  lineHeight: '20px',
  color,
  background: bg,
})

// 预设
export const pillSuccess = statusPill('var(--color-success)', 'var(--color-success-soft)')
export const pillWarning = statusPill('var(--color-warning)', 'var(--color-warning-soft)')
export const pillError = statusPill('var(--color-error)', 'var(--color-error-soft)')
export const pillNeutral = statusPill('var(--color-steel)', 'var(--color-surface-soft)')
export const pillInfo = statusPill('var(--color-info)', 'var(--color-info-soft)')
export const pillPurple = statusPill('var(--color-primary)', 'var(--color-primary-soft)')
export const pillDefault = statusPill('var(--color-steel)', 'var(--color-surface-soft)')

// ── 操作按钮 ──
export const actionLink = (color: string): React.CSSProperties => ({
  color,
  fontSize: 13,
  fontWeight: 600,
  cursor: 'pointer',
  display: 'inline-flex',
  alignItems: 'center',
  gap: 4,
  background: 'transparent',
  border: 'none',
  padding: 0,
  lineHeight: '22px',
})

// 预设
export const linkPrimary = actionLink('var(--color-info)')
export const linkDanger = actionLink('var(--color-error)')
export const linkSuccess = actionLink('var(--color-success)')
export const linkMuted = actionLink('var(--color-steel)')
export const linkPurple = actionLink('var(--color-primary)')
export const linkWarning = actionLink('var(--color-warning)')

// ── 筛选 pill tab ──
export const pillTab = (active: boolean): React.CSSProperties => ({
  padding: '4px 14px',
  fontSize: 13,
  fontWeight: 500,
  lineHeight: '22px',
  color: active ? '#ffffff' : 'var(--color-steel)',
  background: active ? '#000000' : 'transparent',
  border: active ? '1px solid #000000' : '1px solid var(--color-hairline)',
  borderRadius: 9999,
  cursor: 'pointer',
  fontFamily: 'inherit',
})

// ── 表格容器 ──
export const tableCard: React.CSSProperties = {
  background: 'var(--color-canvas)',
  borderRadius: 12,
  border: '1px solid var(--color-hairline)',
  padding: '4px 24px 24px',
}

// ── 等宽编号字体 ──
export const monoFont: React.CSSProperties = {
  fontFamily: '"JetBrains Mono", "SF Mono", "Fira Code", monospace',
  fontSize: 13,
  color: 'var(--color-slate)',
  letterSpacing: -0.2,
}

// ── 设计 tokens ──
export const T = {
  primary: 'var(--color-primary)',
  ink: 'var(--color-ink)',
  charcoal: 'var(--color-charcoal)',
  slate: 'var(--color-slate)',
  steel: 'var(--color-steel)',
  muted: 'var(--color-steel)',
  canvas: 'var(--color-canvas)',
  surface: 'var(--color-surface-soft)',
  hairline: 'var(--color-hairline)',
  hairlineSoft: 'var(--color-hairline-soft)',
  cardTintLavender: 'var(--color-primary-soft)',
} as const
