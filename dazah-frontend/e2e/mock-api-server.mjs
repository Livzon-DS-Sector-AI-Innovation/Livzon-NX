import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { operationReceipts } from './operation-receipts.mjs'
import { handleFeedbackRequest } from './feedback-api.mjs'
import { handleEnergyRequest } from './energy-api.mjs'
import { handleProductionOverlays } from './production-api.mjs'
import { handleModuleOverlays } from './module-overlays-api.mjs'
import { handleCriticalBusiness } from './critical-business-api.mjs'

const port = Number(process.env.E2E_MOCK_API_PORT || 4100)

const currentUser = {
  id: '00000000-0000-0000-0000-000000000001',
  name: 'CI 测试管理员',
  username: 'ci-admin',
  role: 'admin',
  status: 'active',
  auth_source: 'local',
  email: null,
  mobile: null,
  avatar_url: null,
  employee_no: 'CI-001',
  department: '质量保证',
  position: '测试账号',
  module_codes: [
    'procurement',
    'quality',
    'registration',
    'hr',
    'warehouse',
    'identity',
    'platform',
    'energy',
  ],
}

const simulatedUser = {
  id: '00000000-0000-0000-0000-000000000042',
  name: '采购验收用户',
  username: 'procurement-test',
  employee_no: 'CI-042',
  department: '采购部',
}
const simulationRoles = [
  { id: 'procurement-reader', name: '采购查询员', code: 'procurement_reader', is_system: false, permissions: [] },
  { id: 'supplier-reviewer', name: '供应商审核员', code: 'supplier_reviewer', is_system: false, permissions: [] },
  { id: 'finance-reviewer', name: '财务复核员', code: 'finance_reviewer', is_system: false, permissions: [] },
]

const pendingPurchaseRequest = {
  id: '22222222-2222-2222-2222-222222222222',
  category: 'hardware',
  request_department: '工程设备部',
  request_date: '2026-07-29',
  total_amount: '1280.00',
  status: 'pending_hardware_warehouse',
  items: [],
  approvals: [],
}

const feishuConfig = {
  id: '10000000-0000-0000-0000-000000000001',
  config_name: 'Livzon 助手飞书设置',
  app_id: 'cli_e2e',
  tenant_id: 'default',
  gateway_enabled: true,
  allowed_group_chat_ids: [],
  require_group_mention: true,
  config_version: 2,
  app_secret_configured: true,
  app_secret_masked: '******',
  is_active: true,
  updated_at: '2026-07-31T09:00:00Z',
  updated_by: '00000000-0000-0000-0000-000000000001',
}

const initialLLMConfigs = [
  {
    id: '30000000-0000-0000-0000-000000000001',
    config_name: '现有测试配置',
    config_type: 'text',
    capabilities: ['text', 'document'],
    api_base_url: 'https://existing.example/v1',
    api_key_masked: '******',
    model_name: 'existing-model',
    temperature: 0,
    timeout_seconds: 120,
    is_active: false,
    notes: '用于端到端测试',
    created_at: '2026-08-19T00:00:00Z',
    updated_at: '2026-08-19T00:00:00Z',
  },
]

let llmConfigs = structuredClone(initialLLMConfigs)

function llmDetection(detail = '模型连通正常；已检测到文本和文档能力，模型不接受图片输入') {
  return {
    status: 'ok',
    config_type: 'text',
    capabilities: ['text', 'document'],
    detail,
  }
}

function readJsonBody(request) {
  return new Promise((resolve) => {
    const chunks = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'))
      } catch {
        resolve({})
      }
    })
  })
}

const pendingAgentReplies = new Map()
const agentRuns = new Map()
const trainingRequest = '核对本月培训跟踪并补录缺项'

function runtimeEvent(run, type, data = {}) {
  run.sequence += 1
  return [
    `id: ${run.sequence}`, `event: ${type}`, `data: ${JSON.stringify({
      run_id: run.id, sequence: run.sequence, type, data,
    })}`, '', '',
  ].join('\n')
}

function runtimeSnapshot(run) {
  const { input, streams, ...publicFields } = run
  void input
  void streams
  return publicFields
}

function finishRun(run, answer, metadata) {
  run.status = 'completed'
  run.result = { message: { id: randomUUID(), role: 'assistant', content: answer, metadata } }
  return runtimeEvent(run, 'finished')
}

async function runtimeRequest(request, response) {
  const path = new URL(request.url, 'http://localhost').pathname
  if (/^\/api\/v1\/agent\/sessions\/[a-f0-9-]+\/summarize-title$/.test(path) && request.method === 'POST') {
    response.end(JSON.stringify({ code: 200, data: { title: '供应商资质核对' } }))
    return true
  }
  if (path === '/api/v1/agent/runs' && request.method === 'POST') {
    const input = await readJsonBody(request)
    const run = {
      id: randomUUID(), session_id: input.session_id ?? randomUUID(), status: 'queued',
      version: 0, sequence: 0, created_at: new Date().toISOString(), input,
      streams: new Set(), result: null, fault_code: null, interaction: null,
    }
    if (input.message === '创建模拟采购申请草稿') {
      run.status = 'waiting_confirmation'
      run.interaction = {
        id: randomUUID(), revision: 1, kind: 'business_write',
        expires_at: new Date(Date.now() + 180_000).toISOString(),
        editable_fields: { request_department: '生产部', request_date: '2026-12-20',
          'items.0.quantity': '12', 'items.0.unit_price': '16.50', 'items.0.purpose': '日常领用' },
        payload: {
          payload_hash: 'c'.repeat(64), operation: 'procurement.create_purchase_draft',
          summary: '创建采购申请草稿', page_name: '办公用品采购申请', effect: '确认后创建采购草稿。',
          arguments: { request_department: '生产部', request_date: '2026-12-20',
            items: [{ product_name: '记录本', quantity: '12', unit: '本', unit_price: '16.50', purpose: '日常领用' }] },
        },
      }
    }
    if (input.message === trainingRequest) {
      run.status = 'waiting_confirmation'
      run.interaction = {
        id: randomUUID(), revision: 1, kind: 'business_write',
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        payload: {
          payload_hash: 'a'.repeat(64), operation: 'hr.backfill_monthly_training',
          summary: '缺跟踪记录 1 项', arguments: { 待补录: '培训确认测试' },
        },
      }
    }
    if (input.replenishment) {
      run.status = 'waiting_confirmation'
      run.interaction = {
        id: randomUUID(), revision: 1, kind: 'purchase',
        expires_at: new Date(Date.now() + 60_000).toISOString(),
        payload: { payload_hash: 'a'.repeat(64), summary: '建议补货 2 kg', effect: '提交采购申请，由业务审批人审批。' },
      }
    }
    agentRuns.set(run.id, run)
    response.statusCode = 202
    response.end(JSON.stringify(runtimeSnapshot(run)))
    return true
  }
  if (path === '/api/v1/agent/runs') {
    response.end(JSON.stringify({ items: Array.from(agentRuns.values()).reverse().map(runtimeSnapshot) }))
    return true
  }
  const match = path.match(/^\/api\/v1\/agent\/runs\/([^/]+)(.*)$/)
  if (!match) return false
  const [, id, suffix] = match
  const run = agentRuns.get(id)
  if (!run) {
    response.statusCode = 404
    response.end('{}')
    return true
  }
  if (suffix === '/cancel') {
    run.status = 'cancelled'
    for (const stream of run.streams) stream.end()
  } else if (suffix === '/steering' && request.method === 'POST') {
    const instruction = await readJsonBody(request)
    if (run.status !== 'running' || run.steering_status !== 'available'
      || instruction.expected_version !== run.version) {
      response.statusCode = 409
      response.end(JSON.stringify({ detail: { error_code: 'AGENT_STEERING_VERSION' } }))
      return true
    }
    run.version += 1
    run.steering_status = 'pending'
    response.statusCode = 202
    response.end(JSON.stringify(runtimeSnapshot(run)))
    const accepted = runtimeEvent(run, 'steering_queued', { version: run.version })
    const applied = runtimeEvent(run, 'steering_applied', { version: ++run.version })
    run.steering_status = 'unavailable'
    const closed = runtimeEvent(run, 'steering_closed', { version: ++run.version })
    const finished = finishRun(run, `已按补充条件核对：${instruction.text}`)
    for (const stream of run.streams) stream.end(accepted + applied + closed + finished)
    return true
  } else if (suffix.endsWith('/revisions')) {
    const patch = await readJsonBody(request)
    const card = run.interaction
    if (run.input.message !== '创建模拟采购申请草稿' || !card || patch.revision !== 1
      || patch.payload_hash !== card.payload.payload_hash || suffix !== '/interactions/' + card.id + '/revisions'
      || Object.keys(patch.changes).join() !== 'items.0.quantity' || patch.choice) {
      response.statusCode = 409
      response.end('{}')
      return true
    }
    const quantity = patch.changes['items.0.quantity']
    if (quantity === '999') {
      response.statusCode = 422
      response.end('{}')
      return true
    }
    card.id = randomUUID()
    card.revision++
    card.payload.payload_hash = 'd'.repeat(64)
    card.payload.arguments.items[0].quantity = quantity
    card.editable_fields['items.0.quantity'] = quantity
    card.payload.revised_fields = ['items.0.quantity']
    run.version++
    runtimeEvent(run, 'waiting_confirmation')
  } else if (suffix.endsWith('/decisions')) {
    const decision = await readJsonBody(request)
    if (run.input.message === '创建模拟采购申请草稿' && decision.choice === 'confirm'
      && decision.revision === 2 && decision.payload_hash === 'd'.repeat(64)
      && suffix === '/interactions/' + run.interaction.id + '/decisions') {
      finishRun(run, '已创建草稿，记录本数量 ' + run.interaction.payload.arguments.items[0].quantity + ' 本。')
      run.interaction = null
    }
    if (decision.choice === 'confirm' && decision.revision === 1 && decision.payload_hash === 'a'.repeat(64)) {
      if (run.input.message === trainingRequest) finishRun(run, '已完成培训补录，新增 1 条跟踪记录。')
      else {
        run.status = 'waiting_approval'
        run.result = { purchase_request_id: randomUUID() }
      }
      run.interaction = null
    }
  } else if (suffix === '/events') {
    response.setHeader('Content-Type', 'text/event-stream')
    response.setHeader('Cache-Control', 'no-cache, no-transform')
    run.streams.add(response)
    response.on('close', () => run.streams.delete(response))
    const message = run.input.message ?? ''
    const cursor = Number(request.headers['last-event-id'] ?? 0)
    if (run.input.message === trainingRequest || run.input.message === '创建模拟采购申请草稿') {
      response.end(runtimeEvent(run, run.status === 'completed' ? 'finished' : 'waiting_confirmation'))
      return true
    }
    if (message === '下月用电预测验收') {
      response.end(finishRun(run, '已按三个完整月统计估算。', { query_sources: [{
        operation: 'energy.get_electricity_forecast', label: '用电预测', result_kind: 'statistics',
        rows_returned: 1, rows_presented: 1, total: 1, page: 1, page_size: 12, has_more: false,
        metrics: [{ kind: 'forecast', month: '2027-01-01', through: '2026-11-30',
          version: 'daily-mean-v1', source: '日用量第6列', unit: 'kWh', status: 'complete',
          expected: 3, valid: 3, issues: [], missing_dates: [], generated_at: '2026-12-17T00:00:00Z',
          revision: randomUUID(), values: { 预测用电量: 310, 回测MAE: 5 } }],
      }] }))
      return true
    }
    if (message.startsWith('运行中补充指令验收 ')) {
      run.status = 'running'
      run.steering_status = 'available'
      run.version = 2
      response.write(runtimeEvent(run, 'steering_opened', { version: run.version }))
      return true
    }
    if (message.includes('停止生成测试')) {
      run.status = 'running'
      response.write(runtimeEvent(run, 'thinking'))
      return true
    }
    if (message.includes('断线恢复测试')) {
      if (!cursor) {
        run.status = 'running'
        response.end(runtimeEvent(run, 'thinking'))
      } else {
        response.end(finishRun(run, '断线后已恢复任务回复'))
      }
      return true
    }
    if (message.startsWith('执行步骤验收 ')) {
      run.status = 'running'
      run.progress = []
      const step = (step_id, status, text) => {
        const data = { step_id, stage: 'query', status, text, sequence: run.sequence + 1 }
        const index = run.progress.findIndex(existing => existing.step_id === step_id)
        if (index < 0) run.progress.push(data)
        else run.progress[index] = data
        response.write(runtimeEvent(run, 'agent_progress', data))
      }
      step('query-1', 'started', '正在查询供应商台账。')
      pendingAgentReplies.set(message, () => {
        step('query-1', 'failed', '供应商台账暂不可用。')
        step('query-2', 'started', '正在查询合同台账。')
        step('query-2', 'completed', '合同台账返回 1 条记录。')
        response.end(finishRun(run, '已汇总现有证据。'))
      })
      response.on('close', () => pendingAgentReplies.delete(message))
      return true
    }
    if (message.includes('长回复滚动测试')) {
      const paragraphs = Array.from({ length: 32 }, (_, index) => `第 ${index + 1} 段测试内容\n\n`).join('')
      const firstPart = '分段长回复\n\n' + paragraphs
      run.status = 'running'
      response.write(runtimeEvent(run, 'text_delta', { text: firstPart }))
      pendingAgentReplies.set(message, () => response.end(finishRun(run, firstPart + '这是回复的最后一段。')))
      response.on('close', () => pendingAgentReplies.delete(message))
      return true
    }
    if (message === '帮我处理库存不足') {
      const summary = '采购周期和目标库存会影响补货量。'
      const options = [
        { title: '保守补货', description: '先补齐安全库存' },
        { title: '均衡补货', description: '按需求和采购周期计算' },
        { title: '集中补货', description: '覆盖较长需求周期' },
      ]
      const answer = summary + '\n\n' + options.map(
        ({ title, description }, index) => `${index + 1}. ${title}：${description}`,
      ).join('\n')
      response.end(finishRun(run, answer, { clarification: { summary, options } }))
      return true
    }
    const count = run.input.attachments?.length
    response.end(finishRun(run, count ? `已分析 ${count} 个附件` : '助手关键流程测试完成'))
    return true
  }
  response.end(JSON.stringify(runtimeSnapshot(run)))
  return true
}

const pageBusinessRequests = new Map()
const ledgerLastWrites = new Map()
const ledgerDeleted = new Set()
const recordOperation = operationReceipts()
const localLoginFailures = new Map([['fixture-maintenance', 503], ['fixture-rate-limit', 429]])
const logoutFixtures = new Map([
  ['logout-from-nav', { pageToken: 'page-query', source: 'feishu' }],
  ['logout-from-no-access', { pageToken: 'restricted' }],
  ['logout-legacy', { pageToken: 'page-query', failOnce: true }],
])
const logoutAttempts = new Set()
const revokedLogoutTokens = new Set()
const identityReads = new Map()
const initialSession = {
  id: 'b81e8229-7a00-4548-81cc-9a055a462965',
  title: '飞书历史会话',
  channel: 'feishu',
  status: 'active',
  pinned: false,
  history_archived: false,
  title_customized: false,
  title_generated: false,
  message_count: 2,
  pending_confirmation_count: 0,
  last_message_preview: '历史恢复内容',
  created_at: '2026-07-31T08:00:00Z',
  updated_at: '2026-07-31T08:05:00Z',
}
let historyItem = { ...initialSession }
let archivedItems = []
const initialMemory = { enabled: false, ceiling: 'auto', mode: 'auto', effective_mode: 'disabled', items: [], version: 1 }
let memory = { ...initialMemory }

const server = createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json; charset=utf-8')
  if (recordOperation(request, response)) return
  if (await handleFeedbackRequest(request, response)) return
  const authorization = request.headers.authorization || ''
  const sessionToken = authorization.replace('Bearer ', '')
  const logoutFixture = logoutFixtures.get(sessionToken.split(':', 1)[0])
  const pageTestToken = logoutFixture?.pageToken ?? sessionToken
  if (request.url?.startsWith('/api/v1/__test/identity-reads?')) {
    const token = new URL(request.url, 'http://localhost').searchParams.get('token')
    response.end(JSON.stringify(identityReads.get(token) ?? []))
    return
  }
  if (request.url === '/api/v1/identity/me' && sessionToken.startsWith('session-check-')) {
    const reads = identityReads.get(sessionToken) ?? []
    reads.push(request.headers['x-dazah-page-path'] ?? null)
    identityReads.set(sessionToken, reads)
    if (sessionToken.startsWith('session-check-restricted:') && reads.length === 1) {
      response.writeHead(503).end(JSON.stringify({ message: 'fixture identity service unavailable' }))
      return
    }
  }
  if (request.method === 'GET' && request.url === '/api/v1/identity/auth/logout') {
    response.writeHead(302, { Location: '/auth/logout' }).end()
    return
  }
  if (request.method === 'POST' && request.url === '/api/v1/identity/auth/session/logout' && logoutFixture) {
    if (logoutFixture.failOnce && !logoutAttempts.has(sessionToken)) {
      logoutAttempts.add(sessionToken)
      response.writeHead(503).end(JSON.stringify({ message: 'fixture temporarily unavailable' }))
    } else {
      revokedLogoutTokens.add(sessionToken)
      response.writeHead(204).end()
    }
    return
  }
  if (request.url === '/api/v1/identity/me' && revokedLogoutTokens.has(sessionToken)) {
    response.writeHead(401).end(JSON.stringify({ message: 'fixture session revoked' }))
    return
  }
  if (request.method === 'POST' && request.url === '/api/v1/identity/auth/local/login') {
    const { username, password } = await readJsonBody(request)
    if (username === 'local-login-fixture' && password === 'fixture-success') {
      response.end(JSON.stringify({ data: { access_token: 'page-query' } }))
    } else {
      response.statusCode = username === 'local-login-fixture' ? (localLoginFailures.get(password) ?? 401) : 401
      response.end(JSON.stringify({ detail: 'synthetic-op-error' }))
    }
    return
  }
  if (await handleCriticalBusiness(request, response, pageTestToken, currentUser)) return
  if (handleModuleOverlays(request, response, pageTestToken)) return
  if (handleProductionOverlays(request, response, pageTestToken)) return
  if (await handleEnergyRequest(request, response, pageTestToken)) return
  if (pageTestToken.startsWith('page-') && request.url?.startsWith('/api/v1/procurement/')) {
    pageBusinessRequests.set(pageTestToken, (pageBusinessRequests.get(pageTestToken) || 0) + 1)
    const pathname = request.url.split('?')[0]
    const key = `${pageTestToken}:${pathname}`
    pageBusinessRequests.set(key, (pageBusinessRequests.get(key) || 0) + 1)
  }
  if (pageTestToken.startsWith('ledger-') && request.url?.startsWith('/api/v1/quality/')) {
    pageBusinessRequests.set(pageTestToken, (pageBusinessRequests.get(pageTestToken) || 0) + 1)
  }
  if (request.url?.startsWith('/__test/page-requests?')) {
    const params = new URL(request.url, 'http://localhost').searchParams
    const token = params.get('token')
    const path = params.get('path')
    response.end(JSON.stringify({ count: pageBusinessRequests.get(path ? `${token}:${path}` : token) || 0 }))
    return
  }
  if (request.url?.startsWith('/__test/ledger-write?')) {
    const token = new URL(request.url, 'http://localhost').searchParams.get('token')
    response.end(JSON.stringify(ledgerLastWrites.get(token) || null))
    return
  }

  if (request.url === '/health') {
    response.end(JSON.stringify({ status: 'ok' }))
    return
  }

  if (request.method === 'POST' && request.url === '/__test/llm-reset') {
    llmConfigs = structuredClone(initialLLMConfigs)
    response.writeHead(204).end()
    return
  }

  if (request.method === 'POST' && request.url === '/__test/agent-reset-history') {
    memory = { ...initialMemory }
    historyItem = { ...initialSession }
    archivedItems = []
    response.end('{}')
    return
  }

  if (request.method === 'POST' && request.url === '/__test/agent-seed-archives') {
    archivedItems = ['库存核查', '培训记录', '生产日报'].map((title, index) => ({
      ...initialSession, id: '5db0d234-9935-48f1-839a-d775cd13236' + index,
      title, history_archived: true, channel: 'web',
    }))
    response.end('{}')
    return
  }

  if (request.method === 'POST' && request.url === '/__test/agent-finish-reply') {
    const { message } = await readJsonBody(request)
    const finish = pendingAgentReplies.get(message)
    if (!finish) {
      response.statusCode = 404
      response.end()
      return
    }
    pendingAgentReplies.delete(message)
    finish()
    response.end()
    return
  }

  if (pageTestToken === 'impersonation-admin') {
    if (request.url === '/api/v1/identity/admin/roles') {
      response.end(JSON.stringify({ code: 200, data: simulationRoles }))
      return
    }
    if (request.url?.startsWith('/api/v1/identity/admin/impersonation/targets')) {
      const params = new URL(request.url, 'http://localhost').searchParams
      const keyword = params.get('keyword') || ''
      const roleId = params.get('role_id')
      const roles = simulationRoles.slice(0, 2).map(({ id, name }) => ({ id, name }))
      const matchingKeyword = [simulatedUser.name, simulatedUser.username, simulatedUser.employee_no]
        .some(value => value.includes(keyword))
      const items = matchingKeyword && (!roleId || roles.some(role => role.id === roleId))
        ? [{ ...simulatedUser, roles }] : []
      if (items.length && keyword === simulatedUser.username && roleId === roles[0].id) {
        const earlierUsers = Array.from({ length: 20 }, (_, index) => ({
          ...simulatedUser, roles, id: `pagination-user-${index}`,
          name: `分页验收用户 ${index + 1}`, username: `${keyword}-${index + 1}`,
        }))
        items.unshift(...earlierUsers)
      }
      const offset = Number(params.get('offset') || 0)
      const limit = Number(params.get('limit') || 20)
      response.end(JSON.stringify({ code: 200, data: { items: items.slice(offset, offset + limit), total: items.length } }))
      return
    }
  }
  if (request.url?.split('?')[0] === '/api/v1/identity/auth/login' && request.method === 'GET') {
    response.statusCode = 503
    response.end()
    return
  }

  if (request.url === '/api/v1/identity/auth/impersonation/start' && request.method === 'POST') {
    const payload = await readJsonBody(request)
    if (!request.headers.cookie?.includes('auth_token=impersonation-admin') || payload.target_id !== simulatedUser.id) {
      response.statusCode = 403
      response.end(JSON.stringify({ message: '无权开始模拟' }))
      return
    }
    response.setHeader('Set-Cookie', 'impersonation_token=impersonation-procurement; HttpOnly; SameSite=Lax; Path=/')
    response.end(JSON.stringify({ code: 200, data: { expires_at: new Date(Date.now() + 1800000).toISOString() } }))
    return
  }
  if (request.url === '/api/v1/identity/auth/impersonation/exit' && request.method === 'POST') {
    response.setHeader('Set-Cookie', 'impersonation_token=; Max-Age=0; Path=/')
    response.end(JSON.stringify({ code: 200, data: { administrator_restored: true } }))
    return
  }

  const annualPlanTest = ['annual-plan-read', 'annual-plan-import-revoked', 'annual-plan-writes'].includes(pageTestToken)
  if (request.url?.startsWith('/api/v1/identity/me')) {
    if (annualPlanTest) {
      response.end(JSON.stringify({ code: 200, data: { ...currentUser, role: 'user', module_codes: ['hr'],
        page_permission_rollouts: { hr: 'enforced' },
        page_permissions: [{ page_key: 'hr:training:annual-plan', module_code: 'hr',
          permissions: ['access', 'query', 'operate'],
          sensitive_actions: pageTestToken === 'annual-plan-import-revoked' ? ['bulk_import'] : pageTestToken === 'annual-plan-writes' ? ['delete'] : [],
          source: 'user', data_scope: { scope_type: 'all' } }],
      } }))
      return
    }
    if (pageTestToken === 'impersonation-procurement') {
      response.end(JSON.stringify({ code: 200, data: {
        ...currentUser, ...simulatedUser, role: 'user', module_codes: ['procurement'],
        page_permissions: [{ page_key: 'purchasing:supplier', module_code: 'procurement',
          permissions: ['access', 'query'], sensitive_actions: [], source: 'user',
          data_scope: { scope_type: 'not_applicable' } }],
        impersonation: { expires_at: new Date(Date.now() + 1800000).toISOString() },
      } }))
      return
    }
    if (pageTestToken === 'ordinary-admin-feedback') {
      response.end(JSON.stringify({ code: 200, data: { ...currentUser, roles: ['ordinary_admin'] } }))
      return
    }
    if (pageTestToken === 'admin-no-page-grants') {
      response.end(JSON.stringify({ code: 200, data: { ...currentUser,
        module_codes: [], page_permissions: [],
        page_permission_rollouts: { procurement: 'enforced', quality: 'enforced' },
      } }))
      return
    }
    if (pageTestToken.startsWith('ledger-')) {
      const write = ['ledger-create', 'ledger-delete'].includes(pageTestToken)
      const permissions = write ? ['access', 'query', 'operate'] : pageTestToken === 'ledger-query' ? ['access', 'query']
        : pageTestToken === 'ledger-access' ? ['access'] : []
      response.end(JSON.stringify({ code: 200, data: { ...currentUser, role: 'user',
        module_codes: ['quality'], page_permission_rollouts: { quality: 'enforced' },
        page_permissions: [{ page_key: 'quality:deviations:deviation-ledger', module_code: 'quality', permissions,
          sensitive_actions: pageTestToken === 'ledger-delete' ? ['delete'] : [], source: 'user', data_scope: { scope_type: 'all' } }],
      } }))
      return
    }
    if (pageTestToken === 'energy-report-reader' || pageTestToken === 'energy-retired-entry-grant') {
      const entry = pageTestToken === 'energy-retired-entry-grant'
      response.end(JSON.stringify({ code: 200, data: { ...currentUser, role: 'user',
        module_codes: ['energy'], page_permission_rollouts: { energy: 'enforced' },
        page_permissions: [{
          page_key: entry ? 'energy:entry' : 'energy:reports', module_code: 'energy',
          permissions: entry ? ['access', 'query', 'operate'] : ['access', 'query'],
          sensitive_actions: [], source: 'user', data_scope: { scope_type: 'not_applicable' },
        }],
      } }))
      return
    }
    if (pageTestToken.startsWith('page-')) {
      const canNavigate = pageTestToken.startsWith('page-access-navigation-')
      const permissions = pageTestToken === 'page-query' ? ['access', 'query']
        : pageTestToken === 'page-access' || canNavigate ? ['access'] : []
      response.end(JSON.stringify({ code: 200, data: { ...currentUser, role: 'user',
        auth_source: logoutFixture?.source ?? currentUser.auth_source,
        module_codes: pageTestToken === 'page-query' ? [] : ['procurement'], page_permission_rollouts: { procurement: 'enforced' },
        page_permissions: [
          { page_key: 'purchasing:supplier', module_code: 'procurement', permissions,
            sensitive_actions: [], source: 'user', data_scope: { scope_type: 'not_applicable' } },
          ...(canNavigate ? [{ page_key: 'purchasing:order', module_code: 'procurement', permissions: ['access', 'query'],
            sensitive_actions: [], source: 'user', data_scope: { scope_type: 'not_applicable' } }] : []),
        ],
      } }))
      return
    }
    if (authorization.includes('invalid-session')) {
      response.statusCode = 401
      response.end(JSON.stringify({ code: 401, message: 'authentication required', data: null }))
      return
    }

    const user = pageTestToken.includes('restricted')
      ? { ...currentUser, role: 'user', module_codes: [] }
      : authorization.includes('procurement-only')
        ? { ...currentUser, role: 'user', module_codes: ['procurement'],
          page_permission_rollouts: { procurement: 'enforced' },
          page_permissions: [{ page_key: 'purchasing:supplier', module_code: 'procurement',
            permissions: ['access', 'query'], sensitive_actions: [], source: 'user',
            data_scope: { scope_type: 'not_applicable' } }] }
        : currentUser
    response.end(JSON.stringify({ code: 200, message: 'success', data: user }))
    return
  }

  if (annualPlanTest) {
    const pathname = request.url?.split('?')[0]
    if (request.method === 'GET' && pathname === '/api/v1/hr/annual-training-plans') {
      const data = pageTestToken === 'annual-plan-writes'
        ? [{ id: 'fixture-plan', department: '公司', plan_level: '公司级', year: new Date().getFullYear() }]
        : []
      response.end(JSON.stringify({ code: 200, data, meta: { total: data.length, page: 1, page_size: 200 } }))
      return
    }
    if (request.method === 'GET' && pathname === '/api/v1/hr/training/departments') {
      response.end(JSON.stringify({ code: 200, data: ['质量部'] }))
      return
    }
    if (pageTestToken === 'annual-plan-writes' && request.method === 'POST' && pathname === '/api/v1/hr/annual-training-plans') {
      request.resume()
      response.statusCode = 409
      response.end(JSON.stringify({
        code: 409, message: '检测到重复年度计划', detail: { error_code: 'HR_ANNUAL_PLAN_DUPLICATE' },
      }))
      return
    }
    if (pageTestToken === 'annual-plan-writes' && request.method === 'DELETE' && pathname === '/api/v1/hr/annual-training-plans/fixture-plan') {
      response.statusCode = 403
      response.end(JSON.stringify({ code: 403, message: '未获得当前高风险业务动作授权' }))
      return
    }
    if (request.method === 'POST' && pathname === '/api/v1/hr/annual-training-plans/import') {
      request.resume()
      response.statusCode = 403
      response.end(JSON.stringify({ code: 403, message: '未获得当前高风险业务动作授权' }))
      return
    }
  }

  if (pageTestToken.startsWith('ledger-') && request.url?.startsWith('/api/v1/quality/deviations')) {
    if (request.url.includes('/reporter-options')) {
      response.end(JSON.stringify({ code: 200, data: [{ open_id: 'test-reporter', name: '王报告', department: '质量部' }], meta: { total: 1, page: 1, page_size: 50 } }))
      return
    }
    if (request.method === 'POST') {
      const body = await readJsonBody(request)
      ledgerLastWrites.set(pageTestToken, body)
      if (request.url.endsWith('/batch-delete')) {
        ledgerDeleted.add(pageTestToken)
        response.end(JSON.stringify({ code: 200, data: { deleted: body.ids.length, failed: [] } }))
      } else {
        response.end(JSON.stringify({ code: 200, data: { id: '00000000-0000-0000-0000-000000000010', code: 'PC-CREATED' } }))
      }
      return
    }
    if (pageTestToken === 'ledger-delete' && !ledgerDeleted.has(pageTestToken)) {
      response.end(JSON.stringify({ code: 200, data: [{ id: '00000000-0000-0000-0000-000000000011', deviation_code: 'PC-BATCH', title: '测试偏差', status: 'draft' }], meta: { total: 1, page: 1, page_size: 20 } }))
      return
    }
    response.end(JSON.stringify({ code: 200, data: [], meta: { total: 0, page: 1, page_size: 20 } }))
    return
  }

  if (authorization === 'Bearer assignment-layout-admin') {
    const roles = Array.from({ length: 12 }, (_, index) => ({
      id: `role-${index + 1}`, name: `测试角色 ${index + 1}`, code: `test_role_${index + 1}`,
      description: index === 11
        ? '可以查看质量管理模块中的偏差记录、调查报告和供应商资料，并按授权范围维护审核记录。'.repeat(2)
        : '用于核对角色列表与授权表单布局。',
      is_system: false, permissions: [], grant_version: 1,
    }))
    const departments = Array.from({ length: 12 }, (_, index) => ({
      feishu_department_id: `dept-${index + 1}`, name: `测试部门 ${index + 1}`, parent_feishu_department_id: null,
    }))
    roles.push({ id: 'role-ordinary-admin', name: '普通管理员', code: 'ordinary_admin',
      description: '', is_system: true, permissions: [], grant_version: 1 })
    roles.push({ id: 'role-super-admin', name: '系统管理员', code: 'super_admin',
      description: '', is_system: true, permissions: [], grant_version: 1 })
    if (request.url === '/api/v1/identity/admin/roles' || request.url === '/api/v1/identity/departments') {
      response.end(JSON.stringify({ code: 200, data: request.url.endsWith('/roles') ? roles : departments }))
      return
    }
  }

  if (authorization === 'Bearer effective-admin') {
    const role = { id: 'role-effective', name: '员工查看角色', code: 'employee_reader', is_system: false, permissions: [], grant_version: 1 }
    if (request.url?.startsWith('/api/v1/identity/admin/users')) {
      const userId = '00000000-0000-0000-0000-000000000003'
      const data = request.url.endsWith('/page-permissions') ? {
        user_id: userId, grant_version: 1, user_grants: [], role_baseline: [],
        grants: [{ page_key: 'hr:employees', module_code: 'hr', permissions: ['access', 'query'],
          sensitive_actions: [], source: 'role', source_role_names: [role.name], data_scope: { scope_type: 'all' } }],
        definitions: [{ page_key: 'hr:employees', module_code: 'hr', page_name: '员工管理', route_path: '/hr/employee-management', sensitive_actions: [], supported_scope_types: ['all'] }],
      } : { total: 1, items: [{ id: userId, name: '权限测试员工', department: '质量保证', position: '专员', status: 'active', grant_version: 1, roles: [role] }] }
      response.end(JSON.stringify({ code: 200, data }))
      return
    }
    if (request.url?.startsWith('/api/v1/identity/admin/roles') || request.url?.startsWith('/api/v1/identity/departments')) {
      response.end(JSON.stringify({ code: 200, data: request.url.includes('/roles') ? [role] : [] }))
      return
    }
  }

  if (authorization === 'Bearer matrix-admin' && request.url === '/api/v1/identity/departments') {
    response.end(JSON.stringify({ code: 200, data: [] }))
    return
  }

  if (authorization === 'Bearer matrix-admin' && request.url?.startsWith('/api/v1/identity/admin/roles')) {
    if (request.url.endsWith('/page-permissions/preview')) {
      response.end(JSON.stringify({ code: 200, data: {
        role_id: 'role-matrix', grant_version: 1, member_count: 2, affected_user_count: 1,
        expanded_user_count: 1, restricted_user_count: 0, mixed_user_count: 0, users_with_overrides: 0,
      } }))
      return
    }
    if (request.url.endsWith('/page-permissions')) {
      if (request.method === 'PUT') {
        response.statusCode = 409
        response.end(JSON.stringify({ message: '授权版本冲突，请刷新后重试' }))
      } else {
        const definitions = [
          ['production', '生产批次'], ['equipment', '设备台账'], ['energy', '能源数据'],
          ['safety', '安全检查'], ['research', '研发项目'], ['registration', '注册项目'],
          ['quality', '偏差记录'], ['administration', '行政管理'], ['hr', '员工管理'],
          ['warehouse', '库存清单'], ['procurement', '采购申请'],
        ].map(([module_code, page_name]) => ({ module_code, page_name, page_key: `${module_code}:test`,
          route_path: `/${module_code}/test`, supported_scope_types: ['not_applicable'], sensitive_actions: module_code === 'production'
            ? [{ key: 'delete', name: '作废生产批次', description: '作废批次记录', category: 'destructive' }] : [] }))
        const qualityPages = [
          ['quality:deviations:ledger', '偏差记录', '/quality/deviations/ledger'],
          ['quality:deviations:investigation', '偏差调查', '/quality/deviations/investigation'],
          ['quality:inspection:results', '检验结果', '/quality/inspection/results'],
        ].map(([page_key, page_name, route_path]) => ({
          module_code: 'quality', page_key, page_name, route_path, supported_scope_types: ['all', 'department_tree'],
          sensitive_actions: page_key.endsWith(':ledger')
            ? [{ key: 'void', name: '作废偏差记录', description: '作废已登记的偏差记录', category: 'destructive' }] : [],
        }))
        await new Promise((resolve) => setTimeout(resolve, 600))
        response.end(JSON.stringify({ code: 200, data: { role_id: 'role-matrix', grant_version: 1,
          definitions: definitions.flatMap((definition) => definition.module_code === 'quality' ? qualityPages : [definition]),
          grants: [{ page_key: 'quality:deviations:ledger', module_code: 'quality', source: 'role',
            permissions: ['access', 'query'], data_scope: { scope_type: 'all' } }],
        } }))
      }
    } else {
      response.end(JSON.stringify({ code: 200, data: [{ id: 'role-matrix', name: '页面授权测试角色',
        code: 'matrix_role', is_system: false, permissions: [], grant_version: 1 }] }))
    }
    return
  }

  if (request.url === '/api/v1/llm/configs' && request.method === 'GET') {
    response.end(JSON.stringify(llmConfigs))
    return
  }

  if (request.url === '/api/v1/llm/configs/modules/production' && request.method === 'GET') {
    response.end(JSON.stringify({ status: 'unbound', config_id: null, eligible_ids: [] }))
    return
  }

  if (request.url === '/api/v1/llm/configs/probe' && request.method === 'POST') {
    const body = await readJsonBody(request)
    if (String(body.api_base_url || '').includes('fail.example')) {
      response.statusCode = 400
      response.end(JSON.stringify({ detail: '模拟连通性失败' }))
      return
    }
    response.end(JSON.stringify({
      ...llmDetection(
        body.probe_type === 'url'
          ? 'API URL 与密钥连通正常'
          : undefined,
      ),
      probe_type: body.probe_type,
    }))
    return
  }

  if (request.url === '/api/v1/llm/configs/test' && request.method === 'POST') {
    if (!llmConfigs.some((config) => config.is_active)) {
      response.statusCode = 404
      response.end(JSON.stringify({ detail: '没有已激活的 LLM 配置' }))
      return
    }
    response.end(JSON.stringify(llmDetection('模型连接正常')))
    return
  }

  if (request.url === '/api/v1/llm/configs' && request.method === 'POST') {
    const body = await readJsonBody(request)
    if (body.is_active) {
      llmConfigs = llmConfigs.map((config) => ({ ...config, is_active: false }))
    }
    const now = new Date().toISOString()
    const config = {
      ...body,
      id: '30000000-0000-0000-0000-000000000002',
      config_type: 'unknown',
      capabilities: [],
      api_key_masked: '******',
      created_at: now,
      updated_at: now,
    }
    delete config.api_key
    llmConfigs.unshift(config)
    response.statusCode = 201
    response.end(JSON.stringify(config))
    return
  }

  const llmConfigMatch = request.url?.match(
    /^\/api\/v1\/llm\/configs\/([^/]+)(\/test)?$/,
  )
  if (llmConfigMatch && request.method === 'POST' && llmConfigMatch[2]) {
    const config = llmConfigs.find((item) => item.id === llmConfigMatch[1])
    if (!config) {
      response.statusCode = 404
      response.end(JSON.stringify({ detail: 'Config not found' }))
      return
    }
    config.config_type = 'text'
    config.capabilities = ['text', 'document']
    response.end(JSON.stringify(llmDetection('已重新检测模型能力')))
    return
  }

  if (llmConfigMatch && request.method === 'PUT' && !llmConfigMatch[2]) {
    const body = await readJsonBody(request)
    if (body.is_active) {
      llmConfigs = llmConfigs.map((config) => ({ ...config, is_active: false }))
    }
    const index = llmConfigs.findIndex((item) => item.id === llmConfigMatch[1])
    if (index < 0) {
      response.statusCode = 404
      response.end(JSON.stringify({ detail: 'Config not found' }))
      return
    }
    const updated = {
      ...llmConfigs[index],
      ...body,
      updated_at: new Date().toISOString(),
    }
    delete updated.api_key
    llmConfigs[index] = updated
    response.end(JSON.stringify(updated))
    return
  }

  if (llmConfigMatch && request.method === 'DELETE' && !llmConfigMatch[2]) {
    llmConfigs = llmConfigs.filter((item) => item.id !== llmConfigMatch[1])
    response.statusCode = 204
    response.end()
    return
  }

  if (await runtimeRequest(request, response)) return

  if (request.url === '/api/v1/agent/memory/personal') {
    if (request.method === 'POST') {
      const input = await readJsonBody(request)
      if (input.version !== memory.version) {
        response.writeHead(409).end()
        return
      }
      if (input.action === 'clear') memory = { ...initialMemory, version: memory.version }
      else if (['auto', 'paused', 'explicit_only'].includes(input.action)) {
        memory.enabled = true
        memory.mode = input.action
        memory.effective_mode = input.action === 'paused' ? 'disabled' : input.action
      } else {
        memory.items = memory.items.filter(item => item.id !== input.item_id)
        if (input.action !== 'forget') memory.items.unshift({
          id: input.item_id || randomUUID(), text: input.text, kind: input.kind, source: 'manual', updated_at: new Date().toISOString(),
        })
      }
      memory.version++
    }
    response.end(JSON.stringify(memory))
    return
  }
  if (request.method === 'POST' && request.url === '/api/v1/agent/memory/search') {
    const { query } = await readJsonBody(request)
    const session = archivedItems.find(item => item.title === '培训记录' && !item.deleted)
    response.end(JSON.stringify({
      mode: query === '员工进修' ? 'expanded' : 'local',
      items: session && query === '员工进修' ? [{
        session_id: session.id, title: session.title, matches: ['培训'],
        message_id: 'ce84ce92-69e0-48ee-a3c6-811a834af00c', text: '整理培训提纲及考核要点', created_at: new Date().toISOString(),
      }] : [],
    }))
    return
  }
  if (request.url?.startsWith('/api/v1/agent/memory/references/')) {
    response.end(JSON.stringify([{
      message_id: 'ce84ce92-69e0-48ee-a3c6-811a834af00c', text: '整理培训提纲及考核要点', created_at: new Date().toISOString(),
    }]))
    return
  }

  if (request.url === '/api/v1/agent/sessions/organize' && request.method === 'POST') {
    const { session_ids, action, name } = await readJsonBody(request)
    if (action === 'delete') {
      const targets = [historyItem, ...archivedItems].filter(item =>
        item.history_archived && !item.deleted && session_ids.includes(item.id))
      if (!targets.length || targets.length !== session_ids.length) {
        response.writeHead(409).end()
        return
      }
      for (const item of targets) item.deleted = true
      response.end(JSON.stringify({ code: 200, data: { updated: targets.length } }))
      return
    }
    if (session_ids.length !== 1 || session_ids[0] !== historyItem.id) {
      response.writeHead(404).end()
      return
    }
    if (action === 'rename' || action === 'reset_title') {
      historyItem.title = name ?? initialSession.title
      historyItem.title_customized = action === 'rename'
    } else if (action === 'pin' || action === 'unpin') {
      historyItem.pinned = action === 'pin'
    } else historyItem.history_archived = action === 'archive'
    response.end(JSON.stringify({ code: 200, data: { updated: 1 } }))
    return
  }

  if (request.url?.startsWith('/api/v1/agent/sessions?')) {
    const params = new URL(request.url, 'http://test').searchParams
    const view = params.get('view') || 'recent'
    const items = [historyItem, ...archivedItems].filter(item => !item.deleted &&
      (view === 'archived') === item.history_archived && view !== 'pending' &&
      (view !== 'pinned' || item.pinned) &&
      [null, 'all', item.channel].includes(params.get('channel')) &&
      [item.title, item.last_message_preview].some(text => text.includes(params.get('q') || '')))
    response.end(JSON.stringify({
      code: 200,
      data: {
        items,
        page: 1,
        page_size: 20,
        total: items.length,
      },
    }))
    return
  }

  if (request.url === '/api/v1/agent/sessions/' + historyItem.id) {
    response.end(JSON.stringify({
      code: 200,
      data: {
        session: historyItem,
        messages: [
          { id: 'history-user', role: 'user', content: '恢复之前的问题' },
          { id: 'history-assistant', role: 'assistant', content: '历史恢复内容' },
        ],
        confirmations: [],
      },
    }))
    return
  }

  if (request.url === '/api/v1/identity/feishu-config/gateway-status') {
    response.end(JSON.stringify({
      code: 200,
      data: {
        configured: true,
        gateway_enabled: true,
        gateway: 'connected',
        config_version: 2,
        credential_version: 2,
        gateway_reconnects: 1,
        event_consumer: 'hermes_native_feishu_gateway',
        event_consumer_count: 1,
        tenant_id: 'default',
      },
    }))
    return
  }

  if (
    request.url === '/api/v1/identity/feishu-config/gateway/restart' &&
    request.method === 'POST'
  ) {
    response.end(JSON.stringify({
      code: 200,
      data: {
        status: 'connected',
        message: 'Hermes 飞书 Gateway 已重新建立连接',
        previous_reconnects: 1,
        gateway_reconnects: 2,
        credential_version: 2,
        config_version: 2,
      },
    }))
    return
  }

  if (
    request.url === '/api/v1/identity/feishu-config' &&
    ['GET', 'PUT'].includes(request.method || '')
  ) {
    response.end(JSON.stringify({ code: 200, data: feishuConfig }))
    return
  }

  if (
    request.url === '/api/v1/identity/feishu-config/test' &&
    request.method === 'POST'
  ) {
    response.end(JSON.stringify({
      code: 200,
      data: {
        status: 'warning',
        message: '飞书接入可用，但同步部门配置需要调整',
        steps: [
          { name: '应用凭证', status: 'ok', message: '凭证有效' },
          {
            name: '诊断目标部门',
            status: 'warning',
            message: '配置的同步根部门 0 不在当前通讯录权限范围内。',
            suggestion: '请将同步根部门改为已授权部门。',
            code: 40004,
          },
        ],
      },
    }))
    return
  }

  if (request.url?.startsWith('/api/v1/identity/users')) {
    response.end(JSON.stringify({
      code: 200,
      data: { items: [currentUser], total: 1, offset: 0, limit: 100 },
    }))
    return
  }

  if (request.url === '/api/v1/identity/external-identity-bindings/conflicts') {
    response.end(JSON.stringify({ code: 200, data: [] }))
    return
  }

  if (request.url?.startsWith('/api/v1/identity/external-identity-bindings')) {
    response.end(JSON.stringify({
      code: 200,
      data: { items: [], page: 1, page_size: 20, total: 0 },
    }))
    return
  }

  if (request.url === '/api/v1/identity/sync/all' && request.method === 'POST') {
    response.end(JSON.stringify({
      code: 200,
      data: {
        status: 'ok',
        message: '同步完成：部门 1 个，部门用户 1 名，直接授权用户 0 名。',
        bindings: { created: 1, existing: 0, conflicts: [] },
      },
    }))
    return
  }

  if (request.url?.startsWith('/api/v1/identity/feishu-config/authorizations')) {
    response.end(JSON.stringify({ code: 200, data: { items: [] } }))
    return
  }

  if (request.url?.startsWith('/api/v1/agent/control/tools/page')) {
    response.end(JSON.stringify({
      code: 200,
      data: {
        items: [{
          operation: 'quality.get_deviation',
          module: 'quality',
          version: '1',
          summary: '查询偏差',
          status: 'active',
          risk_level: 'low',
          write: false,
          confirmation_required: false,
          permission_key: 'quality.deviation.read',
          input_schema: {},
          output_schema: {
            'x-dazah-schema-source': 'return_annotation',
            type: 'object',
            additionalProperties: true,
          },
          timeout_seconds: 30,
          idempotent: true,
        }],
        page: 1,
        page_size: 20,
        total: 1,
      },
    }))
    return
  }

  if (request.url === '/api/v1/agent/control/tools') {
    response.end(JSON.stringify({
      code: 200,
      data: [
        { operation: 'energy.read', module: 'energy' },
        { operation: 'procurement.read', module: 'procurement' },
        { operation: 'quality.get_deviation', module: 'quality' },
        { operation: 'warehouse.read', module: 'warehouse' },
        { operation: 'agent.read', module: null },
      ],
    }))
    return
  }

  if (request.url?.startsWith('/api/v1/agent/control/confirmations')) {
    response.end(JSON.stringify({
      code: 200,
      data: { items: [], page: 1, page_size: 20, total: 0 },
    }))
    return
  }

  if (request.url?.startsWith('/api/v1/agent/push-deliveries')) {
    response.end(JSON.stringify({
      code: 200,
      data: { items: [], page: 1, page_size: 50, total: 0 },
    }))
    return
  }

  if (request.url === '/api/v1/agent/operations/health') {
    response.end(JSON.stringify({
      code: 200,
      data: { status: 'healthy', delivery_statuses: {} },
    }))
    return
  }

  if (request.url === '/api/v1/agent/control/runtime-overview') {
    response.end(JSON.stringify({
      code: 200,
      data: {
        pending_confirmations: 0,
        failed_deliveries: 0,
        latest_error_trace_id: '00000000-0000-0000-0000-000000000099',
        latest_error_at: '2026-07-31T09:00:00Z',
      },
    }))
    return
  }

  if (request.url === '/api/v1/agent/control/traces/00000000-0000-0000-0000-000000000099') {
    response.end(JSON.stringify({
      code: 200,
      data: {
        trace_id: '00000000-0000-0000-0000-000000000099',
        counts: {
          messages: 2,
          tool_calls: 1,
          confirmations: 0,
          domain_events: 0,
          deliveries: 0,
          capability_searches: 1,
          audit_receipts: 1,
        },
        timeline: [
          {
            type: 'inbound_message',
            id: 'event-1',
            occurred_at: '2026-07-31T09:00:00Z',
            status: 'recorded',
            summary: '飞书入站消息（正文已隐藏）',
            error_code: null,
          },
          {
            type: 'capability_search',
            id: 'capability-search-e2e',
            occurred_at: new Date().toISOString(),
            status: 'recorded',
            summary: 'search_agent_tools',
            operation: null,
            error_code: null,
          },
          {
            type: 'audit_receipt',
            id: 'audit-receipt-e2e',
            occurred_at: new Date().toISOString(),
            status: 'recorded',
            summary: 'docs +update',
            operation: 'docs +update',
            error_code: null,
          },
        ],
      },
    }))
    return
  }

  if (request.url === '/api/v1/agent/control/traces/00000000-0000-0000-0000-000000000099/export') {
    response.setHeader('Content-Disposition', 'attachment; filename="livzon-trace-e2e.json"')
    response.end(JSON.stringify({
      schema_version: '1.0',
      content_policy: 'metadata_only_no_business_body_or_credentials',
      trace: { trace_id: '00000000-0000-0000-0000-000000000099' },
      verification: { sha256: 'e2e' },
    }))
    return
  }

  if (request.url === '/api/v1/agent/automation-capability-impacts') {
    response.end(JSON.stringify({ code: 200, data: [] }))
    return
  }

  if (
    request.method === 'POST' &&
    request.url?.match(/\/api\/v1\/procurement\/purchase-requests\/.+\/(approve|reject)$/)
  ) {
    response.statusCode = 503
    response.end(
      JSON.stringify({
        code: 503,
        message: '模拟审批服务暂时不可用',
        data: null,
      }),
    )
    return
  }

  if (request.url?.startsWith('/api/v1/procurement/purchase-requests')) {
    response.end(
      JSON.stringify({
        code: 200,
        message: 'success',
        data: [pendingPurchaseRequest],
        meta: { page: 1, page_size: 20, total: 1 },
      }),
    )
    return
  }

  response.end(
    JSON.stringify({
      code: 200,
      message: 'success',
      data: [],
      meta: { page: 1, page_size: 20, total: 0 },
    }),
  )
})

server.listen(port, '127.0.0.1', () => {
  console.warn(`E2E mock API listening on http://127.0.0.1:${port}`)
})

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)))
}
