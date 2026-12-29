import { useMemo, useState } from 'react'
import { App, AutoComplete, Button, Input, Popconfirm, Select, Typography } from 'antd'
import { DeleteOutlined, ReloadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { apiV1 } from '@/lib/api-path'
import { readBusinessErrorCode, UserFacingError, getUserErrorMessage } from '@/lib/user-error'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { syncReportingPeople } from './actions'
import { base, pageKey, type Designer, type Directory, type Flow } from './reportingConfig'
import css from './reporting.module.css'

const empty: Directory['people'] = []
const errors: Record<number, string> = {
  403: '当前账号没有读取流程人员的权限',
  409: '请先保存专属应用',
  422: '请核对专属应用授权范围，仅选择宁夏公司及下属部门',
  502: '读取失败，请检查飞书通讯录权限和网络',
  504: '飞书通讯录响应超时，请重试',
}

async function readDirectory(signal: AbortSignal): Promise<Directory> {
  const response = await fetch(apiV1(base + '/directory'), {
    signal, cache: 'no-store', headers: { 'X-Dazah-Page-Key': pageKey },
  })
  if (!response.ok) {
    const code = response.status === 422 ? readBusinessErrorCode(await response.json().catch(() => null)) : undefined
    if (code === 'HAZARD_DEPARTMENT_NAME_UNAVAILABLE') {
      throw new UserFacingError('无法核实宁夏公司，请在飞书开通「获取部门基本信息」')
    }
    throw new UserFacingError(errors[response.status] ?? getUserErrorMessage(undefined, '人员读取失败，请重试', response.status))
  }
  const { data }: { data: Directory } = await response.json()
  if (!Array.isArray(data?.people)) throw new Error('invalid')
  return data
}

export function useReportingPeople(model: Designer) {
  const bot = model.flow.apps?.[0]
  const { modal, message } = App.useApp()
  const [syncing, setSyncing] = useState(false)
  const query = useQuery({
    queryKey: [base, 'directory', bot?.app_id], queryFn: ({ signal }) => readDirectory(signal),
    enabled: !!bot, retry: false, refetchOnWindowFocus: false, gcTime: 0,
  })
  const data = query.isError ? undefined : query.data
  const people = bot ? data?.people ?? empty : model.people
  const options = useMemo(() => people.map(p => ({
    value: p.id, search: [p.name, p.employee_no, p.department].join(' '),
    label: [p.name, p.department, p.employee_no].filter(Boolean).join(' · '),
  })), [people])
  const departments = useMemo(() => Array.from(new Set(people.map(p => p.department).filter(Boolean)))
    .sort((a, b) => a.localeCompare(b, 'zh')), [people])
  const error = query.isError && getUserErrorMessage(query.error, '人员读取失败，请重试')
  const loading = !!bot && (query.isFetching || syncing)
  const blocked = data ? data.visible - data.importable - people.length : 0

  function sync(preview: Directory) {
    modal.confirm({
      title: '补齐 ' + preview.importable + ' 名飞书员工？',
      content: '按隐患专属应用当前授权范围新增普通员工身份。保留已有账号和权限，不发送消息。请确认范围仅含宁夏公司及下属部门。',
      okText: '确认补齐', cancelText: '取消',
      async onOk() {
        setSyncing(true)
        try {
          const count = unwrapServerActionResult(await syncReportingPeople({ revision: preview.revision }))
          message.success('当前可选 ' + count + ' 人')
        } catch (e) { message.error(getActionErrorMessage(e, '同步飞书人员')) }
        finally { setSyncing(false); await query.refetch() }
      },
    })
  }

  const status = bot ? <div className={css.directory}>
    <div className={css.between}>
      <span role="status">{error || (data ? '飞书可见 ' + data.visible + ' 人 · 可选 ' + people.length + ' 人' : '读取飞书人员中…')}</span>
      <Button size="small" type="link" icon={<ReloadOutlined />} loading={loading} onClick={() => query.refetch()}>刷新人员</Button>
    </div>
    {data && data.visible <= 1 && <span>更多成员需核对飞书可用范围及通讯录授权</span>}
    {!!data?.importable && (data.can_import
      ? <Button size="small" disabled={loading} onClick={() => sync(data)}>补齐 {data.importable} 名未绑定员工</Button>
      : <span>请联系系统管理员补齐 {data.importable} 名员工</span>)}
    {blocked > 0 && <span>{blocked} 人不可选，请核对授权和账号绑定</span>}
  </div> : null
  const picker = { options, loading, emptyText: loading ? '读取人员中…' : error || (options.length ? '未找到匹配人员' : '暂无可选人员') }
  return { people, picker, departments, status, unavailable: !!bot && !data }
}

type Picker = ReturnType<typeof useReportingPeople>['picker']

export function People({ label, value, onChange, picker }: {
  label: string, value: string[], onChange: (ids: string[]) => void, picker: Picker
}) {
  return <div className={css.field}>
    <span>{label}</span>
    <Select aria-label={label} mode="multiple" allowClear value={value} maxCount={50} loading={picker.loading}
      showSearch={{ optionFilterProp: 'search' }} placeholder="姓名、工号或部门，可多选" options={picker.options}
      notFoundContent={picker.emptyText} style={{ width: '100%' }} onChange={onChange} maxTagCount={3}
      labelRender={v => v.label ?? (picker.loading ? '读取中…' : '待核对人员')} />
  </div>
}

type Workshop = Flow['workshops'][number]
const blank = (): Workshop => ({ name: '', checkers: [], leaders: [] })

export function Workshops({ workshops, onChange, departments, picker, leaders }: {
  workshops: Workshop[], onChange: (items: Workshop[]) => void, departments: string[], picker: Picker, leaders: boolean
}) {
  const [filter, setFilter] = useState('')
  const rows = workshops.length ? workshops : [blank()]
  const available = departments.filter(d => !rows.some(w => w.name.trim() === d))
  const focus = leaders ? 'leaders' : 'checkers'
  const search = rows.length > 3
  return <div className={css.workshops}>
    {search && <Input.Search value={filter} onChange={e => setFilter(e.target.value)} allowClear placeholder="查找已配置的车间" />}
    {rows.map((w, index) => {
      if (search && !w.name.includes(filter)) return null
      const update = (patch: Partial<Workshop>) => onChange(rows.map((row, i) => i === index ? { ...row, ...patch } : row))
      const duplicate = !!w.name.trim() && rows.some((row, i) => i !== index && row.name.trim() === w.name.trim())
      return <div className={css.workshop} key={index}>
        <div className={css.field}>
          <div className={css.between}><span>发生车间</span>
            {!!workshops.length && <Popconfirm title={'移除' + (w.name || '本车间') + '的核查和整改分工？'}
              okText="移除" cancelText="取消" onConfirm={() => onChange(rows.filter((_, i) => index !== i))}>
              <Button danger size="small" type="text" icon={<DeleteOutlined />} aria-label={'移除' + (w.name || '本车间')} />
            </Popconfirm>}
          </div>
          <AutoComplete aria-label="发生车间" placeholder="选择或填写车间名称" value={w.name} maxLength={80}
            onChange={name => update({ name })} status={duplicate ? 'error' : undefined}
            options={available.filter(d => d.includes(w.name)).map(value => ({ value }))} style={{ width: '100%' }} />
          {duplicate && <Typography.Text type="danger">该车间已存在</Typography.Text>}
        </div>
        <People label={leaders ? '整改负责人' : '车间核查人'} value={w[focus]} picker={picker}
          onChange={ids => update({ [focus]: ids })} />
      </div>
    })}
    {search && !rows.some(w => w.name.includes(filter)) && <span className={css.muted}>没有匹配的车间</span>}
    {!!workshops.length && <Button type="dashed" block disabled={rows.length >= 100 || rows.some(w => !w.name.trim())}
      onClick={() => { setFilter(''); onChange([blank(), ...workshops]) }}>添加车间</Button>}
  </div>
}
