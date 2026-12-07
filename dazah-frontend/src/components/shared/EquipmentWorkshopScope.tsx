'use client'

import { Checkbox, Select, Space } from 'antd'

export function EquipmentWorkshopScope({ options, value, disabled, onChange }: {
  options: Record<string, string>
  value: string[] | null
  disabled?: boolean
  onChange: (value: string[] | null) => void
}) {
  const choices = { ...options }
  for (const code of value ?? []) choices[code] ??= code

  return <Space orientation="vertical" className="w-full">
    <Checkbox checked={value === null} disabled={disabled}
      onChange={(event) => onChange(event.target.checked ? null : [])}>全部车间</Checkbox>
    {value !== null && <Select mode="multiple" className="w-full" aria-label="指定车间"
      placeholder="选择车间" disabled={disabled} maxCount={200} value={value}
      options={Object.entries(choices).map(([code, name]) => ({ value: code, label: name }))}
      optionFilterProp="label" onChange={onChange} />}
  </Space>
}
