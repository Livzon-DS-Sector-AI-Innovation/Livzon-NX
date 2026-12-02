'use client'

import { Button } from 'antd'

import { AntdProvider } from '@/components/AntdProvider'
import PlatformNotice from '@/components/shared/PlatformNotice'

export function IdentityUnavailable() {
  return (
    <AntdProvider>
      <section className="mx-auto max-w-xl px-6 py-12">
        <PlatformNotice
          type="error"
          title="暂时无法验证登录状态，请重试。"
          showRulesLink={false}
        />
        <Button className="mt-4" onClick={() => window.location.reload()}>重新验证</Button>
      </section>
    </AntdProvider>
  )
}
