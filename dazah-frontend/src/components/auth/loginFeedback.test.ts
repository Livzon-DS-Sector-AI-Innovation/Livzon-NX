/* @vitest-environment happy-dom */
import { afterEach, expect, it } from 'vitest'
import { consumeSessionFeedback, loginIssue, markVerifiedSession } from './loginFeedback'

afterEach(() => localStorage.clear())

it('does not infer expiry from account history and consumes a lost session once', () => {
  localStorage.setItem('dazah.feishu.accounts.v1', '[{"id":"a","name":"甲"}]')
  expect(consumeSessionFeedback()).toBeUndefined()
  markVerifiedSession()
  expect(consumeSessionFeedback()).toBe('expired')
  expect(consumeSessionFeedback()).toBeUndefined()
  expect(localStorage.getItem('dazah.feishu.accounts.v1')).toContain('甲')
})

it.each([
  ['timeout', 'clock', '授权已超时'],
  ['invalid_state', 'clock', '授权已失效'],
  ['account_disabled', 'shield', '账号已停用'],
  ['feishu_service_unavailable', 'info', '暂时无法连接飞书'],
  ['session_unavailable', 'info', '暂时无法验证登录状态'],
])('uses the appropriate recovery card for %s', (code, icon, title) => {
  expect(loginIssue(code)).toMatchObject({ icon, title })
})
