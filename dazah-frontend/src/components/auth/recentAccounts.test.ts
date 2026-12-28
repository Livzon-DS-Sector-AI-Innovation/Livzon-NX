/* @vitest-environment happy-dom */

import { afterEach, expect, it, vi } from 'vitest'
import { forgetAccount, rememberAccount } from './recentAccounts'

const key = 'dazah.feishu.accounts.v1'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

it('keeps the five most recent distinct IDs, including accounts with the same display name', () => {
  for (const id of ['a', 'b', 'c', 'd', 'e', 'f']) rememberAccount(id, '同名')
  rememberAccount('c', '新名称')
  expect(localStorage.getItem(key)).toBe(JSON.stringify([
    { id: 'c', name: '新名称' },
    ...['f', 'e', 'd', 'b'].map(id => ({ id, name: '同名' })),
  ]))
})

it('discards malformed history and unrecognized fields when updating a record', () => {
  localStorage.setItem(key, 'invalid')
  rememberAccount('a', '甲')
  expect(localStorage.getItem(key)).toBe(JSON.stringify([{ id: 'a', name: '甲' }]))
  localStorage.setItem(key, JSON.stringify([
    null, { id: 1 }, { id: 'a', name: '甲', extra: true }, { id: 'a', name: '重复' },
  ]))
  rememberAccount('b', '乙')
  expect(forgetAccount('b')).toBe(true)
  expect(localStorage.getItem(key)).toBe(JSON.stringify([{ id: 'a', name: '甲' }]))
})

it('allows login even when browser storage is unavailable', () => {
  const setItem = vi.fn(() => { throw new Error('blocked') })
  vi.stubGlobal('localStorage', { getItem: () => null, setItem })
  expect(() => rememberAccount('a', '甲')).not.toThrow()
  expect(setItem).toHaveBeenCalledOnce()
})
