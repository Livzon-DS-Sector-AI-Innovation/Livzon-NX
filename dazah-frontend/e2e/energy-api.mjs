const states = new Map()
const taskId = 'a1000000-0000-0000-0000-000000000001'
const datasetNames = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量', '饮用水量', '蒸汽量', '冰水量', '空气量', '循环水量', '日用量', '101车间', '102-1车间', '103-1车间', '103-2车间', '201-1车间', '201-2车间', '203-1车间', '203-2车间', '203-3车间']
function stateFor(token) {
  if (!states.has(token)) states.set(token, { source: null, task: { id: taskId, task_date: '2026-07-02', name: '101能源抄表组', owner_ids: ['00000000-0000-0000-0000-000000000001'], deadline_time: '10:00', total_count: 2, completed_count: 0, items: [
    { id: 'a2000000-0000-0000-0000-000000000001', point_id: 'a3000000-0000-0000-0000-000000000001', name: '101车间水表', category: 'drinking_water', unit: 'm3', precision: 3, multiplier: '1', frequency: 'daily', reading_type: 'counter', reading_date: '2026-07-02', value: null, draft_value: null, previous_value: '100', previous_date: '2026-07-01', version: 0, submitted_at: null },
    { id: 'a2000000-0000-0000-0000-000000000002', point_id: 'a3000000-0000-0000-0000-000000000002', name: '101车间电量', category: 'electricity', unit: 'kWh', precision: 3, multiplier: '1', frequency: 'daily', reading_type: 'direct', reading_date: '2026-07-01', value: null, draft_value: null, previous_value: null, previous_date: null, version: 0, submitted_at: null },
  ] } })
  return states.get(token)
}

export async function handleEnergyRequest(request, response, token) {
  const url = new URL(request.url, 'http://localhost')
  if (!url.pathname.startsWith('/api/v1/energy/')) return false
  const state = stateFor(token)
  const send = (data, status = 200) => { response.statusCode = status; response.end(JSON.stringify({ code: status, data })); return true }
  if (url.pathname.endsWith('/reporting/datasets')) return send(datasetNames.map(name => ({ name, kind: name.endsWith('码') ? 'reading' : name === '电量' ? 'mixed' : 'usage' })))
  if (url.pathname.endsWith('/reporting/workbook')) {
    const dataset = url.searchParams.get('dataset')
    const raw = dataset.endsWith('码')
    return send({ numbers_only: false, year: Number(url.searchParams.get('year')), month: Number(url.searchParams.get('month')), dataset, columns: [{ key: '2', label: '101车间水表', unit: 'm3', value_kind: raw ? 'reading' : 'usage', quantity_kind: 'volume' }], rows: [{ date: '2026-07-01', cells: { '2': { value: raw ? '100' : '10', status: 'complete', provenance: {} } } }], available_count: 1, expected_count: 1 })
  }
  if (url.pathname.endsWith('/e2e-state')) return send(state)
  if (url.pathname.endsWith('/ledger-options')) return send({ is_manager: true, people: [] })
  if (url.pathname.endsWith('/input-number') && request.method === 'GET') return send(null)
  if (url.pathname.endsWith('/input-readings')) {
    const dataset = url.searchParams.get('dataset')
    const readingDate = url.searchParams.get('reading_date')
    if (request.method === 'GET') return send({ reading_date: readingDate, dataset, items: state.task.items.filter(item => dataset === '电量' ? item.category === 'electricity' : item.category === 'drinking_water').map(item => ({ ...item, reading_id: item.id })) })
    const chunks = []; for await (const chunk of request) chunks.push(chunk)
    const body = JSON.parse(Buffer.concat(chunks).toString())
    if (body.values.some(item => item.value === '999')) { response.statusCode = 503; response.end(JSON.stringify({ message: '模拟能源服务暂不可用，输入已保留' })); return true }
    if (body.values.some(item => state.task.items.find(row => row.point_id === item.point_id)?.version !== item.version)) { response.statusCode = 409; response.end(JSON.stringify({ message: '数据已被其他人修改，请刷新' })); return true }
    for (const item of body.values) {
      const row = state.task.items.find(row => row.point_id === item.point_id)
      row.version++
      if (body.draft) row.draft_value = item.value
      else { row.value = item.value; row.draft_value = null }
    }
    state.task.completed_count = state.task.items.filter(item => item.value !== null).length
    return send({ reading_date: body.reading_date, dataset: body.dataset, items: state.task.items.filter(item => body.dataset === '电量' ? item.category === 'electricity' : item.category === 'drinking_water').map(item => ({ ...item, reading_id: item.id })) })
  }
  if (url.pathname.endsWith('/input-fields')) return send([{ id: state.task.items[0].point_id, version: 1, definition: { enabled: true, source_sheet: '饮用水码', source_column: 2 } }])
  if (url.pathname.endsWith('/entry-card-calendar')) return send([])
  if (url.pathname.endsWith('/entry-card-settings')) {
    if (!token.startsWith('energy-split-')) return send({ version: 0, people: [], schedules: [] })
    const [east, west, eastMeter, westMeter, remaining] = [1, 2, 3, 4, 5].map(id => `a4000000-0000-4000-8000-00000000000${id}`)
    state.entrySettings ??= {
      version: 1,
      people: [{ id: east, name: '东区班组', department: '' }, { id: west, name: '西区班组', department: '' }],
      schedules: [{ dataset: '电量', recipient_id: east, send_time: '07:40', previous_day: true }],
      field_options: { 电量: [
        { point_id: eastMeter, name: '东区用电量', unit: 'kWh' },
        { point_id: westMeter, name: '西区用电量', unit: 'kWh' },
        { point_id: remaining, name: '动力站用电量', unit: 'kWh' },
      ] },
    }
    if (request.method === 'PUT') {
      const chunks = []
      for await (const chunk of request) chunks.push(chunk)
      const body = JSON.parse(Buffer.concat(chunks).toString())
      if (body.version !== state.entrySettings.version) return send(null, 409)
      state.entrySettings.schedules = body.schedules
      state.entrySettings.version++
    }
    return send(state.entrySettings)
  }
  if (token.startsWith('energy-card-receipt-')) {
    const receiptId = 'a1000000-0000-4000-8000-000000000003'
    const receipt = {
      id: receiptId, dataset: '电量', reading_date: '2026-07-02', is_entry_card: true,
      status: 'completed', receipt_status: state.receiptPending ? 'pending' : 'failed',
      attempts: 1, message_id: 'om_receipt_fixture', error: null, next_attempt_at: null,
    }
    if (url.pathname.endsWith('/entry-card-receipts') || url.pathname.endsWith('/notification-runs')) return send([receipt])
    if (url.pathname.endsWith(`/entry-card-receipts/${receiptId}/retry`) && request.method === 'POST') {
      state.receiptPending = true
      return send({ ...receipt, receipt_status: 'pending' })
    }
  }
  if (url.pathname.endsWith('/entry-card-receipts')) return send([])
  if (url.pathname.endsWith('/entry-card-sends') && request.method === 'POST') {
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    state.lastEntryCardSend = JSON.parse(Buffer.concat(chunks).toString())
    return send({
      id: taskId, status: 'pending', is_entry_card: true, attempts: 0,
      queued_count: state.lastEntryCardSend.assignments?.length || 1,
      message_id: null, error: null, next_attempt_at: null,
    })
  }
  if (url.pathname.endsWith('/notification-runs')) return send([])
  if (url.pathname.endsWith('/bot-config')) return send({ definition: { app_id: '', base_url: '', enabled: false }, secret_configured: false, version: 0 })
  return false
}
