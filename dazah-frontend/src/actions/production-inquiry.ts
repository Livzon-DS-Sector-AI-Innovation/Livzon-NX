'use server'

import { getAuthHeaders } from '@/lib/auth'
import { insightPath, INSIGHTS_PAGE_KEY, INSIGHT_QUESTION_LIMIT } from '@/lib/production-workbench'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Schema = components['schemas']

function id(value: string) {
  if (!/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(value)) throw new UserFacingError('对话编号无效')
  return value
}

async function send<T>(scope: string, path: string, method: 'POST' | 'PATCH' | 'DELETE', body?: object): Promise<T> {
  const response = await fetch(process.env.API_BASE_URL + insightPath(scope) + '/dialogues/' + path, {
    method, headers: { ...await getAuthHeaders(), 'X-Dazah-Page-Key': INSIGHTS_PAGE_KEY },
    body: body && JSON.stringify(body), cache: 'no-store', signal: AbortSignal.timeout(90000),
  })
  const messages: Record<number, string> = {
    403: '没有这项操作或数据来源的权限',
    404: '对话不存在或权限已变更',
    409: '记录已更新，请重新打开对话并核对台账',
    422: '请核对日期和批号，问题仅限 当前产品和工段，请勿包含个人信息、凭据或链接',
    424: '仓储入库快照暂不可用，无法核对实际入库。请先检查仓储成品入库同步。',
    429: '请求过于频繁，请稍后再试',
    502: '内部模型暂时无法解析，请换个问法或稍后重试',
    503: '请先绑定可用的生产管理内部模型',
    504: '内部模型响应超时，请稍后再试',
  }
  if (messages[response.status]) throw new UserFacingError(messages[response.status])
  await requireActionResponse(response)
  const payload: { data: T } = await response.json()
  return payload.data
}

export async function askFa(body: Schema['InquiryAsk'], scope = '103/FA') {
  return serverActionResult('production.inquiry.ask', async () => {
    const question = body.question.trim()
    if (!question || question.length > INSIGHT_QUESTION_LIMIT) throw new UserFacingError('请检查问题长度')
    return send<Schema['InquiryDialogue']>(scope, 'ask', 'POST', {
      question, thread_id: body.thread_id ? id(body.thread_id) : null, revision: body.revision,
    })
  })
}

export async function renameFa(thread: string, edit: Schema['InquiryEdit'], scope = '103/FA') {
  return serverActionResult('production.inquiry.rename', () =>
    send<Schema['InquiryHeader']>(scope, id(thread), 'PATCH', { title: edit.title.trim(), revision: edit.revision }))
}

export async function removeFa(thread: string, revision: number, scope = '103/FA') {
  return serverActionResult('production.inquiry.remove', async () => {
    if (!Number.isSafeInteger(revision) || revision < 1) throw new UserFacingError('对话版本无效')
    return send<Schema['InquiryHeader']>(scope, id(thread) + '?revision=' + revision, 'DELETE')
  })
}

export async function transferFa(thread: string, item: Schema['InquiryTransfer'], scope = '103/FA') {
  return serverActionResult('production.inquiry.review', () =>
    send<Schema['Insight']>(scope, id(thread) + '/review', 'POST', { batch: item.batch, sequence: item.sequence }))
}
