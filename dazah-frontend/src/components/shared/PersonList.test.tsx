import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { PersonList } from './PersonList'

it('distinguishes plain fallback text, fallback members and a resolved list', () => {
  const plain = renderToStaticMarkup(<PersonList people={[]} emptyText="表内原文" variant="chips" />)
  expect(plain).toContain('表内原文')
  expect(plain).not.toContain('ant-avatar')
  const fallback = renderToStaticMarkup(<PersonList fallbackName="王明" />)
  expect(fallback).toContain('王明')
  expect(fallback).toContain('ant-avatar')
  const resolved = renderToStaticMarkup(
    <PersonList people={[{ name: '李华' }, { name: null }]} fallbackName="旧值" unknownName="未知成员" />
  )
  expect(resolved).toContain('李华')
  expect(resolved).toContain('未知成员')
  expect(resolved).not.toContain('旧值')
})
