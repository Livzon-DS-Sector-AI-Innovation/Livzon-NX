import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactElement } from 'react'

const mocks = vi.hoisted(() => ({
  MaterialPricePlanClient: vi.fn((props: unknown) => ({
    type: 'MaterialPricePlanClient',
    props,
  })),
}))

vi.mock('@/components/purchasing', () => ({
  MaterialPricePlanClient: mocks.MaterialPricePlanClient,
}))

import MaterialPricePage from './page'

type PageElement = ReactElement<{ initialTab: string }>

describe('material-price page', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('tab=plan 深链落在计划库存核对页签', async () => {
    const element = (await MaterialPricePage({
      searchParams: Promise.resolve({ tab: 'plan' }),
    })) as PageElement
    expect(element.props.initialTab).toBe('plan')
  })

  it('无 tab 参数默认价格查询页签', async () => {
    const element = (await MaterialPricePage({
      searchParams: Promise.resolve({}),
    })) as PageElement
    expect(element.props.initialTab).toBe('price')
  })

  it('未知 tab 参数回落价格查询页签', async () => {
    const element = (await MaterialPricePage({
      searchParams: Promise.resolve({ tab: 'other' }),
    })) as PageElement
    expect(element.props.initialTab).toBe('price')
  })
})
