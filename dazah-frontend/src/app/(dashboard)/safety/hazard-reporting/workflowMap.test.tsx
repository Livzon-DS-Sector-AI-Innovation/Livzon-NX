// @vitest-environment happy-dom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'
import { businessPoint, WorkflowMap } from './WorkflowMap'
import type { Designer, Flow } from './reportingConfig'

const sends = [
  '01.01', '01.02', '01.06', '01.07', '02.06', '02.08', '03.06',
  '04.09', '04.11', '05.07', '05.11', '05.16', '06.06', '05.21', '06.12',
]
const nodes: Designer['nodes'] = [...sends, '01.04', '02.04', '05.03'].map(key => ({
  key, title: '后台执行步骤', kind: '处理', group: '', target: '', paths: {}, rule: '手机填写隐患描述',
}))
const people: Designer['people'] = [
  { id: 'one', name: '林一', department: '车间一', employee_no: '01' },
  { id: 'two', name: '赵二', department: '车间二', employee_no: '02' },
]
const flow: Flow = {
  version: 1, mode: '停用', testers: [], settings: {}, additions: [],
  alerts: ['one'], exceptions: ['two'], general: ['one'], major: ['two'],
  workshops: [{ name: '车间一', checkers: ['one'], leaders: ['two'] }],
  notify_on_rejection: false, rejection_message: '',
}

async function mount(patch: Partial<Flow> = {}) {
  const host = document.createElement('div')
  const root = createRoot(host)
  const onSelect = vi.fn()
  const render = (changes: Partial<Flow>, selected = '01.06') => act(async () => {
    root.render(<WorkflowMap flow={{ ...flow, ...changes }} nodes={nodes}
      people={people} selected={selected} onSelect={onSelect} />)
  })
  await render(patch)
  function button(key: string) {
    const point = host.querySelector<HTMLButtonElement>('[data-point="' + key + '"]')
    if (!point) throw new Error('发送点缺失 ' + key)
    return point
  }
  return { host, button, render, onSelect, unmount: () => act(async () => root.unmount()) }
}

describe('隐患台账发送流程', () => {
  it('只保留实际发送的十五个位置，按业务分组并分开两条核奖分支', async () => {
    const { host, button, onSelect, unmount } = await mount()
    try {
      const map = host.querySelector('[aria-label="隐患上报流程图"]')
      expect(map?.querySelectorAll('li')).toHaveLength(6)
      expect(Array.from(host.querySelectorAll('button'), b => b.dataset.point)).toEqual(sends)
      expect(host.textContent).not.toContain('后台执行步骤')
      expect(host.textContent).not.toContain('手机填写')
      expect(businessPoint('02.04')).toBeUndefined()
      expect(button('01.07').closest('li')).toBe(button('01.06').closest('li'))
      expect(button('02.08').closest('li')).toBe(button('02.06').closest('li'))
      expect(button('04.11').textContent).toContain('复核卡送达后')
      expect(button('05.07').textContent).toContain('回到整改')
      expect(button('05.11').textContent).toContain('回到整改')
      expect(button('05.16').closest('[aria-label="一般隐患"]')?.contains(button('06.06'))).toBe(true)
      expect(button('05.21').closest('[aria-label="重大隐患"]')?.contains(button('06.12'))).toBe(true)
      expect(button('01.06').getAttribute('aria-pressed')).toBe('true')
      for (const key of sends) button(key).click()
      expect(onSelect.mock.calls).toEqual(sends.map(key => [key]))
    } finally { await unmount() }
  })

  it('按人员标识显示配置名单，动态接收人随原单，初核反馈随开关更新', async () => {
    const { button, render, unmount } = await mount()
    try {
      for (const key of ['01.02', '01.06', '05.16']) expect(button(key).textContent).toContain('林一')
      for (const key of ['01.07', '02.06', '02.08', '05.21']) expect(button(key).textContent).toContain('赵二')
      expect(button('01.01').textContent).toContain('发起上报的员工')
      expect(button('03.06').textContent).toContain('本单派单名单')
      expect(button('04.09').textContent).toContain('原核查人')
      expect(button('06.12').textContent).toContain('原上报人')
      expect(button('01.06').textContent).toContain('反馈已关')
      await render({ notify_on_rejection: true, mode: '测试', testers: ['two'] }, '04.09')
      expect(button('01.06').textContent).toContain('反馈上报人')
      expect(button('01.06').textContent).toContain('测试人员 · 赵二')
      expect(button('04.09').textContent).toContain('原核查人')
      expect(button('04.09').getAttribute('aria-pressed')).toBe('true')
      expect(button('01.06').getAttribute('aria-pressed')).toBe('false')
    } finally { await unmount() }
  })

  it('明确标出无人、仅部分车间完成分工和人员失效，不直接展示账号标识', async () => {
    const { button, render, host, unmount } = await mount({
      alerts: [], major: ['missing-id'],
      workshops: [...flow.workshops, { name: '车间二', checkers: [], leaders: ['two'] }],
    })
    try {
      expect(button('01.02').textContent).toContain('待配置')
      expect(button('01.06').textContent).toContain('1 个车间待配置')
      expect(button('02.06').textContent).toContain('赵二')
      expect(button('02.06').textContent).not.toContain('待配置')
      expect(button('05.21').textContent).toContain('人员已失效')
      expect(host.textContent).not.toContain('missing-id')
      await render({ workshops: [] })
      expect(button('01.06').textContent).toContain('待配置')
      expect(button('02.06').textContent).toContain('待配置')
    } finally { await unmount() }
  })
})
