'use client'

/**
 * 安全承诺页（应急〔2018〕74号 承诺公告制度）。
 *
 * 布局：页头（日期/状态/操作）→ 承诺公告（照风险预警平台公告：上「生产企业
 * 状态」+ 右侧风险框，下「企业承诺」+ 主要负责人落款；编辑态在同一位置展开
 * 企业状态表单）。包保三责任人取自飞书设置里的承诺签署人配置（主要负责人
 * 配置谁显示谁）；只有主要负责人手写签名，技术/操作负责人仅公示。历史日期
 * 只读；写操作走 canOperate 权限。
 */

import { useCallback, useEffect, useState } from 'react'
import {
  App,
  Button,
  Card,
  Col,
  DatePicker,
  Drawer,
  Input,
  InputNumber,
  Modal,
  Radio,
  Row,
  Select,
  Space,
  Spin,
  Switch,
  Tag,
  Typography,
  theme,
} from 'antd'
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ReloadOutlined,
  SendOutlined,
  SettingOutlined,
  WarningFilled,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { SAFETY_COMMITMENT_PAGE_KEY, formatCnDateTimeSec, renderCommitmentText, todayStr, type EnterpriseStatus, type SafetyCommitmentReport, type SignatureStatus, type WorkshopConfig, type WorkshopFillsProgress } from '@/lib/safety-commitment'
import {
  getCommitmentByDate,
  getCommitmentSignatureStatus,
  getCommitmentToday,
  getCommitmentWorkshopFills,
  getCommitmentWorkshops,
  publishCommitment,
  regenerateCommitmentRiskAssessment,
  saveCommitmentWorkshops,
  updateCommitment,
} from '@/actions/safety'

const PAGE_KEY = SAFETY_COMMITMENT_PAGE_KEY

type TriState = 'yes' | 'no' | 'unknown'

function triToBool(value: TriState | undefined): boolean | null {
  if (value === 'yes') return true
  if (value === 'no') return false
  return null
}

function boolToTri(value: boolean | null | undefined): TriState {
  if (value === true) return 'yes'
  if (value === false) return 'no'
  return 'unknown'
}

function triLabel(value: boolean | null | undefined): string {
  if (value === true) return '是'
  if (value === false) return '否'
  return '未确认'
}

interface SafetyCommitmentPanelProps {
  initialReport: SafetyCommitmentReport | null
  initialCreatedToday?: boolean
  initialError?: string | null
}

export function SafetyCommitmentPanel({
  initialReport,
  initialError,
}: SafetyCommitmentPanelProps) {
  const { message } = App.useApp()
  const { token } = theme.useToken()
  const permissions = usePagePermissions(PAGE_KEY)
  const [report, setReport] = useState<SafetyCommitmentReport | null>(
    initialReport
  )
  const [error, setError] = useState<string | null>(initialError ?? null)
  const [viewDate, setViewDate] = useState<string>(todayStr())
  const isToday = viewDate === todayStr()

  // ── 企业状态编辑 ──
  const [statusEditing, setStatusEditing] = useState(false)
  const [statusForm, setStatusForm] = useState<EnterpriseStatus>(
    () => ({
      ...(initialReport?.enterprise_status ?? {}),
    } as EnterpriseStatus)
  )
  const [statusSaving, setStatusSaving] = useState(false)

  // ── 承诺正文编辑 ──
  const [commitmentEditing, setCommitmentEditing] = useState(false)
  const [commitmentDraft, setCommitmentDraft] = useState(
    initialReport?.commitment_text ?? ''
  )
  const [commitmentSaving, setCommitmentSaving] = useState(false)

  // ── 发布 ──
  const [publishOpen, setPublishOpen] = useState(false)
  const [publisherName, setPublisherName] = useState(
    initialReport?.publisher_name ?? ''
  )
  const [publishing, setPublishing] = useState(false)

  // ── AI 研判 ──
  const [assessing, setAssessing] = useState(false)

  // ── 车间分填报 ──
  const [wsProgress, setWsProgress] = useState<WorkshopFillsProgress | null>(
    null
  )
  const [sigStatus, setSigStatus] = useState<SignatureStatus | null>(null)
  const [wsConfigOpen, setWsConfigOpen] = useState(false)
  const [wsConfigs, setWsConfigs] = useState<WorkshopConfig[]>([])
  const [wsSaving, setWsSaving] = useState(false)
  // 公告「其他填报项」（图外字段）默认收起
  const [otherOpen, setOtherOpen] = useState(false)
  const [wsPersonOptions, setWsPersonOptions] = useState<
    { label: string; value: string }[]
  >([])

  /** 车间填报人搜索：全厂已绑定飞书的平台人员，选中即回填姓名 + open_id。 */
  const searchWsPersonnel = useCallback(async (keyword: string) => {
    const query = new URLSearchParams({ limit: '50' })
    if (keyword.trim()) query.set('keyword', keyword.trim())
    try {
      const res = await fetch(
        `/api/v1/safety/safety-commitment-workshops/person-options?${query.toString()}`
      )
      if (!res.ok) return
      const body = (await res.json()) as {
        data?: {
          name?: string
          department?: string | null
          feishu_open_id?: string | null
        }[]
      }
      setWsPersonOptions(
        (body.data ?? [])
          .filter((item) => item.feishu_open_id)
          .map((item) => ({
            label: `${item.name ?? ''}${item.department ? `（${item.department}）` : ''}`,
            value: String(item.feishu_open_id),
          }))
      )
    } catch {
      // 搜索失败保留已选值可继续保存
    }
  }, [])

  // 中文输入法组词期间 rc-select 不派发 onSearch（部分输入法组词结束后也不派发），
  // 这里用原生 input 事件兜底：凡 antd Select 搜索框有输入一律驱动服务端搜索。
  useEffect(() => {
    let timer: number | undefined
    const onInput = (event: Event) => {
      const target = event.target as HTMLElement | null
      if (
        !target ||
        !target.classList.contains('ant-select-input') ||
        !(target instanceof HTMLInputElement)
      ) {
        return
      }
      window.clearTimeout(timer)
      timer = window.setTimeout(() => void searchWsPersonnel(target.value), 300)
    }
    document.addEventListener('input', onInput, true)
    return () => {
      document.removeEventListener('input', onInput, true)
      window.clearTimeout(timer)
    }
  }, [searchWsPersonnel])

  const readOnly = !isToday || !permissions.canOperate

  const reload = useCallback(async () => {
    const [todayRes, fillsRes, sigRes] = await Promise.all([
      getCommitmentToday(PAGE_KEY),
      getCommitmentWorkshopFills(isToday ? null : viewDate, PAGE_KEY),
      getCommitmentSignatureStatus(isToday ? null : viewDate, PAGE_KEY),
    ])
    if (todayRes.code === 200 && todayRes.data) {
      setReport(todayRes.data.report)
      setStatusForm({
        ...(todayRes.data.report.enterprise_status ?? {}),
      } as EnterpriseStatus)
      setCommitmentDraft(todayRes.data.report.commitment_text ?? '')
      setPublisherName(todayRes.data.report.publisher_name ?? '')
      setError(null)
    } else {
      setError(todayRes.message || '安全承诺日报加载失败')
    }
    if (fillsRes.code === 200 && fillsRes.data) {
      setWsProgress(fillsRes.data)
    }
    if (sigRes.code === 200 && sigRes.data) {
      setSigStatus(sigRes.data)
    } else {
      setSigStatus(null)
    }
  }, [isToday, viewDate])

  const loadByDate = useCallback(async (date: string) => {
    setError(null)
    if (date === todayStr()) {
      await reload()
      return
    }
    const res = await getCommitmentByDate(date, PAGE_KEY)
    if (res.code === 200 && res.data) {
      // 兼容两种返回形态：直接对象或 {report}
      const payload = res.data as unknown as
        | SafetyCommitmentReport
        | { report: SafetyCommitmentReport }
      const item = 'report' in payload ? payload.report : payload
      setReport(item)
    } else {
      setReport(null)
      setError(res.message || '该日期暂无安全承诺日报')
    }
  }, [reload])

  const openWsConfig = useCallback(async () => {
    setWsConfigOpen(true)
    void searchWsPersonnel('')
    const res = await getCommitmentWorkshops(PAGE_KEY)
    if (res.code === 200 && res.data) {
      setWsConfigs(res.data)
    } else {
      message.error(res.message || '车间配置加载失败')
    }
  }, [searchWsPersonnel])

  const saveWsConfigs = async () => {
    setWsSaving(true)
    const res = await saveCommitmentWorkshops(
      wsConfigs.map((row, idx) => ({
        id: row.id,
        workshop_name: row.workshop_name,
        reporter_open_id: row.reporter_open_id,
        reporter_name: row.reporter_name,
        sort_order: idx,
        is_enabled: row.is_enabled,
      })),
      PAGE_KEY
    )
    setWsSaving(false)
    if (res.code === 200 && res.data) {
      setWsConfigs(res.data)
      message.success('车间填报配置已保存')
      await reload()
    } else {
      message.error(res.message || '保存失败')
    }
  }

  // 挂载即拉取车间填报进度与签署状态（初始 props 不含这两项）
  useEffect(() => {
    void reload()
  }, [reload])

    const saveStatus = async () => {
    if (!report) return
    setStatusSaving(true)
    const res = await updateCommitment(
      report.id,
      { enterprise_status: statusForm as unknown as Record<string, unknown> },
      PAGE_KEY
    )
    setStatusSaving(false)
    if (res.code === 200 && res.data) {
      // 后端 PUT 返回的 data 即日报对象本身
      setReport(res.data)
      setStatusEditing(false)
      message.success('企业状态已保存')
    } else {
      message.error(res.message || '保存失败')
    }
  }

  const saveCommitmentText = async () => {
    if (!report) return
    setCommitmentSaving(true)
    const res = await updateCommitment(
      report.id,
      { commitment_text: commitmentDraft },
      PAGE_KEY
    )
    setCommitmentSaving(false)
    if (res.code === 200 && res.data) {
      setReport(res.data)
      setCommitmentEditing(false)
      message.success('企业安全承诺已保存')
    } else {
      message.error(res.message || '保存失败')
    }
  }

  const runAssessment = async () => {
    if (!report) return
    setAssessing(true)
    const res = await regenerateCommitmentRiskAssessment(report.id, PAGE_KEY)
    setAssessing(false)
    if (res.code === 200 && res.data?.success && res.data.report) {
      setReport(res.data.report)
      message.success('AI 风险研判已完成')
    } else {
      message.error(res.data?.message || res.message || 'AI 研判失败')
    }
  }

  const doPublish = async () => {
    if (!report) return
    const name = publisherName.trim()
    if (!name) {
      message.warning('请填写承诺人（主要负责人）姓名')
      return
    }
    setPublishing(true)
    const res = await publishCommitment(report.id, name, PAGE_KEY)
    setPublishing(false)
    if (res.code === 200 && res.data) {
      // 后端 publish 返回的 data 即日报对象本身
      setReport(res.data)
      setPublishOpen(false)
      message.success('承诺公告已发布')
    } else {
      message.error(res.message || '发布失败')
    }
  }

  const status = report?.enterprise_status ?? {}
  const special = status.special_work ?? {
    hot_work_special: 0,
    hot_work_level1: 0,
    hot_work_level2: 0,
    height_work: 0,
    confined_space: 0,
    blind_plate: 0,
    lifting: 0,
    temporary_electricity: 0,
    excavation: 0,
    road_breaking: 0,
    maintenance: 0,
    other: 0,
  }
  const risk = report?.risk_assessment ?? null

  // 公告落款：包保主要负责人（取签署人配置），缺省回退日报承诺人
  const mainSigner =
    sigStatus?.signers.find((s) => (s.role || '').includes('主要负责人')) ??
    sigStatus?.signers[0] ??
    null
  const mainPersonName = mainSigner?.name || report?.publisher_name || '—'
  // 正文优先用后端渲染结果（公告模板占位已替换：包保责任人姓名/电话、
  // 在岗与承包商人数）；旧后端无该字段时回退本地占位替换
  const commitmentParagraph =
    report?.commitment_text_rendered ||
    renderCommitmentText(
      report?.commitment_text,
      report?.publisher_name,
      viewDate,
    ) ||
    '尚未填写承诺正文，点击「编辑」填写。'
  // 风险框配色：低风险蓝（同风险预警平台公告），中/较高/高走语义色
  const riskBoxColor = !risk
    ? token.colorTextDisabled
    : risk.risk_level === '低'
      ? token.colorInfo
      : risk.risk_level === '中'
        ? token.colorWarning
        : token.colorError

  /** 公告分区标题：居中标题 + 下划分线，右侧可放操作。 */
  const sectionTitle = (title: string, extra?: React.ReactNode) => (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: '1fr auto 1fr',
        alignItems: 'center',
        borderBottom: `1px solid ${token.colorBorderSecondary}`,
        paddingBottom: 8,
        marginBottom: 12,
      }}
    >
      <span />
      <Typography.Text strong style={{ fontSize: 16, letterSpacing: 3 }}>
        {title}
      </Typography.Text>
      <span style={{ justifySelf: 'end' }}>{extra}</span>
    </div>
  )

  /** 公告状态条目：``标签①：值``（值加粗）。 */
  const statusItem = (
    label: string,
    value: string | number,
    mark?: string,
  ) => (
    <div key={label} style={{ whiteSpace: 'nowrap', fontSize: 14 }}>
      <span>
        {label}
        {mark ? <sup style={{ fontSize: 11 }}>{mark}</sup> : null}：
      </span>
      <Typography.Text strong style={{ marginLeft: 8 }}>
        {value}
      </Typography.Text>
    </div>
  )

  /** 状态行：宽屏三列，窄屏自动折列。 */
  const statusRow = (items: React.ReactNode[]) => (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))',
        columnGap: 16,
        rowGap: 6,
        marginBottom: 6,
      }}
    >
      {items}
    </div>
  )

  const numField = (
    label: string,
    value: number | undefined,
    onChange: (v: number | null) => void,
    // 标签较长的格子（如「当日生产厂区内在岗职工人数」）用更宽的列
    span: number = 4
  ) => (
    <Col span={span} key={label}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {label}
      </Typography.Text>
      <div>
        {statusEditing && !readOnly ? (
          <InputNumber
            min={0}
            style={{ width: '100%', marginTop: 4 }}
            value={value ?? 0}
            onChange={(v) => onChange(v)}
          />
        ) : (
          <div style={{ fontSize: 16, fontWeight: 600 }}>{value ?? 0}</div>
        )}
      </div>
    </Col>
  )

  const triField = (
    label: string,
    value: TriState,
    onChange: (v: TriState) => void,
    extra?: string
  ) => (
    <Col span={8} key={label}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span>{label}</span>
        {statusEditing && !readOnly ? (
          <Radio.Group
            size="small"
            value={value}
            options={[
              { label: '是', value: 'yes' },
              { label: '否', value: 'no' },
              { label: '未确认', value: 'unknown' },
            ]}
            optionType="button"
            buttonStyle="solid"
            onChange={(e) => onChange(e.target.value as TriState)}
          />
        ) : (
          <Tag color={value === 'yes' ? 'green' : value === 'no' ? 'red' : 'default'}>
            {value === 'yes' ? '是' : value === 'no' ? '否' : '未确认'}
          </Tag>
        )}
        {extra && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {extra}
          </Typography.Text>
        )}
      </div>
    </Col>
  )

  const updateNum = (key: keyof EnterpriseStatus, value: number | null) =>
    setStatusForm((prev) => ({ ...prev, [key]: value ?? 0 }))

  const updateSpecial = (key: string, value: number | null) =>
    setStatusForm((prev) => ({
      ...prev,
      special_work: { ...prev.special_work, [key]: value ?? 0 },
    }))

  return (
    // 内联 flexDirection：antd cssinjs 按组件挂载顺序插入样式，本页顺序下
    // `.ant-space` 基础规则会排在 `.ant-space-vertical` 之后把方向覆盖为 row
    <Space
      orientation="vertical"
      size={12}
      style={{ display: 'flex', flexDirection: 'column' }}
    >
      {!permissions.canAccess && (
        <PlatformNotice
          type="warning"
          message="无权访问安全承诺页面"
          description="请联系管理员在系统设置中为你授予「安全承诺」页面权限。"
        />
      )}
      {error && (
        <PlatformNotice
          type="error"
          message="安全承诺加载失败"
          description={error}
          showRulesLink={false}
          action={
            <Button size="small" onClick={() => void loadByDate(viewDate)}>
              重试
            </Button>
          }
        />
      )}
      {!isToday && !error && (
        <PlatformNotice
          type="info"
          message={`正在查看 ${viewDate} 的历史日报（只读）`}
          description="历史日报不可编辑；切换回今天可继续填报与发布。"
          showRulesLink={false}
        />
      )}

      {/* ── 页头 ── */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 12,
        }}
      >
        <Space size={12} wrap>
          <Typography.Title level={4} style={{ margin: 0 }}>
            安全承诺
          </Typography.Title>
          <DatePicker
            value={dayjs(viewDate)}
            allowClear={false}
            disabledDate={(current) => current.isAfter(dayjs(), 'day')}
            onChange={(d) => {
              if (d) {
                const next = d.format('YYYY-MM-DD')
                setViewDate(next)
                void loadByDate(next)
              }
            }}
          />
          {report?.safety_confirmed_at ? (
            <Tag color="green">
              安全部已确认（
              {report?.safety_confirm_source === 'feishu' ? '飞书' : '平台'}）
            </Tag>
          ) : (
            <Tag color="orange">待安全部确认</Tag>
          )}
          {report?.fill_source && (
            <Tag>
              {report.fill_source === 'feishu_summary'
                ? '车间汇总'
                : report.fill_source === 'feishu'
                  ? '飞书填报'
                  : '网页填报'}
            </Tag>
          )}
          {wsProgress && (
            <Tag color={wsProgress.filled >= wsProgress.total ? 'green' : 'blue'}>
              车间填报 {wsProgress.filled}/{wsProgress.total}
            </Tag>
          )}
        </Space>
        <Space wrap>
          <Button
            icon={<SettingOutlined />}
            onClick={() => void openWsConfig()}
          >
            车间填报配置
          </Button>
          {!readOnly && report && (
            <>
              <Button
                icon={<ReloadOutlined />}
                loading={assessing}
                onClick={() => void runAssessment()}
              >
                {risk ? '重新 AI 研判' : 'AI 风险研判'}
              </Button>
              {report?.safety_confirmed_at ? (
                <Button icon={<SendOutlined />} disabled>
                  已确认并推送签署
                </Button>
              ) : (
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={() => {
                    // 承诺人默认取配置的主要负责人（配置谁显示谁）
                    if (!publisherName.trim() && mainSigner?.name) {
                      setPublisherName(mainSigner.name)
                    }
                    setPublishOpen(true)
                  }}
                >
                  确认并推送签署
                </Button>
              )}
            </>
          )}
        </Space>
      </div>

      {!report && !error && (
        <div style={{ textAlign: 'center', padding: 48 }}>
          <Spin tip="加载安全承诺日报…" />
        </div>
      )}

      {report && (
        <>
          {/* ── 承诺公告：生产企业状态 + 企业承诺（照风险预警平台公告）── */}
          <Card
            size="small"
            data-testid="commitment-announcement"
            extra={
              <Space wrap>
                {isToday &&
                  permissions.canOperate &&
                  (statusEditing ? (
                    <>
                      <Button
                        size="small"
                        type="primary"
                        loading={statusSaving}
                        onClick={() => void saveStatus()}
                      >
                        保存
                      </Button>
                      <Button
                        size="small"
                        onClick={() => {
                          setStatusEditing(false)
                          setStatusForm({
                            ...(report.enterprise_status ?? {}),
                          } as EnterpriseStatus)
                        }}
                      >
                        取消
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="small"
                      data-testid="status-edit"
                      icon={<EditOutlined />}
                      onClick={() => {
                        setStatusForm({
                          ...(report.enterprise_status ?? {}),
                        } as EnterpriseStatus)
                        setStatusEditing(true)
                      }}
                    >
                      编辑
                    </Button>
                  ))}
                <Button size="small">
                  <a
                    href={`/api/v1/safety/safety-commitments/${report.id}/download`}
                    style={{ textDecoration: 'none', color: 'inherit' }}
                  >
                    下载承诺公告（PDF）
                  </a>
                </Button>
              </Space>
            }
          >
            {statusEditing ? (
              <>
            {/* 编辑态：全部填报项（与安全部汇总卡同结构） */}
            {sectionTitle('生产企业状态')}
            <Row gutter={[16, 16]}>
              {numField('生产装置总套数', status.workshop_total, (v) =>
                updateNum('workshop_total', v)
              )}
              {numField('正在运行装置套数', status.workshop_running, (v) =>
                updateNum('workshop_running', v)
              )}
              {numField('已停产装置套数', status.workshop_stopped, (v) =>
                updateNum('workshop_stopped', v)
              )}
              {numField('检修装置套数', status.workshop_maintenance, (v) =>
                updateNum('workshop_maintenance', v)
              )}
              {numField('试生产装置套数', status.trial_production_count, (v) =>
                updateNum('trial_production_count', v)
              )}
              {numField('正在开车装置套数', status.startup_count, (v) =>
                updateNum('startup_count', v)
              )}
              {numField('正在停车装置套数', status.shutdown_count, (v) =>
                updateNum('shutdown_count', v)
              )}
            </Row>
            <div style={{ margin: '16px 0 8px', fontWeight: 600 }}>
              当日特殊危险作业
            </div>
            <Row gutter={[16, 16]}>
              {numField('特殊作业总数', status.special_work_total, (v) =>
                updateNum('special_work_total', v)
              )}
              {numField('特级动火作业', special.hot_work_special, (v) =>
                updateSpecial('hot_work_special', v)
              )}
              {numField('一级动火作业', special.hot_work_level1, (v) =>
                updateSpecial('hot_work_level1', v)
              )}
              {numField('二级动火作业', special.hot_work_level2, (v) =>
                updateSpecial('hot_work_level2', v)
              )}
              {numField('进入受限空间作业', special.confined_space, (v) =>
                updateSpecial('confined_space', v)
              )}
              {numField('盲板抽堵作业', special.blind_plate, (v) =>
                updateSpecial('blind_plate', v)
              )}
              {numField('高处作业', special.height_work, (v) =>
                updateSpecial('height_work', v)
              )}
              {numField('吊装作业', special.lifting, (v) =>
                updateSpecial('lifting', v)
              )}
              {numField('临时用电作业', special.temporary_electricity, (v) =>
                updateSpecial('temporary_electricity', v)
              )}
              {numField('动土作业', special.excavation, (v) =>
                updateSpecial('excavation', v)
              )}
              {numField('断路作业', special.road_breaking, (v) =>
                updateSpecial('road_breaking', v)
              )}
              {numField('检维修作业', special.maintenance, (v) =>
                updateSpecial('maintenance', v)
              )}
              {numField('其他危险作业', special.other, (v) =>
                updateSpecial('other', v)
              )}
            </Row>
            <Row gutter={[16, 16]}>
              {triField(
                '是否存在易燃易爆介质的重大危险源罐区防火堤内动火',
                boolToTri(status.dike_hot_work),
                (v) =>
                  setStatusForm((prev) => ({
                    ...prev,
                    dike_hot_work: triToBool(v),
                  }))
              )}
            </Row>
            <div style={{ margin: '16px 0 8px', fontWeight: 600 }}>
              隐患 / 承包商 / 重大危险源
            </div>
            <Row gutter={[16, 16]}>
              {numField(
                '一般安全生产隐患条数',
                status.hazard_count,
                (v) => updateNum('hazard_count', v),
                6
              )}
              {numField(
                '当日生产厂区内在岗职工人数',
                status.on_duty_staff_count,
                (v) => updateNum('on_duty_staff_count', v),
                6
              )}
              {numField(
                '作业承包商人员数',
                status.contractor_staff_count,
                (v) => updateNum('contractor_staff_count', v),
                6
              )}
              {triField('隐患是否整改', boolToTri(status.hazard_rectified), (v) =>
                setStatusForm((prev) => ({
                  ...prev,
                  hazard_rectified: triToBool(v),
                }))
              )}
              {triField(
                '未整改隐患是否制定临时安全措施',
                boolToTri(status.hazard_temp_measures),
                (v) =>
                  setStatusForm((prev) => ({
                    ...prev,
                    hazard_temp_measures: triToBool(v),
                  }))
              )}
              {triField('是否有承包商作业', boolToTri(status.contractor_work ?? false), (v) =>
                setStatusForm((prev) => ({
                  ...prev,
                  contractor_work: triToBool(v) ?? false,
                }))
              )}
              {triField(
                '承包商是否已培训及落实现场安全措施',
                boolToTri(status.contractor_trained),
                (v) =>
                  setStatusForm((prev) => ({
                    ...prev,
                    contractor_trained: triToBool(v),
                  }))
              )}
              {triField(
                '储区、仓库等重大危险源是否处于安全状态',
                boolToTri(status.major_hazard_safe),
                (v) =>
                  setStatusForm((prev) => ({
                    ...prev,
                    major_hazard_safe: triToBool(v),
                  }))
              )}
              {triField(
                '重大危险源安全包保责任制是否落实',
                boolToTri(status.responsibility_implemented),
                (v) =>
                  setStatusForm((prev) => ({
                    ...prev,
                    responsibility_implemented: triToBool(v),
                  }))
              )}
            </Row>
            </>
            ) : (
              <>
            {/* 公告态：条目与顺序照风险预警平台公告 */}
            {sectionTitle('生产企业状态')}
            <div
              data-testid="commitment-status-view"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 24,
                alignItems: 'stretch',
              }}
            >
              <div style={{ flex: '1 1 520px', minWidth: 0 }}>
                {statusRow([
                  statusItem(
                    '生产装置总套数',
                    `${status.workshop_total ?? 0}套`,
                  ),
                  statusItem(
                    '正在运行装置套数',
                    `${status.workshop_running ?? 0}套`,
                  ),
                  statusItem(
                    '已停产装置套数',
                    `${status.workshop_stopped ?? 0}套`,
                    '①',
                  ),
                ])}
                {statusRow([
                  statusItem(
                    '正在开车装置套数',
                    `${status.startup_count ?? 0}套`,
                  ),
                  statusItem(
                    '正在停车装置套数',
                    `${status.shutdown_count ?? 0}套`,
                  ),
                  statusItem(
                    '企业是否处于试生产期',
                    status.trial_production_count ? '是' : '否',
                    '②',
                  ),
                ])}
                <Typography.Text
                  type="secondary"
                  style={{
                    fontSize: 12,
                    display: 'block',
                    borderBottom: `1px solid ${token.colorBorderSecondary}`,
                    paddingBottom: 4,
                    marginBottom: 8,
                  }}
                >
                  注:生产装置总套数(包括试生产装置数)=正在运行装置套数+已停产装置套数+正在停车装置套数+正在开车装置套数
                </Typography.Text>
                {statusRow([
                  statusItem('特级动火作业', `${special.hot_work_special ?? 0}处`),
                  statusItem('一级动火作业', `${special.hot_work_level1}处`),
                  statusItem('二级动火作业', `${special.hot_work_level2}处`),
                ])}
                <div style={{ textAlign: 'center', marginBottom: 6 }}>
                  {statusItem(
                    '是否存在易燃易爆介质的重大危险源罐区防火堤内动火',
                    status.dike_hot_work ? '是' : '否',
                    '③',
                  )}
                </div>
                {statusRow([
                  statusItem('进入受限空间作业', `${special.confined_space}处`),
                  statusItem('盲板抽堵作业', `${special.blind_plate ?? 0}处`),
                  statusItem('高处作业', `${special.height_work}处`),
                ])}
                {statusRow([
                  statusItem('吊装作业', `${special.lifting ?? 0}处`),
                  statusItem(
                    '临时用电作业',
                    `${special.temporary_electricity ?? 0}处`,
                  ),
                  statusItem('动土作业', `${special.excavation ?? 0}处`),
                ])}
                {statusRow([
                  statusItem('断路作业', `${special.road_breaking ?? 0}处`),
                  statusItem('检维修作业', `${special.maintenance ?? 0}处`),
                  statusItem('是否有承包商作业', status.contractor_work ? '是' : '否'),
                ])}
              </div>
              <div
                data-testid="commitment-risk-box"
                style={{
                  flex: '0 0 176px',
                  border: `1px solid ${riskBoxColor}`,
                  borderRadius: token.borderRadiusLG,
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 8,
                  padding: 16,
                }}
              >
                <WarningFilled
                  aria-label="风险等级图标"
                  style={{ fontSize: 56, color: riskBoxColor }}
                />
                <span
                  style={{
                    fontSize: 24,
                    fontWeight: 700,
                    letterSpacing: 2,
                    color: riskBoxColor,
                  }}
                >
                  {risk ? `${risk.risk_level}风险` : '未研判'}
                </span>
              </div>
            </div>
            <Button
              type="link"
              size="small"
              style={{ paddingLeft: 0, marginTop: 4 }}
              onClick={() => setOtherOpen((open) => !open)}
            >
              {otherOpen ? '收起其他填报项' : '其他填报项'}
            </Button>
            {otherOpen && (
              <div
                data-testid="commitment-status-other"
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: '4px 24px',
                  marginTop: 4,
                }}
              >
                {statusItem('检修装置套数', status.workshop_maintenance ?? 0)}
                {statusItem('特殊作业总数', status.special_work_total ?? 0)}
                {statusItem('其他危险作业', special.other)}
                {statusItem('当日生产厂区内在岗职工人数', status.on_duty_staff_count ?? 0)}
                {statusItem(
                  '作业承包商人员数',
                  status.contractor_staff_count ?? 0,
                )}
                {statusItem('一般安全生产隐患条数', status.hazard_count ?? 0)}
                {statusItem('隐患是否整改', triLabel(status.hazard_rectified))}
                {statusItem(
                  '未整改隐患是否制定临时安全措施',
                  triLabel(status.hazard_temp_measures),
                )}
                {statusItem(
                  '承包商是否已培训及落实现场安全措施',
                  triLabel(status.contractor_trained),
                )}
                {statusItem(
                  '储区、仓库等重大危险源是否处于安全状态',
                  triLabel(status.major_hazard_safe),
                )}
                {statusItem(
                  '重大危险源安全包保责任制是否落实',
                  triLabel(status.responsibility_implemented),
                )}
              </div>
            )}
              </>
            )}

            {/* ── 企业承诺：正文 + 主要负责人落款（签名 + 时间）── */}
            <div
              style={{
                borderTop: `1px solid ${token.colorBorder}`,
                margin: '4px -12px 0',
                padding: '12px 12px 0',
              }}
            >
              {sectionTitle(
                '企业承诺',
                isToday &&
                  permissions.canOperate &&
                  (commitmentEditing ? (
                    <Space size={4}>
                      <Button
                        size="small"
                        type="primary"
                        loading={commitmentSaving}
                        onClick={() => void saveCommitmentText()}
                      >
                        保存
                      </Button>
                      <Button
                        size="small"
                        onClick={() => {
                          setCommitmentEditing(false)
                          setCommitmentDraft(report.commitment_text ?? '')
                        }}
                      >
                        取消
                      </Button>
                    </Space>
                  ) : (
                    <Button
                      size="small"
                      data-testid="commitment-text-edit"
                      icon={<EditOutlined />}
                      onClick={() => {
                        setCommitmentDraft(report.commitment_text ?? '')
                        setCommitmentEditing(true)
                      }}
                    >
                      编辑
                    </Button>
                  )),
              )}
              {commitmentEditing ? (
                <Input.TextArea
                  rows={6}
                  value={commitmentDraft}
                  onChange={(e) => setCommitmentDraft(e.target.value)}
                />
              ) : (
                <div
                  data-testid="commitment-paragraph"
                  style={{
                    whiteSpace: 'pre-wrap',
                    lineHeight: 2,
                    fontSize: 14,
                    textIndent: '2em',
                  }}
                >
                  {commitmentParagraph}
                </div>
              )}
              {!commitmentEditing && (
                <div
                  style={{ textAlign: 'right', marginTop: 12 }}
                  data-testid="commitment-signature-block"
                >
                  <div style={{ fontSize: 14 }}>主要负责人：{mainPersonName}</div>
                  {mainSigner?.signed ? (
                    <div>
                      {/* eslint-disable-next-line @next/next/no-img-element -- 签名图数据接口返回 PNG，无需 next/image 优化 */}
                      <img
                        src={`/api/v1/safety/safety-commitments/signature-image?date=${viewDate}&signer=${encodeURIComponent(mainSigner.open_id)}`}
                        alt="承诺人签名"
                        style={{
                          maxHeight: 60,
                          marginTop: 4,
                          background: 'var(--color-canvas)',
                          padding: '2px 8px',
                          borderRadius: 4,
                        }}
                        onError={(e) => {
                          ;(e.target as HTMLImageElement).style.display =
                            'none'
                        }}
                      />
                      <Typography.Text
                        type="secondary"
                        style={{ fontSize: 11, display: 'block' }}
                      >
                        ✍️ 手写签名
                      </Typography.Text>
                    </div>
                  ) : mainSigner ? (
                    <Tag style={{ marginTop: 4 }}>待签署</Tag>
                  ) : null}
                  {report.published_at && (
                    <div style={{ marginTop: 4 }}>
                      {formatCnDateTimeSec(report.published_at)}
                    </div>
                  )}
                </div>
              )}
            </div>
          </Card>

        </>
      )}

      {/* ── 发布确认弹窗 ── */}
      <Modal
        title="发布当日承诺公告"
        open={publishOpen}
        onCancel={() => setPublishOpen(false)}
        confirmLoading={publishing}
        onOk={() => void doPublish()}
        okText="确认发布"
        cancelText="取消"
      >
        <Space orientation="vertical" size={12} style={{ display: 'flex' }}>
          <Typography.Paragraph>
            依据《危险化学品企业安全风险研判与承诺公告制度》（应急〔2018〕74号），
            请确认当日装置、罐区、仓库处于安全运行状态，重大隐患已落实治理措施，
            主要风险得到有效管控后，以主要负责人名义发布当日承诺公告。
          </Typography.Paragraph>
          <div>
            <Typography.Text strong>承诺人（主要负责人）</Typography.Text>
            <Input
              style={{ marginTop: 4 }}
              value={publisherName}
              placeholder="请输入主要负责人姓名"
              onChange={(e) => setPublisherName(e.target.value)}
            />
          </div>
        </Space>
      </Modal>


      {/* ── 车间填报配置抽屉 ── */}
      <Drawer
        title="车间填报配置"
        size={720}
        destroyOnHidden
        open={wsConfigOpen}
        onClose={() => setWsConfigOpen(false)}
        footer={
          <Space>
            <Button
              type="primary"
              loading={wsSaving}
              onClick={() => void saveWsConfigs()}
            >
              保存配置
            </Button>
            <Button onClick={() => setWsConfigOpen(false)}>关闭</Button>
          </Space>
        }
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          每日推送时间到后，各车间填报人收到本车间企业状态填报卡；全部车间填齐后
          自动汇总，到汇总时间推送安全部人员确认。车间名含括号
          身份（如 201二车间（多拉）），请勿删改括号。
        </Typography.Paragraph>
        {wsConfigs.map((row, idx) => (
          <Card
            key={row.id}
            size="small"
            style={{ marginBottom: 8 }}
            title={row.workshop_name}
            extra={
              <Space>
                <Switch
                  size="small"
                  checked={row.is_enabled}
                  onChange={(checked) =>
                    setWsConfigs((prev) =>
                      prev.map((item, i) =>
                        i === idx ? { ...item, is_enabled: checked } : item
                      )
                    )
                  }
                />
                <Button
                  type="text"
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() =>
                    setWsConfigs((prev) => prev.filter((_, i) => i !== idx))
                  }
                />
              </Space>
            }
          >
            <Space direction="vertical" style={{ width: '100%' }} size={6}>
              <Input
                value={row.workshop_name}
                placeholder="车间名称"
                onChange={(e) =>
                  setWsConfigs((prev) =>
                    prev.map((item, i) =>
                      i === idx ? { ...item, workshop_name: e.target.value } : item
                    )
                  )
                }
              />
              <Select
                showSearch
                allowClear
                filterOption={false}
                style={{ width: '100%' }}
                placeholder="搜索姓名选择填报负责人（已绑定飞书的人员）"
                value={row.reporter_open_id || undefined}
                onFocus={() => void searchWsPersonnel('')}
                options={
                  row.reporter_open_id &&
                  !wsPersonOptions.some(
                    (opt) => opt.value === row.reporter_open_id
                  )
                    ? [
                        ...wsPersonOptions,
                        {
                          label: row.reporter_name || row.reporter_open_id,
                          value: row.reporter_open_id,
                        },
                      ]
                    : wsPersonOptions
                }
                onChange={(value, option) =>
                  setWsConfigs((prev) =>
                    prev.map((item, i) =>
                      i === idx
                        ? {
                            ...item,
                            reporter_open_id: (value as string) ?? '',
                            reporter_name: value
                              ? String(
                                  (option as { label?: string })?.label ?? ''
                                ).replace(/（.*）$/, '')
                              : '',
                          }
                        : item
                    )
                  )
                }
              />
            </Space>
          </Card>
        ))}
        <Button
          block
          icon={<PlusOutlined />}
          onClick={() =>
            setWsConfigs((prev) => [
              ...prev,
              {
                id: '',
                workshop_name: '',
                reporter_open_id: '',
                reporter_name: '',
                sort_order: prev.length,
                is_enabled: true,
              },
            ])
          }
        >
          新增车间
        </Button>
      </Drawer>
    </Space>
  )
}

export default SafetyCommitmentPanel
