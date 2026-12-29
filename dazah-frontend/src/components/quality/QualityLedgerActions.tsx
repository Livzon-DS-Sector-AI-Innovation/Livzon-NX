import { Button, Space } from 'antd'
import type { ReactNode } from 'react'

interface QualityLedgerActionsProps {
  onCreate: () => void
  onPull: () => Promise<void>
  pulling: boolean
  createDisabled?: boolean
  pullDisabled?: boolean
  before?: ReactNode
  after?: ReactNode
}

export function QualityLedgerActions({
  onCreate, onPull, pulling, createDisabled, pullDisabled, before, after,
}: QualityLedgerActionsProps) {
  return (
    <Space wrap>
      {before}
      <Button type="primary" disabled={createDisabled} onClick={onCreate}>新增</Button>
      <Button loading={pulling} disabled={pullDisabled} onClick={() => void onPull()}>从飞书拉取</Button>
      {after}
    </Space>
  )
}
