import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { askFa, removeFa, renameFa, transferFa } from './production-inquiry'

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ 'Content-Type': 'application/json' }) }))
const id = '20b5afb1-3074-40f1-a73a-5b4b25380916'
const request = vi.fn()
beforeEach(()=>{
  request.mockReset().mockImplementation(async()=>Response.json({data:{}}))
  vi.stubGlobal('fetch',request)
})
afterEach(()=>vi.unstubAllGlobals())

it('routes only known combinations, without accepting path fragments',async()=>{
  const ref={question:'最近的接收记录',revision:0}
  expect((await askFa(ref,'201-2-mc/MC')).ok).toBe(true)
  expect(request.mock.calls[0][0]).toContain('/201-2-mc/MC/dialogues/ask')
  for(const key of ['101-2/FA','103/FA/../LV','203/MC','unassigned/DR']){
    expect((await askFa(ref,key)).ok).toBe(false)
  }
  expect(request).toHaveBeenCalledTimes(1)
})

it('pins the page, excludes client scope and never sends a model or a query plan', async()=>{
  const ref={thread_id:id,revision:1,question:'  本月产量  ',product:'LV',model:'global',sql:'x'}
  for(const res of [
    await askFa(ref),await renameFa(id,{revision:1,title:'本月'}),await removeFa(id,2),
    await transferFa(id,{sequence:2,batch:'FA12009'}),
  ]) expect(res.ok).toBe(true)
  expect(request.mock.calls.map(([,req])=>req.method)).toEqual(['POST','PATCH','DELETE','POST'])
  for(const [url,options] of request.mock.calls){
    expect(url).toContain('/api/v1/production/insights/103/FA/dialogues/')
    expect(options.headers['X-Dazah-Page-Key']).toBe('production:insights')
    expect(options.cache).toBe('no-store')
  }
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({question:'本月产量',thread_id:id,revision:1})
  expect(request.mock.calls[2][0]).toContain(id+'?revision=2')
})
it('rejects an invalid id, version and empty or overly long questions before fetch',async()=>{
  for(const res of [await askFa({question:' ',revision:0}),await askFa({question:'问'.repeat(2001),revision:0}),
    await renameFa('../',{title:'测试',revision:1}),await removeFa(id,-1)]) expect(res.ok).toBe(false)
  expect(request).not.toHaveBeenCalled()
})
it.each([403,404,409,422,429,502,503,504])('hides upstream error body %s',async status=>{
  request.mockResolvedValueOnce(Response.json({detail:'raw-body'},{status}))
  const result=await askFa({question:'本月产量',revision:0})
  expect(result.ok).toBe(false)
  expect(JSON.stringify(result)).not.toContain('raw-body')
})

it('distinguishes an unavailable warehouse snapshot from a version conflict',async()=>{
  request.mockResolvedValueOnce(Response.json({detail:'raw-body'},{status:424}))
  const res=await askFa({question:'查入库',revision:0},'unassigned/FL')
  expect(res.ok).toBe(false)
  expect(JSON.stringify(res)).toContain('仓储入库')
  expect(JSON.stringify(res)).not.toMatch(/记录已更新|raw-body/)
})
