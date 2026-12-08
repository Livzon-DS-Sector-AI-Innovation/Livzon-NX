'use client'

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { usePathname, useSearchParams } from 'next/navigation'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Drawer, Input, Modal, Select, Typography } from 'antd'
import dayjs from 'dayjs'
import { MenuFoldOutlined, MenuUnfoldOutlined, PlusOutlined } from '@ant-design/icons'
import { createEnergyWorkbook } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { DAILY_USAGE_DATASET, ledgerRequest, reportQuery, workbookDatasetName, type WorkbookDataset } from '@/lib/api/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { interceptSidebarNavigation } from '@/lib/sidebar-navigation'
import { useAuthStore } from '@/stores/auth'
import { EnergyPeriodSelect } from './EnergyPeriodSelect'
import { EnergyWorkbookClient } from './EnergyWorkbookClient'
import { EnergyReportNavigator } from './EnergyReportNavigator'
import { EnergyReportEntry } from './EnergyReportEntry'
import { resolveMonth } from './energy-period'
import styles from './EnergyWorkbookGrid.module.css'

const subscribeToHydration = () => () => {}

export function EnergyReportsClient() {
  const params = useSearchParams()
  const pathname = usePathname()
  const { message, modal } = App.useApp()
  const queryClient = useQueryClient()
  const selectedMonth = resolveMonth(new URLSearchParams(params))
  const [directoryOpen, setDirectoryOpen] = useState(true)
  const [reportDirty, setReportDirty] = useState(false)
  const [entryDirty, setEntryDirty] = useState(false)
  const [newName, setNewName] = useState<string>()
  const [createError, setCreateError] = useState('')
  const [creating, setCreating] = useState(false)
  const navigation = useRef<'idle' | 'confirming' | 'leaving'>('idle')
  const canEdit = useAuthStore(state => state.hasPagePermission('energy:reports', 'operate'))
  const canQuery = useAuthStore(state => state.hasPagePermission('energy:reports', 'query'))
  const hydrated = useSyncExternalStore(subscribeToHydration, () => true, () => false)
  const datasetQuery = reportQuery(selectedMonth)
  const datasetKey = ['energy-ledger', 'datasets', datasetQuery]
  const datasets = useQuery({
    queryKey: datasetKey,
    queryFn: () => ledgerRequest<WorkbookDataset[]>(`/reporting/datasets?${datasetQuery}`),
  })
  const requestedDataset = workbookDatasetName(params.get('dataset') || DAILY_USAGE_DATASET)
  const selectedDataset = datasets.data?.find(sheet => workbookDatasetName(sheet.name) === requestedDataset)?.name
    ?? datasets.data?.[0]?.name ?? requestedDataset
  const readingDate = params.get('reading_date')
  const entryDate = hydrated && canQuery && params.get('dataset') && readingDate
    && /^\d{4}-\d{2}-\d{2}$/.test(readingDate)
    && dayjs(readingDate).format('YYYY-MM-DD') === readingDate
    && dayjs(readingDate).year() === selectedMonth.year
    && dayjs(readingDate).month() + 1 === selectedMonth.month
    ? readingDate
    : undefined
  const dirty = reportDirty || entryDirty

  useEffect(() => {
    if (!dirty) return
    function confirmLeave(proceed: () => void) {
      if (navigation.current === 'leaving') { proceed(); return }
      if (navigation.current === 'confirming') return
      navigation.current = 'confirming'
      modal.confirm({
        title: '离开当前报表并放弃未保存的修改？', okText: '放弃修改并离开', cancelText: '继续编辑',
        onOk: () => { navigation.current = 'leaving'; proceed() },
        afterClose: () => { navigation.current = 'idle' },
      })
    }
    function protectReport(event: MouseEvent) {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (!(anchor instanceof HTMLAnchorElement) || (anchor.target && anchor.target !== '_self') || anchor.hasAttribute('download')) return
      if (anchor.origin !== window.location.origin || anchor.pathname === pathname || anchor.pathname.startsWith('/api/')) return
      if (navigation.current === 'leaving') return
      event.preventDefault()
      event.stopImmediatePropagation()
      confirmLeave(() => anchor.click())
    }
    function protectUnload(event: BeforeUnloadEvent) {
      if (navigation.current !== 'leaving') event.preventDefault()
    }
    const stopInterceptingSidebar = interceptSidebarNavigation(confirmLeave)
    document.addEventListener('click', protectReport, true)
    window.addEventListener('beforeunload', protectUnload)
    return () => {
      stopInterceptingSidebar()
      document.removeEventListener('click', protectReport, true)
      window.removeEventListener('beforeunload', protectUnload)
    }
  }, [dirty, modal, pathname])

  function applyFilters(year: number, month: number, dataset: string) {
    // Keep worksheet and period navigation on the client.
    setEntryDirty(false)
    window.history.replaceState(null, '', `${pathname}?${reportQuery({ year, month, dataset })}`)
  }

  function openEntry() {
    const { year, month } = selectedMonth
    const today = dayjs()
    const reading_date = today.year() === year && today.month() + 1 === month
      ? today.format('YYYY-MM-DD')
      : `${year}-${String(month).padStart(2, '0')}-01`
    window.history.replaceState(null, '', `${pathname}?${reportQuery({ year, month, dataset: selectedDataset, reading_date })}`)
  }

  function closeEntry() {
    const close = () => applyFilters(selectedMonth.year, selectedMonth.month, requestedDataset)
    if (!entryDirty) {
      close()
      return
    }
    modal.confirm({
      title: '关闭当前填报？',
      content: '关闭后将丢弃未保存的输入。',
      okText: '放弃输入并关闭',
      cancelText: '继续填写',
      onOk: close,
    })
  }

  function selectPeriod(change: Partial<typeof selectedMonth>) {
    const current = resolveMonth(new URLSearchParams(window.location.search))
    confirmNavigation(() => applyFilters(change.year ?? current.year, change.month ?? current.month, selectedDataset))
  }

  function selectDataset(name: string) {
    const current = new URLSearchParams(window.location.search).get('dataset') ?? selectedDataset
    if (name !== current) confirmNavigation(() => applyFilters(selectedMonth.year, selectedMonth.month, name))
  }

  function confirmNavigation(action: () => void) {
    if (dirty) void modal.confirm({
      title: '离开当前报表并放弃未保存的修改？', okText: '放弃修改并离开', cancelText: '继续编辑', onOk: action,
    })
    else action()
  }

  async function createReport() {
    if (!newName?.trim() || creating) return
    setCreateError('')
    setCreating(true)
    try {
      const created = unwrapServerActionResult(await createEnergyWorkbook({ ...selectedMonth, name: newName.trim() }))
      await queryClient.cancelQueries({ queryKey: datasetKey })
      queryClient.setQueryData<WorkbookDataset[]>(datasetKey, list => [...(list ?? []), created])
      applyFilters(selectedMonth.year, selectedMonth.month, created.name)
      void queryClient.invalidateQueries({ queryKey: datasetKey })
      setNewName(undefined)
      message.success('空白报表已创建')
    } catch (cause) {
      setCreateError(getActionErrorMessage(cause, '新增报表'))
    } finally {
      setCreating(false)
    }
  }

  const startCreate = hydrated && canEdit ? () => confirmNavigation(() => { setNewName(''); setCreateError('') }) : undefined

  return <>
    <div className={styles.reportTopbar} data-directory-open={directoryOpen}>
      <Typography.Title level={3}>能源报表</Typography.Title>
      <div className={styles.periodFilters}>
        <EnergyPeriodSelect
          size="small"
          year={selectedMonth.year}
          month={selectedMonth.month}
          onYear={year => selectPeriod({ year })}
          onMonth={month => selectPeriod({ month })}
        />
        <Button size="small" onClick={() => confirmNavigation(() => {
          setEntryDirty(false)
          window.history.replaceState(null, '', pathname)
        })}>重置</Button>
      </div>
      <Select
        size="small"
        className={styles.reportSwitch}
        aria-label="选择报表"
        showSearch={{ optionFilterProp: 'label' }}
        value={datasets.data?.length ? selectedDataset : undefined}
        placeholder="选择报表"
        loading={datasets.isLoading}
        options={datasets.data?.map(sheet => ({ label: sheet.name, value: sheet.name }))}
        onChange={selectDataset}
      />
      {startCreate && <Button size="small" className={styles.compactCreate} icon={<PlusOutlined aria-hidden="true" />} onClick={startCreate}>新增报表</Button>}
      <Button
        size="small"
        className={styles.directoryToggle}
        aria-expanded={directoryOpen}
        aria-controls="energy-report-directory"
        icon={directoryOpen ? <MenuFoldOutlined aria-hidden="true" /> : <MenuUnfoldOutlined aria-hidden="true" />}
        onClick={() => setDirectoryOpen(open => !open)}
      >{directoryOpen ? '收起目录' : '展开目录'}</Button>
    </div>
    {datasets.error && <PlatformNotice type="error" title={datasets.error.message} action={<Button onClick={() => void datasets.refetch()}>重试</Button>} />}
    <div className={styles.reportLayout} data-directory-open={directoryOpen}>
      <div id="energy-report-directory" className={styles.directorySlot} hidden={!directoryOpen}>
        {directoryOpen && <EnergyReportNavigator
          datasets={datasets.data ?? []}
          selected={selectedDataset}
          year={selectedMonth.year}
          month={selectedMonth.month}
          loading={datasets.isLoading}
          onSelect={selectDataset}
          onCreate={startCreate}
        />}
      </div>
      <section className={styles.reportContent} aria-label="报表查询结果">
        <EnergyWorkbookClient
          key={`${selectedMonth.year}:${selectedMonth.month}:${selectedDataset}`}
          year={selectedMonth.year}
          month={selectedMonth.month}
          dataset={selectedDataset}
          onDirtyChange={setReportDirty}
          onOpenEntry={openEntry}
        />
      </section>
    </div>
    <Drawer
      title={`按日填报 · ${requestedDataset}`}
      open={Boolean(entryDate)}
      onClose={closeEntry}
      size={820}
      destroyOnHidden
      maskClosable={false}
    >
      {entryDate && <EnergyReportEntry
        key={`${requestedDataset}:${entryDate}`}
        dataset={requestedDataset}
        initialDate={entryDate}
        onDirtyChange={setEntryDirty}
      />}
    </Drawer>
    <Modal title={`新增 ${selectedMonth.year}年${selectedMonth.month}月报表`} open={newName !== undefined} okText="创建" cancelText="取消"
      confirmLoading={creating} okButtonProps={{ disabled: !newName?.trim() }} onOk={() => void createReport()}
      onCancel={() => { if (!creating) setNewName(undefined) }}>
      <label className={styles.workbookForm}>报表名称<Input aria-label="报表名称" value={newName ?? ''} maxLength={31} disabled={creating} onChange={event => { setNewName(event.target.value); setCreateError('') }} /></label>
      {createError && <Typography.Text type="danger" aria-live="polite">{createError}</Typography.Text>}
    </Modal>
  </>
}
