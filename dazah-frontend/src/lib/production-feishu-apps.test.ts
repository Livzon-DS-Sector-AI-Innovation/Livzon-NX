// @vitest-environment happy-dom
import { afterEach, expect, it } from 'vitest'
import { loadApps, saveApps } from './production-feishu-apps'

const key = 'feishu_saved_apps'
const fixture = { id: '1', name: '历史应用', app_id: 'cli_test', app_secret: 'fixture-only' }
afterEach(() => window.localStorage.removeItem(key))

it('only accepts well-formed history entries', () => {
  for (const value of ['{', '{}', 'null']) {
    window.localStorage.setItem(key, value)
    expect(loadApps()).toEqual([])
  }
  window.localStorage.setItem(key, JSON.stringify([null, {}, { ...fixture, app_id: 1 }, fixture]))
  expect(loadApps()).toEqual([fixture])
})

it('retains application names and IDs without writing secrets back to storage', () => {
  saveApps([fixture])
  expect(loadApps()).toEqual([{ ...fixture, app_secret: '' }])
  expect(window.localStorage.getItem(key)).not.toContain('fixture-only')
})
