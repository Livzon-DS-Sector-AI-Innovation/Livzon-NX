'use client'

import { Button } from 'antd'
import { useRouter } from 'next/navigation'
import { useTransition } from 'react'

import PlatformNotice from '@/components/shared/PlatformNotice'

const messages = {
  unavailable: '暂时无法读取车间清单，请重试。',
  empty: '暂无启用车间。',
  missing: '该车间当前不可用，请选择其他车间。',
}

export function WorkshopDirectoryNotice({ status }: { status: keyof typeof messages }) {
  const router = useRouter()
  const [pending, startTransition] = useTransition()
  return (
    <section className="mb-4">
      <PlatformNotice type={status === 'unavailable' ? 'error' : 'info'} title={messages[status]} showRulesLink={false} />
      {status === 'unavailable' && (
        <Button className="mt-3" loading={pending} onClick={() => startTransition(() => router.refresh())}>
          重新加载车间
        </Button>
      )}
    </section>
  )
}
