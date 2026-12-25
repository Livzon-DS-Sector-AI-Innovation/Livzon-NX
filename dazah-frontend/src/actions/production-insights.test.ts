import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { analyzeFaInsight, approveFaInsight, reviewFaInsight } from './production-insights'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ 'Content-Type': 'application/json' }) }))
const ref = { digest: 'a'.repeat(64), revision: 1 }
const review = { outcome: '确认异常' as const, reason: '核对完成', action: '已纠正' }
const request = vi.fn()
beforeEach(() => {
  request.mockReset().mockImplementation(async () => Response.json({ data: { ...ref, revision: 2 } }))
  vi.stubGlobal('fetch', request)
})
afterEach(() => vi.unstubAllGlobals())

it('pins the scope, page binding and accepted fields on all writes', async () => {
  const arg = { ...ref, workshop: '203', product: 'LV' }
  expect((await analyzeFaInsight({ ...arg, question: '  核对？  ' })).ok).toBe(true)
  expect((await reviewFaInsight({ ...arg, review: { ...review } })).ok).toBe(true)
  expect((await approveFaInsight(arg)).ok).toBe(true)
  expect(request.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['analyze', 'review', 'approve'])
  for (const [url, options] of request.mock.calls) {
    expect(url).toContain('/api/v1/production/insights/103/FA/')
    expect(options.method).toBe('POST')
    expect(options.headers['X-Dazah-Page-Key']).toBe('production:insights')
    expect(options.body).not.toMatch(/203|LV/)
  }
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ ...ref, question: '核对？' })
})

it.each(['101-2/MC', '201-2-mc/MC', '103/MV', 'unassigned/FL'])(
  'keeps analysis, review and approval in %s without accepting a body override',
  async scope => {
    const input = { ...ref, product: 'FA', workshop: '103', stage: 'fermentation' }
    expect((await analyzeFaInsight({ ...input, question: '核对依据？' }, scope)).ok).toBe(true)
    expect((await reviewFaInsight({ ...input, review }, scope)).ok).toBe(true)
    expect((await approveFaInsight(input, scope)).ok).toBe(true)
    expect(request.mock.calls.map(([url]) => url.slice(url.indexOf('/api/')))).toEqual(
      ['analyze', 'review', 'approve'].map(action => '/api/v1/production/insights/' + scope + '/' + action),
    )
    expect(request.mock.calls.map(([, init]) => JSON.parse(init.body))).toEqual([
      { ...ref, question: '核对依据？' }, { ...ref, review }, ref,
    ])
  },
)

it('stops invalid workshop and product combinations before sending a write', async () => {
  expect((await analyzeFaInsight({ ...ref, question: '' }, '103/MC')).ok).toBe(false)
  expect((await reviewFaInsight({ ...ref, review }, '201-2-mc/DR')).ok).toBe(false)
  expect((await approveFaInsight(ref, '103/FA/../MV')).ok).toBe(false)
  expect(request).not.toHaveBeenCalled()
})

it('rejects malformed revisions, keys, questions and incomplete reviews locally', async () => {
  for (const result of [
    await analyzeFaInsight({ ...ref, question: '问'.repeat(2001) }),
    await reviewFaInsight({ ...ref, review: { ...review, action: ' ' } }),
    await reviewFaInsight({ ...ref, review: { ...review, reason: ' ' } }),
    await approveFaInsight({ ...ref, digest: '../' }),
    await approveFaInsight({ ...ref, revision: -1 }),
  ]) expect(result.ok).toBe(false)
  expect(request).not.toHaveBeenCalled()
})
it('passes through wording, mixed languages and line breaks beyond the old limit', async () => {
  const question = '这是什么情况？给我重新捋一下。\nExplain it in plain English. '.repeat(10).trim()
  expect(question.length).toBeGreaterThan(240)
  expect((await analyzeFaInsight({ ...ref, question })).ok).toBe(true)
  expect(JSON.parse(request.mock.calls[0][1].body).question).toBe(question)
})

it('shows a safe rewrite hint when a typed question cannot be anonymized', async () => {
  request.mockResolvedValueOnce(new Response('private', { status: 422 }))
  const result = await analyzeFaInsight({ ...ref, question: '对比其他车间记录' })
  expect(result).toMatchObject({ ok: false, message: expect.stringContaining('当前事项') })
  expect(JSON.stringify(result)).not.toMatch(/private|简短中文/)
})

it.each([403,404,409,422,429,502,503,504])('sanitizes HTTP %s', async status => {
  request.mockResolvedValueOnce(new Response('private', { status }))
  const result = await analyzeFaInsight({ ...ref, question: '' })
  expect(result.ok).toBe(false)
  expect(JSON.stringify(result)).not.toContain('private')
})
