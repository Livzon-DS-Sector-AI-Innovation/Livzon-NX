import type { ReactNode } from 'react'
import { Input } from 'antd'

export function ListToolbar({ children }: { children: ReactNode }) {
  return <div className="mb-4 flex flex-wrap items-center justify-between gap-3">{children}</div>
}

export function ListFilters({ children }: { children: ReactNode }) {
  return <div className="mb-3 flex flex-wrap items-center gap-2">{children}</div>
}

interface ListSearchProps {
  placeholder: string
  width?: number
  value: string
  onChange: (value: string) => void
  onSearch?: (value: string) => void
}

export function ListSearch({ placeholder, width = 320, value, onChange, onSearch }: ListSearchProps) {
  return (
    <Input.Search
      placeholder={placeholder}
      allowClear
      style={{ width, maxWidth: '100%' }}
      value={value}
      onChange={event => onChange(event.target.value)}
      onSearch={onSearch ? value => onSearch(value) : undefined}
    />
  )
}
