'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Col,
  Form,
  Input,
  Modal,
  Popconfirm,
  Radio,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import {
  createAuthorizationFdaEntry,
  createAuthorizationLedgerMain,
  createAuthorizationLedgerUpdate,
  deleteAuthorizationFdaEntry,
  deleteAuthorizationLedgerMain,
  deleteAuthorizationLedgerUpdate,
  readAuthorizationFdaRecords,
  readAuthorizationLedgerRecords,
  updateAuthorizationFdaEntry,
  updateAuthorizationLedgerMain,
  updateAuthorizationLedgerUpdate,
} from '@/actions/registration'
import { AuthorizationLetterDashboard } from '@/components/registration'
import { fetchAuthorizationFdaExport, fetchAuthorizationLedgerExport } from '@/lib/api/client/registration'
import { getActionErrorMessage, unwrapServerActionResult, type ServerActionResult } from '@/lib/server-action-result'
import type {
  AuthorizationFdaEntryInput,
  AuthorizationFdaRecord,
  AuthorizationLedgerMainCreateInput,
  AuthorizationLedgerMainUpdateInput,
  AuthorizationLedgerMainRecord,
  AuthorizationLedgerUpdateCreateInput,
  AuthorizationLedgerUpdateRecord,
  AuthorizationLedgerUpdateUpdateInput,
} from '@/types/registration'

const STATUS_OPTIONS = ['待确认', '未递交', '已递交', '待更新', '已收回']

type LedgerUpdateFormValues = AuthorizationLedgerUpdateCreateInput
type LedgerMainFormValues = Omit<AuthorizationLedgerMainCreateInput, 'initial_update'> & LedgerUpdateFormValues

const EMPTY_LEDGER_MAIN_FORM_VALUES: LedgerMainFormValues = {
  product_name: '',
  market_name: '',
  source_sequence: '',
  authorization_file_name: '',
  quality_standard: '',
  company_name: '',
  country: '',
  customer_code: '',
  purpose: '',
  authorization_date: '',
  handler: '',
  status: '待确认',
  remarks: '',
}

const EMPTY_LEDGER_UPDATE_FORM_VALUES: LedgerUpdateFormValues = {
  authorization_date: '',
  handler: '',
  remarks: '',
}

const EMPTY_FDA_FORM_VALUES: AuthorizationFdaEntryInput = {
  product_name: '',
  source_sequence: null,
  company_name: '',
  address: '',
  reference_number: '',
  loa_date: '',
  submission_date: '',
  referenced_sections: '',
}

const docCellStyle = {
  border: '1px solid var(--color-hairline)',
  padding: '10px 8px',
  verticalAlign: 'middle' as const,
  textAlign: 'center' as const,
  wordBreak: 'break-word' as const,
  whiteSpace: 'pre-wrap' as const,
}

const docCellStyleCentered = {
  ...docCellStyle,
}

const fdaTableHeaderCellStyle = {
  textAlign: 'center' as const,
  verticalAlign: 'middle' as const,
  fontSize: 14,
  lineHeight: 1.75,
  fontWeight: 600,
  padding: '10px 8px',
}

const fdaTableBodyCellStyle = {
  textAlign: 'center' as const,
  verticalAlign: 'middle' as const,
  fontSize: 14,
  lineHeight: 1.75,
  padding: '10px 8px',
  whiteSpace: 'pre-wrap' as const,
  wordBreak: 'break-word' as const,
}

interface AuthorizationLetterClientProps {
  initialLedger: ServerActionResult<AuthorizationLedgerMainRecord[]>
  initialFda: ServerActionResult<AuthorizationFdaRecord[]>
}

interface LedgerDocumentSection {
  product_name: string
  records: AuthorizationLedgerMainRecord[]
}

type LedgerMainModalMode = 'create' | 'edit'
type LedgerUpdateModalMode = 'create' | 'edit'

export function buildLedgerGroupKey(record: AuthorizationLedgerMainRecord): string {
  return [
    record.product_name,
    record.market_name || '',
    record.source_sequence || '',
    record.authorization_file_name || '',
    record.quality_standard || '',
    record.company_name || '',
    record.country || '',
    record.customer_code || '',
    record.purpose || '',
  ].join('||')
}

export function normalizeNullableText(value: string | null | undefined): string | null {
  const normalized = String(value || '').trim()
  return normalized || null
}

export function normalizeRequiredText(value: string | null | undefined): string {
  return String(value || '').trim()
}

export function displayText(value: string | null | undefined): string {
  return normalizeRequiredText(value) || '-'
}

export function buildSelectOptions(values: Array<string | null | undefined>) {
  return Array.from(new Set(values.filter((value): value is string => Boolean(value)))).map((value) => ({
    label: value,
    value,
  }))
}

function matchesAuthorizationKeyword(keyword: string, values: Array<string | null | undefined>) {
  return values.some((value) => value?.toLowerCase().includes(keyword))
}

export function getLedgerDateSortValue(value: string | null | undefined): number {
  const normalized = String(value || '').trim()
  if (!normalized) {
    return Number.MAX_SAFE_INTEGER
  }

  const match = normalized.match(/^(\d{4})[./-](\d{1,2})[./-](\d{1,2})$/)
  if (!match) {
    return Number.MAX_SAFE_INTEGER
  }

  const [, year, month, day] = match
  return Number(`${year}${month.padStart(2, '0')}${day.padStart(2, '0')}`)
}

export function sortLedgerUpdates(updates: AuthorizationLedgerUpdateRecord[]): AuthorizationLedgerUpdateRecord[] {
  return [...updates].sort((a, b) => {
    const sortOrderCompare = a.sort_order - b.sort_order
    if (sortOrderCompare !== 0) {
      return sortOrderCompare
    }

    return String(a.id).localeCompare(String(b.id), 'zh-CN')
  })
}

export function normalizeLedgerRecord(record: AuthorizationLedgerMainRecord): AuthorizationLedgerMainRecord {
  return {
    ...record,
    updates: sortLedgerUpdates(record.updates),
  }
}

export function sortLedgerRecords(records: AuthorizationLedgerMainRecord[]): AuthorizationLedgerMainRecord[] {
  return [...records].map(normalizeLedgerRecord).sort((a, b) => {
    const productCompare = String(a.product_name || '').localeCompare(String(b.product_name || ''), 'zh-CN')
    if (productCompare !== 0) {
      return productCompare
    }

    const marketCompare = String(a.market_name || '').localeCompare(String(b.market_name || ''), 'zh-CN')
    if (marketCompare !== 0) {
      return marketCompare
    }

    const groupCompare = buildLedgerGroupKey(a).localeCompare(buildLedgerGroupKey(b), 'zh-CN')
    if (groupCompare !== 0) {
      return groupCompare
    }

    const dateCompare =
      getLedgerDateSortValue(a.updates[0]?.authorization_date) -
      getLedgerDateSortValue(b.updates[0]?.authorization_date)
    if (dateCompare !== 0) {
      return dateCompare
    }

    return String(a.id).localeCompare(String(b.id), 'zh-CN')
  })
}

export function buildLedgerMainCreatePayload(values: LedgerMainFormValues): AuthorizationLedgerMainCreateInput {
  return {
    product_name: normalizeRequiredText(values.product_name),
    market_name: normalizeNullableText(values.market_name),
    source_sequence: normalizeNullableText(values.source_sequence),
    authorization_file_name: normalizeRequiredText(values.authorization_file_name),
    quality_standard: normalizeNullableText(values.quality_standard),
    company_name: normalizeNullableText(values.company_name),
    country: normalizeNullableText(values.country),
    customer_code: normalizeNullableText(values.customer_code),
    purpose: normalizeNullableText(values.purpose),
    status: normalizeNullableText(values.status) || '待确认',
    initial_update: {
      authorization_date: normalizeNullableText(values.authorization_date),
      handler: normalizeNullableText(values.handler),
      remarks: normalizeNullableText(values.remarks),
    },
  }
}

export function buildLedgerMainUpdatePayload(values: LedgerMainFormValues): AuthorizationLedgerMainUpdateInput {
  return {
    product_name: normalizeRequiredText(values.product_name),
    market_name: normalizeNullableText(values.market_name),
    source_sequence: normalizeNullableText(values.source_sequence),
    authorization_file_name: normalizeRequiredText(values.authorization_file_name),
    quality_standard: normalizeNullableText(values.quality_standard),
    company_name: normalizeNullableText(values.company_name),
    country: normalizeNullableText(values.country),
    customer_code: normalizeNullableText(values.customer_code),
    purpose: normalizeNullableText(values.purpose),
    status: normalizeNullableText(values.status) || '待确认',
  }
}

export function buildLedgerUpdateCreatePayload(values: LedgerUpdateFormValues): AuthorizationLedgerUpdateCreateInput {
  return {
    authorization_date: normalizeNullableText(values.authorization_date),
    handler: normalizeNullableText(values.handler),
    remarks: normalizeNullableText(values.remarks),
  }
}

export function buildLedgerUpdatePatchPayload(values: LedgerUpdateFormValues): AuthorizationLedgerUpdateUpdateInput {
  return {
    authorization_date: normalizeNullableText(values.authorization_date),
    handler: normalizeNullableText(values.handler),
    remarks: normalizeNullableText(values.remarks),
  }
}

export function buildCompanyCountryDisplay(record: AuthorizationLedgerMainRecord): string {
  return [record.company_name, record.country].filter(Boolean).join('\n') || '-'
}

function useAuthorizationList<T>(
  initial: ServerActionResult<T[]>,
  read: () => Promise<ServerActionResult<T[]>>,
  label: string,
  order?: (rows: T[]) => T[],
) {
  const orderResult = (result: ServerActionResult<T[]>): ServerActionResult<T[]> =>
    result.ok && order ? { ok: true, data: order(result.data) } : result
  const [result, setResult] = useState(() => orderResult(initial))
  const [retrying, setRetrying] = useState(false)
  const latestRead = useRef(0)
  const records = useMemo(() => result.ok ? result.data : [], [result])

  async function readLatest() {
    const readId = ++latestRead.current
    setRetrying(true)
    let next: ServerActionResult<T[]>
    try {
      next = orderResult(await read())
    } catch {
      next = { ok: false, message: `${label}暂时无法加载，请稍后重试` }
    }
    if (readId !== latestRead.current) return
    setResult(next)
    setRetrying(false)
  }

  async function write<Receipt>(execute: () => Promise<ServerActionResult<Receipt>>) {
    let receipt: ServerActionResult<Receipt>
    try {
      receipt = await execute()
    } catch (error) {
      void readLatest()
      throw error
    }
    if (receipt.ok || receipt.reference) void readLatest()
    return unwrapServerActionResult(receipt)
  }

  async function retry() {
    if (result.ok || retrying) return
    await readLatest()
  }

  return {
    records,
    ready: result.ok,
    error: result.ok ? undefined : result.message,
    retrying,
    retry,
    write,
  }
}

function AuthorizationListEmpty({
  label, error, retrying, retry, filtered,
}: {
  label: string
  error?: string
  retrying: boolean
  retry: () => Promise<void>
  filtered: boolean
}) {
  if (retrying) return <Typography.Text role="status">{label}正在加载…</Typography.Text>
  if (error) {
    return (
      <Space wrap>
        <Typography.Text role="status">{error}</Typography.Text>
        <Button onClick={() => void retry()} aria-label={`重试加载 ${label}`}>重试</Button>
      </Space>
    )
  }
  return <Typography.Text type="secondary">{filtered ? '当前筛选无匹配记录。' : `${label}暂无记录。`}</Typography.Text>
}

export default function AuthorizationLetterClient({
  initialLedger,
  initialFda,
}: AuthorizationLetterClientProps) {
  const { message } = App.useApp()
  const { canOperate, canDelete, canExport } = usePagePermissions('registration:authorization-letter')
  const [ledgerMainForm] = Form.useForm<LedgerMainFormValues>()
  const [ledgerUpdateForm] = Form.useForm<LedgerUpdateFormValues>()
  const [fdaForm] = Form.useForm<AuthorizationFdaEntryInput>()

  const ledger = useAuthorizationList(
    initialLedger, readAuthorizationLedgerRecords, '市场授权台账', sortLedgerRecords
  )
  const fda = useAuthorizationList(initialFda, readAuthorizationFdaRecords, 'FDA 授权')
  const { records: ledgerRecords } = ledger
  const { records: fdaRecords } = fda

  const [editingLedgerMain, setEditingLedgerMain] = useState<AuthorizationLedgerMainRecord | null>(null)
  const [editingLedgerUpdate, setEditingLedgerUpdate] = useState<AuthorizationLedgerUpdateRecord | null>(null)
  const [updateParentRecord, setUpdateParentRecord] = useState<AuthorizationLedgerMainRecord | null>(null)
  const [editingFdaRecord, setEditingFdaRecord] = useState<AuthorizationFdaRecord | null>(null)

  const [ledgerMainModalMode, setLedgerMainModalMode] = useState<LedgerMainModalMode>('create')
  const [ledgerUpdateModalMode, setLedgerUpdateModalMode] = useState<LedgerUpdateModalMode>('create')

  const [selectedLedgerMainId, setSelectedLedgerMainId] = useState<string | null>(null)
  const [selectedLedgerUpdateId, setSelectedLedgerUpdateId] = useState<string | null>(null)
  const [selectedFdaRecordKey, setSelectedFdaRecordKey] = useState<string | null>(null)

  const [ledgerMainModalOpen, setLedgerMainModalOpen] = useState(false)
  const [ledgerUpdateModalOpen, setLedgerUpdateModalOpen] = useState(false)
  const [fdaModalOpen, setFdaModalOpen] = useState(false)
  const [ledgerMainSubmitting, setLedgerMainSubmitting] = useState(false)
  const [ledgerUpdateSubmitting, setLedgerUpdateSubmitting] = useState(false)
  const [fdaSubmitting, setFdaSubmitting] = useState(false)
  const [exportingFda, setExportingFda] = useState(false)
  const [exportingLedger, setExportingLedger] = useState(false)
  const [statusUpdatingId, setStatusUpdatingId] = useState<string | null>(null)

  const [filters, setFilters] = useState({
    product_name: '',
    market_name: '',
    status: '',
    keyword: '',
  })

  const { product_name: productFilter, market_name: marketFilter } = filters
  const keyword = filters.keyword.trim()
  const searchKeyword = keyword.toLowerCase()

  const productOptions = useMemo(() => {
    return buildSelectOptions([
      ...ledgerRecords
        .filter((item) => !marketFilter || item.market_name === marketFilter)
        .map((item) => item.product_name),
      ...(marketFilter ? [] : fdaRecords.map((item) => item.product_name)),
      productFilter,
    ])
  }, [marketFilter, productFilter, fdaRecords, ledgerRecords])

  const marketOptions = useMemo(
    () => buildSelectOptions([
      ...ledgerRecords
        .filter((item) => !productFilter || item.product_name === productFilter)
        .map((item) => item.market_name),
      marketFilter,
    ]),
    [marketFilter, productFilter, ledgerRecords]
  )

  const filteredLedgerRecords = useMemo(() => {
    return ledgerRecords.filter((item) => {
      const matchesProduct = !productFilter || item.product_name === productFilter
      const matchesMarket = !marketFilter || item.market_name === marketFilter
      const matchesStatus = !filters.status || item.status === filters.status
      return matchesProduct && matchesMarket && matchesStatus && (
        !searchKeyword ||
        matchesAuthorizationKeyword(searchKeyword, [
          item.product_name,
          item.market_name,
          item.source_sequence,
          item.authorization_file_name,
          item.quality_standard,
          item.company_name,
          item.country,
          item.customer_code,
          item.purpose,
          item.status,
        ]) ||
        item.updates.some((update) => matchesAuthorizationKeyword(
          searchKeyword, [update.authorization_date, update.handler, update.remarks]
        ))
      )
    })
  }, [marketFilter, productFilter, searchKeyword, filters.status, ledgerRecords])

  const filteredFdaRecords = useMemo(() => {
    return fdaRecords.filter((item) => {
      const matchesProduct = !productFilter || item.product_name === productFilter
      return matchesProduct && (
        !searchKeyword ||
        matchesAuthorizationKeyword(searchKeyword, [
          item.product_name,
          item.company_name,
          item.address,
          item.reference_number,
          item.loa_date,
          item.submission_date,
          item.referenced_sections,
        ])
      )
    })
  }, [productFilter, fdaRecords, searchKeyword])

  const firstFdaProduct = filteredFdaRecords[0]?.product_name
  const fdaExportProduct = firstFdaProduct?.trim() &&
    filteredFdaRecords.every((record) => record.product_name === firstFdaProduct)
    ? firstFdaProduct
    : undefined

  const firstLedgerRecord = filteredLedgerRecords[0]
  const ledgerExportScope = firstLedgerRecord?.product_name?.trim() &&
    firstLedgerRecord.market_name?.trim() &&
    filteredLedgerRecords.every((record) =>
      record.product_name === firstLedgerRecord.product_name &&
      record.market_name === firstLedgerRecord.market_name
    )
    ? { product_name: firstLedgerRecord.product_name, market_name: firstLedgerRecord.market_name }
    : undefined

  const exportPermissionHint = canExport ? undefined : '需要敏感导出权限'
  const fdaExportHint = exportPermissionHint ?? fda.error ?? (!fdaExportProduct
    ? (filteredFdaRecords.length ? '请筛选到单一产品' : '当前筛选无可导出记录')
    : undefined)
  const ledgerExportHint = exportPermissionHint ?? ledger.error ?? (!ledgerExportScope
    ? (filteredLedgerRecords.length ? '请筛选到单一产品和市场' : '当前筛选无可导出记录')
    : undefined)

  const filteredFdaSequenceMap = useMemo(() => {
    return new Map(
      filteredFdaRecords.map((record, index) => [
        record.id || `${record.product_name}-${record.sequence}-${record.company_name}`,
        index + 1,
      ])
    )
  }, [filteredFdaRecords])

  const filteredLedgerSequenceMap = useMemo(() => {
    return new Map(filteredLedgerRecords.map((record, index) => [record.id, index + 1]))
  }, [filteredLedgerRecords])

  const ledgerDocumentSections = useMemo<LedgerDocumentSection[]>(() => {
    const sections = new Map<string, LedgerDocumentSection>()

    filteredLedgerRecords.forEach((record) => {
      const productName = record.product_name || '未命名产品'
      const currentSection: LedgerDocumentSection = sections.get(productName) || {
        product_name: productName,
        records: [],
      }

      currentSection.records.push(record)
      sections.set(productName, currentSection)
    })

    return Array.from(sections.values())
  }, [filteredLedgerRecords])

  const selectedLedgerMain = useMemo(() => {
    return filteredLedgerRecords.find((record) => record.id === selectedLedgerMainId) || filteredLedgerRecords[0] || null
  }, [filteredLedgerRecords, selectedLedgerMainId])

  const selectedLedgerMainEffectiveId = selectedLedgerMain?.id || null

  const selectedLedgerUpdate = useMemo(() => {
    if (!selectedLedgerMain) {
      return null
    }

    return (
      selectedLedgerMain.updates.find((update) => update.id === selectedLedgerUpdateId) ||
      selectedLedgerMain.updates[0] ||
      null
    )
  }, [selectedLedgerMain, selectedLedgerUpdateId])

  const selectedLedgerUpdateEffectiveId = selectedLedgerUpdate?.id || null

  const validFdaRecordKeys = useMemo(
    () =>
      filteredFdaRecords.map(
        (record) => record.id || `${record.product_name}-${record.sequence}-${record.company_name}`
      ),
    [filteredFdaRecords]
  )

  const selectedFdaRecordEffectiveKey = useMemo(() => {
    if (!validFdaRecordKeys.length) {
      return null
    }

    return selectedFdaRecordKey && validFdaRecordKeys.includes(selectedFdaRecordKey)
      ? selectedFdaRecordKey
      : validFdaRecordKeys[0]
  }, [selectedFdaRecordKey, validFdaRecordKeys])

  const selectedFdaRecord = useMemo(
    () =>
      filteredFdaRecords.find(
        (record) =>
          (record.id || `${record.product_name}-${record.sequence}-${record.company_name}`) ===
          selectedFdaRecordEffectiveKey
      ) || null,
    [filteredFdaRecords, selectedFdaRecordEffectiveKey]
  )

  useEffect(() => {
    if (!ledgerMainModalOpen) {
      return
    }

    if (ledgerMainModalMode === 'edit' && editingLedgerMain) {
      ledgerMainForm.setFieldsValue({
        product_name: editingLedgerMain.product_name || '',
        market_name: editingLedgerMain.market_name || '',
        source_sequence: editingLedgerMain.source_sequence || '',
        authorization_file_name: editingLedgerMain.authorization_file_name || '',
        quality_standard: editingLedgerMain.quality_standard || '',
        company_name: editingLedgerMain.company_name || '',
        country: editingLedgerMain.country || '',
        customer_code: editingLedgerMain.customer_code || '',
        purpose: editingLedgerMain.purpose || '',
        authorization_date: '',
        handler: '',
        status: editingLedgerMain.status || '待确认',
        remarks: '',
      })
      return
    }

    ledgerMainForm.setFieldsValue({
      ...EMPTY_LEDGER_MAIN_FORM_VALUES,
      product_name: productFilter || '',
      market_name: marketFilter || '',
      status: filters.status || '待确认',
    })
  }, [
    editingLedgerMain,
    marketFilter,
    productFilter,
    filters.status,
    ledgerMainForm,
    ledgerMainModalMode,
    ledgerMainModalOpen,
  ])

  useEffect(() => {
    if (!ledgerUpdateModalOpen) {
      return
    }

    if (ledgerUpdateModalMode === 'edit' && editingLedgerUpdate) {
      ledgerUpdateForm.setFieldsValue({
        authorization_date: editingLedgerUpdate.authorization_date || '',
        handler: editingLedgerUpdate.handler || '',
        remarks: editingLedgerUpdate.remarks || '',
      })
      return
    }

    ledgerUpdateForm.setFieldsValue(EMPTY_LEDGER_UPDATE_FORM_VALUES)
  }, [editingLedgerUpdate, ledgerUpdateForm, ledgerUpdateModalMode, ledgerUpdateModalOpen])

  useEffect(() => {
    if (!fdaModalOpen) {
      return
    }

    if (editingFdaRecord) {
      fdaForm.setFieldsValue({
        product_name: editingFdaRecord.product_name || '',
        source_sequence: editingFdaRecord.sequence || null,
        company_name: editingFdaRecord.company_name || '',
        address: editingFdaRecord.address || '',
        reference_number: editingFdaRecord.reference_number || '',
        loa_date: editingFdaRecord.loa_date || '',
        submission_date: editingFdaRecord.submission_date || '',
        referenced_sections: editingFdaRecord.referenced_sections || '',
      })
      return
    }

    fdaForm.setFieldsValue(EMPTY_FDA_FORM_VALUES)
  }, [editingFdaRecord, fdaForm, fdaModalOpen])

  function resetLedgerMainModal() {
    setLedgerMainModalOpen(false)
    setLedgerMainModalMode('create')
    setEditingLedgerMain(null)
    ledgerMainForm.resetFields()
  }

  function resetLedgerUpdateModal() {
    setLedgerUpdateModalOpen(false)
    setLedgerUpdateModalMode('create')
    setEditingLedgerUpdate(null)
    setUpdateParentRecord(null)
    ledgerUpdateForm.resetFields()
  }

  function openCreateLedgerMainModal() {
    if (!canOperate) return
    setLedgerMainModalMode('create')
    setEditingLedgerMain(null)
    setLedgerMainModalOpen(true)
  }

  function openEditLedgerMainModal(record: AuthorizationLedgerMainRecord) {
    if (!canOperate) return
    setLedgerMainModalMode('edit')
    setEditingLedgerMain(record)
    setLedgerMainModalOpen(true)
  }

  function openCreateLedgerUpdateModal(record: AuthorizationLedgerMainRecord) {
    if (!canOperate) return
    setLedgerUpdateModalMode('create')
    setUpdateParentRecord(record)
    setEditingLedgerUpdate(null)
    setLedgerUpdateModalOpen(true)
  }

  function openEditLedgerUpdateModal(
    record: AuthorizationLedgerMainRecord,
    update: AuthorizationLedgerUpdateRecord
  ) {
    if (!canOperate) return
    setLedgerUpdateModalMode('edit')
    setUpdateParentRecord(record)
    setEditingLedgerUpdate(update)
    setLedgerUpdateModalOpen(true)
  }

  function openCreateFdaModal() {
    if (!canOperate) return
    setEditingFdaRecord(null)
    setFdaModalOpen(true)
  }

  function openEditFdaModal(record: AuthorizationFdaRecord) {
    if (!canOperate) return
    setEditingFdaRecord(record)
    setFdaModalOpen(true)
  }

  function selectLedgerRow(record: AuthorizationLedgerMainRecord, update: AuthorizationLedgerUpdateRecord) {
    setSelectedLedgerMainId(record.id)
    setSelectedLedgerUpdateId(update.id)
  }

  async function handleLedgerMainSubmit() {
    if (!canOperate) return
    const values = await ledgerMainForm.validateFields()
    const editing = ledgerMainModalMode === 'edit' ? editingLedgerMain : null
    setLedgerMainSubmitting(true)

    try {
      const saved = await ledger.write(() => editing?.id
        ? updateAuthorizationLedgerMain(editing.id, buildLedgerMainUpdatePayload(values))
        : createAuthorizationLedgerMain(buildLedgerMainCreatePayload(values)))
      setSelectedLedgerMainId(saved.id)
      setSelectedLedgerUpdateId(saved.updates[0]?.id ?? null)
      message.success(editing ? '主记录已更新' : '市场授权已新增')
      resetLedgerMainModal()
    } catch (error) {
      message.error(getActionErrorMessage(error, editing ? '市场授权主记录更新' : '市场授权新增'))
    } finally {
      setLedgerMainSubmitting(false)
    }
  }

  async function handleLedgerUpdateSubmit() {
    if (!canOperate) return
    const mainId = updateParentRecord?.id
    if (!mainId) {
      message.error('未找到对应的主记录')
      return
    }

    const values = await ledgerUpdateForm.validateFields()
    const editing = ledgerUpdateModalMode === 'edit' ? editingLedgerUpdate : null
    setLedgerUpdateSubmitting(true)

    try {
      const saved = await ledger.write(() => editing?.id
        ? updateAuthorizationLedgerUpdate(editing.id, buildLedgerUpdatePatchPayload(values))
        : createAuthorizationLedgerUpdate(mainId, buildLedgerUpdateCreatePayload(values)))
      setSelectedLedgerMainId(mainId)
      setSelectedLedgerUpdateId(saved.id)
      message.success(editing ? '更新子行已更新' : '更新子行已新增')
      resetLedgerUpdateModal()
    } catch (error) {
      message.error(getActionErrorMessage(error, editing ? '市场授权更新子行保存' : '市场授权更新子行新增'))
    } finally {
      setLedgerUpdateSubmitting(false)
    }
  }

  async function handleFdaSubmit() {
    if (!canOperate) return
    const values = await fdaForm.validateFields()
    const editingId = editingFdaRecord?.id
    setFdaSubmitting(true)

    try {
      await fda.write(() => editingId
        ? updateAuthorizationFdaEntry(editingId, values)
        : createAuthorizationFdaEntry(values))
      message.success(editingId ? 'FDA授权已更新' : 'FDA授权已新增')
      setFdaModalOpen(false)
      fdaForm.resetFields()
    } catch (error) {
      message.error(getActionErrorMessage(error, editingId ? 'FDA授权更新' : 'FDA授权新增'))
    } finally {
      setFdaSubmitting(false)
    }
  }

  async function handleDeleteLedgerMain(record: AuthorizationLedgerMainRecord) {
    if (!canDelete) return
    if (!record.id) {
      return
    }

    try {
      await ledger.write(() => deleteAuthorizationLedgerMain(record.id))
      message.success('主记录已删除')
    } catch (error) {
      message.error(getActionErrorMessage(error, '市场授权主记录删除'))
    }
  }

  async function handleDeleteLedgerUpdate(
    record: AuthorizationLedgerMainRecord,
    update: AuthorizationLedgerUpdateRecord
  ) {
    if (!canDelete) return
    if (!record.id || !update.id) {
      return
    }

    if (record.updates.length <= 1) {
      message.warning('当前主记录只剩一条更新，请删除主记录')
      return
    }

    try {
      await ledger.write(() => deleteAuthorizationLedgerUpdate(update.id))
      message.success('更新子行已删除')
    } catch (error) {
      message.error(getActionErrorMessage(error, '市场授权更新子行删除'))
    }
  }

  async function handleDeleteFda(record: AuthorizationFdaRecord) {
    if (!canDelete) return
    const id = record.id
    if (!id) return

    try {
      await fda.write(() => deleteAuthorizationFdaEntry(id))
      message.success('FDA授权已删除')
    } catch (error) {
      message.error(getActionErrorMessage(error, 'FDA授权删除'))
    }
  }

  async function handleExportFda() {
    if (!canExport || !fdaExportProduct) return
    setExportingFda(true)

    try {
      await fetchAuthorizationFdaExport({
        product_name: fdaExportProduct,
        keyword: keyword || undefined,
      })
      message.success('FDA授权已开始下载')
    } catch (error) {
      message.error(getUserErrorMessage(error, 'FDA授权导出失败，请稍后重试'))
    } finally {
      setExportingFda(false)
    }
  }

  async function handleExportLedger() {
    if (!canExport || !ledgerExportScope) return
    setExportingLedger(true)

    try {
      await fetchAuthorizationLedgerExport({
        ...ledgerExportScope,
        status: filters.status || undefined,
        keyword: keyword || undefined,
      })
      message.success('市场授权已开始下载')
    } catch (error) {
      message.error(getUserErrorMessage(error, '市场授权导出失败，请稍后重试'))
    } finally {
      setExportingLedger(false)
    }
  }

  async function handleQuickStatusChange(record: AuthorizationLedgerMainRecord, status: string) {
    if (!canOperate) return
    if (!record.id || record.status === status) {
      return
    }

    setStatusUpdatingId(record.id)

    try {
      await ledger.write(() => updateAuthorizationLedgerMain(record.id, { status }))
      message.success('主记录状态已更新')
    } catch (error) {
      message.error(getActionErrorMessage(error, '市场授权主记录更新'))
    } finally {
      setStatusUpdatingId(null)
    }
  }

  const fdaColumns = [
    {
      title: '序号',
      key: 'display_sequence',
      width: 72,
      fixed: 'left' as const,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (_: unknown, record: AuthorizationFdaRecord) =>
        filteredFdaSequenceMap.get(record.id || `${record.product_name}-${record.sequence}-${record.company_name}`) || '-',
    },
    {
      title: '选择',
      key: 'select',
      width: 72,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (_: unknown, record: AuthorizationFdaRecord) => {
        const recordKey = record.id || `${record.product_name}-${record.sequence}-${record.company_name}`
        return (
          <Radio
            checked={selectedFdaRecordEffectiveKey === recordKey}
            onChange={() => setSelectedFdaRecordKey(recordKey)}
          />
        )
      },
    },
    {
      title: '产品',
      dataIndex: 'product_name',
      key: 'product_name',
      width: 120,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
    },
    {
      title: 'FDA客户/公司',
      dataIndex: 'company_name',
      key: 'company_name',
      width: 260,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
    },
    {
      title: '地址',
      dataIndex: 'address',
      key: 'address',
      width: 360,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (value: string | null | undefined) => value || '-',
    },
    {
      title: 'Reference No.',
      dataIndex: 'reference_number',
      key: 'reference_number',
      width: 140,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (value: string | null | undefined) => value || '-',
    },
    {
      title: 'LOA日期',
      dataIndex: 'loa_date',
      key: 'loa_date',
      width: 150,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (value: string | null | undefined) => value || '-',
    },
    {
      title: '递交日期',
      dataIndex: 'submission_date',
      key: 'submission_date',
      width: 150,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (value: string | null | undefined) => value || '-',
    },
    {
      title: '引用章节',
      dataIndex: 'referenced_sections',
      key: 'referenced_sections',
      width: 150,
      align: 'center' as const,
      onHeaderCell: () => ({ style: fdaTableHeaderCellStyle }),
      onCell: () => ({ style: fdaTableBodyCellStyle }),
      render: (value: string | null | undefined) => value || '-',
    },
  ]

  return (
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      <Card styles={{ body: { padding: 20 } }}>
        <Space wrap size={12}>
          <Select
            allowClear
            aria-label="筛选产品"
            placeholder="筛选产品"
            style={{ width: 180 }}
            options={productOptions}
            value={productFilter || undefined}
            onChange={(value) => setFilters((prev) => ({ ...prev, product_name: value || '' }))}
          />
          <Select
            allowClear
            aria-label="筛选市场"
            placeholder="筛选市场"
            style={{ width: 180 }}
            options={marketOptions}
            value={marketFilter || undefined}
            onChange={(value) => setFilters((prev) => ({ ...prev, market_name: value || '' }))}
          />
          <Select
            allowClear
            aria-label="筛选状态"
            placeholder="筛选状态"
            style={{ width: 160 }}
            options={STATUS_OPTIONS.map((item) => ({ label: item, value: item }))}
            value={filters.status || undefined}
            onChange={(value) => setFilters((prev) => ({ ...prev, status: value || '' }))}
          />
          <Input.Search
            allowClear
            aria-label="搜索授权记录"
            placeholder="搜索客户/用途/备注/FDA公司"
            style={{ width: 320 }}
            value={filters.keyword}
            onChange={(event) =>
              setFilters((prev) => ({ ...prev, keyword: event.target.value }))
            }
          />
        </Space>
      </Card>

      <AuthorizationLetterDashboard
        filteredFdaRecords={fda.ready ? filteredFdaRecords : null}
        filteredLedgerRecords={ledger.ready ? filteredLedgerRecords : null}
      />

      <Card
        title={
          <Space style={{ width: '100%', justifyContent: 'space-between' }}>
            <Space>
              <Typography.Text strong>FDA 授权</Typography.Text>
              {fda.ready && <Tag color="blue">{filteredFdaRecords.length} 条</Tag>}
            </Space>
            <Space>
              <Button disabled={Boolean(fdaExportHint)} title={fdaExportHint} icon={<DownloadOutlined />} loading={exportingFda} onClick={() => void handleExportFda()}>
                导出FDA授权
              </Button>
              <Button disabled={!canOperate} icon={<PlusOutlined />} onClick={openCreateFdaModal}>
                新增FDA授权
              </Button>
              <Button
                icon={<EditOutlined />}
                disabled={!canOperate || !selectedFdaRecord}
                onClick={() => {
                  if (!selectedFdaRecord) {
                    message.warning('请先选择一条FDA授权')
                    return
                  }
                  openEditFdaModal(selectedFdaRecord)
                }}
              >
                编辑选中
              </Button>
              <Popconfirm
                title="确定删除选中的 FDA 授权吗？"
                disabled={!canDelete || !selectedFdaRecord}
                onConfirm={() => {
                  if (!selectedFdaRecord) {
                    message.warning('请先选择一条FDA授权')
                    return Promise.resolve()
                  }
                  return handleDeleteFda(selectedFdaRecord)
                }}
              >
                <Button danger icon={<DeleteOutlined />} disabled={!canDelete || !selectedFdaRecord}>
                  删除选中
                </Button>
              </Popconfirm>
            </Space>
          </Space>
        }
        styles={{ body: { padding: 12 } }}
      >
        <Table<AuthorizationFdaRecord>
          rowKey={(record) => record.id || `${record.product_name}-${record.sequence}-${record.company_name}`}
          columns={fdaColumns}
          dataSource={filteredFdaRecords}
          locale={{
            emptyText: <AuthorizationListEmpty
              label="FDA 授权"
              error={fda.error}
              retrying={fda.retrying}
              retry={fda.retry}
              filtered={fdaRecords.length > 0}
            />,
          }}
          pagination={false}
          scroll={{ x: 1680 }}
          size="middle"
          style={{ fontSize: 14, lineHeight: 1.75 }}
        />
      </Card>

      <Card
        title={
          <Space style={{ width: '100%', justifyContent: 'space-between' }}>
            <Space>
              <Typography.Text strong>市场授权台账</Typography.Text>
              {ledger.ready && <Tag color="purple">{filteredLedgerRecords.length} 条主记录</Tag>}
            </Space>
            <Space wrap>
              <Button disabled={Boolean(ledgerExportHint)} title={ledgerExportHint} icon={<DownloadOutlined />} loading={exportingLedger} onClick={() => void handleExportLedger()}>
                导出市场授权
              </Button>
              <Button disabled={!canOperate} type="primary" icon={<PlusOutlined />} onClick={openCreateLedgerMainModal}>
                新增市场授权
              </Button>
              <Button
                onClick={() => {
                  if (!selectedLedgerMain) {
                    message.warning('请先选择一条主记录')
                    return
                  }
                  openCreateLedgerUpdateModal(selectedLedgerMain)
                }}
                disabled={!canOperate || !selectedLedgerMain}
              >
                新增更新
              </Button>
              <Button
                icon={<EditOutlined />}
                disabled={!canOperate || !selectedLedgerMain}
                onClick={() => {
                  if (!selectedLedgerMain) {
                    message.warning('请先选择一条主记录')
                    return
                  }
                  openEditLedgerMainModal(selectedLedgerMain)
                }}
              >
                编辑主记录
              </Button>
              <Button
                icon={<EditOutlined />}
                disabled={!canOperate || !selectedLedgerMain || !selectedLedgerUpdate}
                onClick={() => {
                  if (!selectedLedgerMain || !selectedLedgerUpdate) {
                    message.warning('请先选择一条更新子行')
                    return
                  }
                  openEditLedgerUpdateModal(selectedLedgerMain, selectedLedgerUpdate)
                }}
              >
                编辑更新
              </Button>
              <Popconfirm
                title="确定删除选中的主记录吗？"
                disabled={!canDelete || !selectedLedgerMain}
                onConfirm={() => {
                  if (!selectedLedgerMain) {
                    message.warning('请先选择一条主记录')
                    return Promise.resolve()
                  }
                  return handleDeleteLedgerMain(selectedLedgerMain)
                }}
              >
                <Button danger icon={<DeleteOutlined />} disabled={!canDelete || !selectedLedgerMain}>
                  删除主记录
                </Button>
              </Popconfirm>
              <Popconfirm
                title="确定删除选中的更新子行吗？"
                disabled={!canDelete || !selectedLedgerMain || !selectedLedgerUpdate}
                onConfirm={() => {
                  if (!selectedLedgerMain || !selectedLedgerUpdate) {
                    message.warning('请先选择一条更新子行')
                    return Promise.resolve()
                  }
                  return handleDeleteLedgerUpdate(selectedLedgerMain, selectedLedgerUpdate)
                }}
              >
                <Button danger disabled={!canDelete || !selectedLedgerMain || !selectedLedgerUpdate}>
                  删除更新
                </Button>
              </Popconfirm>
            </Space>
          </Space>
        }
        styles={{ body: { padding: 12 } }}
      >
        <Space orientation="vertical" size={16} style={{ width: '100%' }}>
          {ledger.ready && <Card size="small" styles={{ body: { padding: '12px 16px' } }}>
            <Space wrap size={[12, 8]} style={{ width: '100%', justifyContent: 'space-between' }}>
              <Space wrap size={[12, 8]}>
                <Typography.Text type="secondary">点击任一更新行即可同时选中主记录和更新子行。</Typography.Text>
                <Tag color={selectedLedgerMain ? 'purple' : 'default'}>
                  {selectedLedgerMain ? `当前主记录：${displayText(selectedLedgerMain.market_name)} / ${selectedLedgerMain.authorization_file_name}` : '未选择主记录'}
                </Tag>
                <Tag color={selectedLedgerUpdate ? 'geekblue' : 'default'}>
                  {selectedLedgerUpdate ? `当前更新：${displayText(selectedLedgerUpdate.authorization_date)} / ${displayText(selectedLedgerUpdate.handler)}` : '未选择更新子行'}
                </Tag>
              </Space>
              <Space wrap size={[8, 8]}>
                <Typography.Text type="secondary">主记录状态</Typography.Text>
                <Select
                  size="small"
                  style={{ width: 128 }}
                  value={selectedLedgerMain?.status || '待确认'}
                  disabled={!canOperate || !selectedLedgerMain}
                  loading={statusUpdatingId === selectedLedgerMain?.id}
                  options={STATUS_OPTIONS.map((item) => ({ label: item, value: item }))}
                  onChange={(nextValue) => {
                    if (selectedLedgerMain) {
                      void handleQuickStatusChange(selectedLedgerMain, nextValue)
                    }
                  }}
                />
              </Space>
            </Space>
          </Card>}

          {ledgerDocumentSections.length ? (
            ledgerDocumentSections.map((section) => (
              <div key={section.product_name}>
                <Typography.Title level={5} style={{ margin: '0 0 12px' }}>
                  产品名称：{section.product_name}
                </Typography.Title>
                <div style={{ overflowX: 'auto' }}>
                  <table
                    style={{
                      width: '100%',
                      minWidth: 1360,
                      borderCollapse: 'collapse',
                      tableLayout: 'fixed',
                      fontSize: 14,
                      lineHeight: 1.75,
                    }}
                  >
                    <thead>
                      <tr>
                        {[
                          ['序号', 64],
                          ['市场/地区', 120],
                          ['授权文件名称', 220],
                          ['质量标准', 100],
                          ['单位名称/国家', 220],
                          ['客户信息编号', 120],
                          ['用途', 260],
                          ['授权日期', 120],
                          ['经手人', 120],
                          ['备注', 220],
                        ].map(([title, width]) => (
                          <th
                            key={title}
                            style={{
                              border: '1px solid var(--color-hairline)',
                              padding: '10px 8px',
                              textAlign: 'center',
                              verticalAlign: 'middle',
                              background: 'var(--color-surface-soft)',
                              fontWeight: 600,
                              width,
                            }}
                          >
                            {title}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {section.records.map((record) => {
                        const updates = sortLedgerUpdates(record.updates)
                        const totalLineCount = Math.max(updates.length, 1)

                        return updates.map((update, updateIndex) => {
                          const isSelectedMain = selectedLedgerMainEffectiveId === record.id
                          const isSelectedUpdate = selectedLedgerUpdateEffectiveId === update.id
                          const rowBackground = isSelectedUpdate
                            ? 'var(--color-primary-soft-hover)'
                            : isSelectedMain
                              ? 'var(--color-primary-soft)'
                              : undefined

                          return (
                            <tr
                              key={update.id}
                              onClick={() => selectLedgerRow(record, update)}
                              style={{
                                background: rowBackground,
                                cursor: 'pointer',
                              }}
                            >
                              {updateIndex === 0 ? (
                                <>
                                  <td rowSpan={totalLineCount} style={docCellStyleCentered}>
                                    {filteredLedgerSequenceMap.get(record.id) || '-'}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyle}>
                                    {displayText(record.market_name)}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyle}>
                                    {displayText(record.authorization_file_name)}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyleCentered}>
                                    {displayText(record.quality_standard)}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyle}>
                                    {buildCompanyCountryDisplay(record)}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyleCentered}>
                                    {displayText(record.customer_code)}
                                  </td>
                                  <td rowSpan={totalLineCount} style={docCellStyle}>
                                    {displayText(record.purpose)}
                                  </td>
                                </>
                              ) : null}
                              <td style={docCellStyleCentered}>{displayText(update.authorization_date)}</td>
                              <td style={docCellStyleCentered}>{displayText(update.handler)}</td>
                              <td style={docCellStyle}>{displayText(update.remarks)}</td>
                            </tr>
                          )
                        })
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ))
          ) : (
            <Card size="small">
              <AuthorizationListEmpty
                label="市场授权台账"
                error={ledger.error}
                retrying={ledger.retrying}
                retry={ledger.retry}
                filtered={ledgerRecords.length > 0}
              />
            </Card>
          )}
        </Space>
      </Card>

      <Modal
        title={editingFdaRecord ? '编辑 FDA 授权' : '新增 FDA 授权'}
        open={fdaModalOpen && canOperate}
        onCancel={() => setFdaModalOpen(false)}
        onOk={() => void handleFdaSubmit()}
        confirmLoading={fdaSubmitting}
        width={920}
        destroyOnHidden
      >
        <Form form={fdaForm} layout="vertical" initialValues={EMPTY_FDA_FORM_VALUES}>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item
                label="产品"
                name="product_name"
                rules={[{ required: true, message: '请输入产品名称' }]}
              >
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                label="序号"
                name="source_sequence"
                getValueFromEvent={(event: ChangeEvent<HTMLInputElement>) =>
                  event.target.value === '' ? null : event.target.valueAsNumber}
                rules={[{ type: 'integer', min: 1, message: '请输入大于等于 1 的整数' }]}
              >
                <Input type="number" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                label="FDA客户/公司"
                name="company_name"
                rules={[{ required: true, message: '请输入 FDA 客户/公司' }]}
              >
                <Input />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item label="地址" name="address">
            <Input.TextArea rows={3} />
          </Form.Item>

          <Row gutter={12}>
            <Col span={8}>
              <Form.Item label="Reference No." name="reference_number">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="LOA日期" name="loa_date">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="递交日期" name="submission_date">
                <Input />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item label="引用章节" name="referenced_sections">
            <Input />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={ledgerMainModalMode === 'edit' ? '编辑市场授权主记录' : '新增市场授权主记录'}
        open={ledgerMainModalOpen && canOperate}
        onCancel={resetLedgerMainModal}
        onOk={() => void handleLedgerMainSubmit()}
        confirmLoading={ledgerMainSubmitting}
        width={980}
        destroyOnHidden
      >
        <Form form={ledgerMainForm} layout="vertical" initialValues={EMPTY_LEDGER_MAIN_FORM_VALUES}>
          {ledgerMainModalMode === 'create' ? (
            <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
              首次新增需要填写文档完整字段，创建后再通过“新增更新”只补录授权日期、经手人、备注。
            </Typography.Text>
          ) : (
            <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
              主记录编辑只处理主体字段和状态；更新信息请使用“编辑更新”。
            </Typography.Text>
          )}

          <Row gutter={12}>
            <Col span={8}>
              <Form.Item
                label="产品"
                name="product_name"
                rules={[{ required: true, message: '请输入产品名称' }]}
              >
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="市场/地区" name="market_name">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="序号" name="source_sequence">
                <Input />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item
            label="授权文件名称"
            name="authorization_file_name"
            rules={[{ required: true, message: '请输入授权文件名称' }]}
          >
            <Input />
          </Form.Item>

          <Row gutter={12}>
            <Col span={8}>
              <Form.Item label="质量标准" name="quality_standard">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="单位名称" name="company_name">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="国家" name="country">
                <Input />
              </Form.Item>
            </Col>
          </Row>

          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="客户信息编号" name="customer_code">
                <Input />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="状态" name="status">
                <Select options={STATUS_OPTIONS.map((item) => ({ label: item, value: item }))} />
              </Form.Item>
            </Col>
          </Row>

          <Form.Item label="用途" name="purpose">
            <Input.TextArea rows={3} />
          </Form.Item>

          {ledgerMainModalMode === 'create' ? (
            <>
              <Typography.Text strong style={{ display: 'block', marginBottom: 12 }}>
                首次更新信息
              </Typography.Text>
              <Row gutter={12}>
                <Col span={8}>
                  <Form.Item label="授权日期" name="authorization_date">
                    <Input placeholder="如 2024.02.19" />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item label="经手人" name="handler">
                    <Input />
                  </Form.Item>
                </Col>
                <Col span={8}>
                  <Form.Item label="备注" name="remarks">
                    <Input />
                  </Form.Item>
                </Col>
              </Row>
            </>
          ) : null}
        </Form>
      </Modal>

      <Modal
        title={ledgerUpdateModalMode === 'edit' ? '编辑更新子行' : '新增更新子行'}
        open={ledgerUpdateModalOpen && canOperate}
        onCancel={resetLedgerUpdateModal}
        onOk={() => void handleLedgerUpdateSubmit()}
        confirmLoading={ledgerUpdateSubmitting}
        width={760}
        destroyOnHidden
      >
        <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
          当前主记录：{updateParentRecord ? `${displayText(updateParentRecord.market_name)} / ${updateParentRecord.authorization_file_name}` : '-'}
        </Typography.Text>
        <Form form={ledgerUpdateForm} layout="vertical" initialValues={EMPTY_LEDGER_UPDATE_FORM_VALUES}>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item label="授权日期" name="authorization_date">
                <Input placeholder="如 2024.02.19" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="经手人" name="handler">
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item label="备注" name="remarks">
                <Input />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Modal>
    </Space>
  )
}
