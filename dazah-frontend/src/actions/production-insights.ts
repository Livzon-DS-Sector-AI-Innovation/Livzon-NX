'use server'

import { getAuthHeaders } from '@/lib/auth'
import { insightPath, INSIGHTS_PAGE_KEY, INSIGHT_QUESTION_LIMIT } from '@/lib/production-workbench'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Schema = components['schemas']

async function post<T>(scope: string, path: 'analyze' | 'review' | 'approve', ref: Schema['Reference'], extra: object = {}) {
  if (!ref || typeof ref.digest !== 'string' || !/^[a-f0-9]{64}$/.test(ref.digest) ||
    !Number.isSafeInteger(ref.revision) || ref.revision < 0) {
    throw new UserFacingError('分析记录无效，请刷新')
  }
  const headers = await getAuthHeaders()
  const response = await fetch(process.env.API_BASE_URL + insightPath(scope) + '/' + path, {
    method: 'POST', headers: { ...headers, 'X-Dazah-Page-Key': INSIGHTS_PAGE_KEY },
    cache: 'no-store', body: JSON.stringify({ digest: ref.digest, revision: ref.revision, ...extra }),
    signal: AbortSignal.timeout(55000),
  })
  const errors: Record<number, string> = {
    403: '当前账号无权执行这项操作',
    404: '事项已失效或不在当前权限范围内，请刷新',
    409: '事项已更新，请刷新后核对',
    422: path === 'analyze' && 'question' in extra && extra.question
      ? '问题未发送。请确认问题针对当前事项，并移除个人信息、密钥或链接。'
      : '请检查填写内容',
    429: '分析请求过于频繁，请稍后再试',
    502: '模型服务或分析结果异常，请重试',
    503: '生产智能分析的内部模型不可用，请联系系统管理员',
    504: '模型响应超时，请稍后再试',
  }
  if (errors[response.status] && (response.status < 500 || path === 'analyze')) {
    throw new UserFacingError(errors[response.status])
  }
  await requireActionResponse(response)
  const payload: { data: T } = await response.json()
  return payload.data
}

export async function analyzeFaInsight(ref: Schema['AnalyzeRequest'], scope = '103/FA') {
  return serverActionResult('production.insights.analyze', async () => {
    const question = ref.question?.trim() ?? ''
    if (question.length > INSIGHT_QUESTION_LIMIT) {
      throw new UserFacingError('单次追问最多 ' + INSIGHT_QUESTION_LIMIT + ' 字')
    }
    return post<Schema['AnalysisResult']>(scope, 'analyze', ref, { question })
  })
}

export async function reviewFaInsight(body: Schema['ReviewRequest'], scope = '103/FA') {
  return serverActionResult('production.insights.review', async () => {
    const { outcome, reason, action } = body.review
    if (!reason?.trim() || (outcome !== '暂时无法确认' && !action?.trim()) ||
        reason.length > 500 || (action?.length ?? 0) > 500) {
      throw new UserFacingError('请填写核实情况和处理结果，每项不超过 500 字')
    }
    return post<Schema['Insight']>(scope, 'review', body, { review: { outcome, reason, action } })
  })
}

export async function approveFaInsight(body: Schema['Reference'], scope = '103/FA') {
  return serverActionResult('production.insights.approve', () => post<Schema['Insight']>(scope, 'approve', body))
}
