'use client'

import { useViewFields, useSaveField, view } from '@/components/shared/PageViewState'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { useEffect, useState } from 'react'
import { App, Button, Card, Empty, Form, Image, Input, Modal, Pagination, Select, Space, Spin, Table, Tabs, Tag, Typography, Upload } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { PlusOutlined, SearchOutlined, UploadOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import IpcPhotoFeishuSettings from './IpcPhotoFeishuSettings'
import {
  addIpcPhoto, archiveIpcPhotoBatch, createIpcPhotoBatch, getIpcPhotoBatch,
  getIpcPhotoVersions, listIpcPhotoBatches,
} from '@/actions/ipc-photos'
import { IPC_PHOTO_PAGE_KEY, IPC_PHOTO_PRODUCTS } from '@/lib/production-overview-sections'
import { getUserErrorMessage } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Batch = components['schemas']['IpcPhotoBatchSummary']
type Detail = components['schemas']['IpcPhotoBatchDetail']
type Photo = components['schemas']['IpcPhotoItem']
type Stage = Photo['stage']
type UploadTarget = { kind: 'batch'; product: Batch['product_code'] } | { kind: 'sheet'; id: string } | { kind: 'version'; id: string; sheet: number }

const STAGES: Record<Stage, string> = { seed: '种子', fermentation: '发酵', both: '种子＋发酵' }
const STAGE_OPTIONS = Object.entries(STAGES).map(([value, label]) => ({ value, label }))
const dateLabel = (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm')
const productLabel = (code: string) => IPC_PHOTO_PRODUCTS.find((item) => item.key === code)?.label ?? code

function stageLabel(stages: Stage[]) {
  return stages.includes('both') || (stages.includes('seed') && stages.includes('fermentation'))
    ? STAGES.both
    : stages.map((stage) => STAGES[stage]).join('、')
}

function UploadPhotoModal({ target, onClose, onSaved }: {
  target: UploadTarget
  onClose: () => void
  onSaved: (id: string, sheet: number) => void
}) {
  const [file, setFile] = useState<File>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const title = target.kind === 'batch' ? '上传批次原图' : target.kind === 'sheet' ? '新增一页' : `更新第 ${target.sheet} 页`

  const save = async (values: { batchNo?: string; stage?: Stage }) => {
    if (!file) {
      setError('请先选择原图')
      return
    }
    const formData = new FormData()
    formData.append('file', file)
    if (values.stage) formData.append('stage', values.stage)
    setError('')
    setSaving(true)
    try {
      if (target.kind === 'batch') {
        formData.append('product_code', target.product)
        formData.append('batch_no', values.batchNo?.trim() ?? '')
        const result = await createIpcPhotoBatch(formData)
        if (result.code !== 201) {
          setError(getUserErrorMessage(result.message, '原图上传失败', result.code))
          return
        }
        onSaved(result.data.id, 1)
      } else {
        if (target.kind === 'version') formData.append('sheet_number', String(target.sheet))
        const result = await addIpcPhoto(target.id, formData)
        if (result.code !== 200) {
          setError(getUserErrorMessage(result.message, '原图上传失败', result.code))
          return
        }
        onSaved(target.id, result.data.sheet_number)
      }
    } catch (reason) {
      setError(getUserErrorMessage(reason, '原图上传失败'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal open title={title} onCancel={saving ? undefined : onClose} closable={!saving}
      mask={{ closable: !saving }} keyboard={!saving} footer={null} width={480}>
      <Form layout="vertical" initialValues={{ stage: 'both' }} onFinish={save}>
        {target.kind === 'batch' && (
          <>
            <Form.Item label="产品">{productLabel(target.product)}</Form.Item>
            <Form.Item label="生产批号" name="batchNo" rules={[
              { required: true, whitespace: true, message: '请输入生产批号' },
            ]}>
              <Input maxLength={64} placeholder="核对纸上的生产批号" />
            </Form.Item>
          </>
        )}
        {target.kind !== 'version' && (
          <Form.Item label="阶段" name="stage" rules={[{ required: true, message: '请选择阶段' }]}>
            <Select options={STAGE_OPTIONS} />
          </Form.Item>
        )}
        <Form.Item label="原图" required extra="JPEG、PNG、WebP，每张不超过 15 MB">
          <Space wrap>
            <Upload accept="image/jpeg,image/png,image/webp" showUploadList={false}
              disabled={saving}
              beforeUpload={(selected) => {
                if (selected.size > 15 * 1024 * 1024) {
                  setError('原图不能超过 15 MB，请重新选择')
                  return Upload.LIST_IGNORE
                }
                setFile(selected)
                setError('')
                return false
              }}>
              <Button icon={<UploadOutlined />}>{file ? '重新选照片' : '选择照片'}</Button>
            </Upload>
            {file && <Typography.Text style={{ overflowWrap: 'anywhere' }}>{file.name}</Typography.Text>}
          </Space>
        </Form.Item>
        {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
        <div className="flex justify-end gap-2">
          <Button disabled={saving} onClick={onClose}>取消</Button>
          <Button type="primary" htmlType="submit" loading={saving} disabled={!file}>上传</Button>
        </div>
      </Form>
    </Modal>
  )
}

function OriginalImage({ id, photo }: { id: string; photo: Photo }) {
  const [result, setResult] = useState<{ url?: string; error?: string }>()
  useEffect(() => {
    const controller = new AbortController()
    let imageUrl: string | undefined
    void (async () => {
      try {
        const response = await fetch(
          `/api/v1/production/ipc-photo-batches/${encodeURIComponent(id)}/photos/${encodeURIComponent(photo.id)}/image`,
          {
            signal: controller.signal,
            headers: { 'X-Dazah-Page-Key': IPC_PHOTO_PAGE_KEY },
          },
        )
        if (!response.ok) {
          if (!controller.signal.aborted) {
            setResult({ error: getUserErrorMessage(undefined, '原图加载失败', response.status) })
          }
          return
        }
        const blob = await response.blob()
        if (controller.signal.aborted) return
        imageUrl = URL.createObjectURL(blob)
        setResult({ url: imageUrl })
      } catch (error) {
        if (!controller.signal.aborted) setResult({ error: getUserErrorMessage(error, '原图加载失败') })
      }
    })()
    return () => {
      controller.abort()
      if (imageUrl) URL.revokeObjectURL(imageUrl)
    }
  }, [id, photo.id])

  if (!result) return <Spin aria-label="正在加载原图" />
  if (result.error) return <PlatformNotice type="error" title={result.error} showRulesLink={false} />
  return (
    <Image src={result.url} alt={`第 ${photo.sheet_number} 页原图`}
      style={{ maxHeight: '55vh', maxWidth: '100%', objectFit: 'contain' }} />
  )
}

function PhotoHistory({ id, sheet, selected, onSelect }: {
  id: string
  sheet: number
  selected: string
  onSelect: (photo: Photo) => void
}) {
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<{ page: number; photos: Photo[]; total: number; error?: string }>()
  useEffect(() => {
    let live = true
    getIpcPhotoVersions(id, sheet, page).then(
      (value) => {
        if (!live) return
        setResult(value.code === 200
          ? { page, photos: value.data, total: value.meta?.total ?? 0 }
          : { page, photos: [], total: 0, error: getUserErrorMessage(value.message, '版本加载失败', value.code) })
      },
      (error: unknown) => {
        if (live) setResult({ page, photos: [], total: 0, error: getUserErrorMessage(error, '版本加载失败') })
      },
    )
    return () => { live = false }
  }, [id, sheet, page])

  if (result?.page !== page) return <Spin size="small" />
  if (result.error) return <PlatformNotice type="error" title={result.error} showRulesLink={false} />
  return (
    <Space orientation="vertical" size={4} className="w-full">
      {result.photos.map((photo) => (
        <Button key={photo.id} size="small" block type={photo.id === selected ? 'primary' : 'text'} onClick={() => onSelect(photo)}>
          第 {photo.version} 版 · {dateLabel(photo.created_at)}
        </Button>
      ))}
      {result.total > 20 && <Pagination size="small" current={page} pageSize={20}
        total={result.total} onChange={setPage} showSizeChanger={false} />}
    </Space>
  )
}

function BatchDetails({ id, canOperate, onClose, onChanged }: {
  id: string
  canOperate: boolean
  onClose: () => void
  onChanged: () => void
}) {
  const { message, modal } = App.useApp()
  const [detail, setDetail] = useState<Detail>()
  const [error, setError] = useState('')
  const [requestedSheet, setRequestedSheet] = useState(1)
  const [oldVersion, setOldVersion] = useState<Photo>()
  const [showHistory, setShowHistory] = useState(false)
  const [upload, setUpload] = useState<UploadTarget>()
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let live = true
    getIpcPhotoBatch(id).then(
      (value) => {
        if (!live) return
        if (value.code === 200) {
          setError('')
          setDetail(value.data)
        } else {
          setError(getUserErrorMessage(value.message, '记录加载失败', value.code))
        }
      },
      (error: unknown) => {
        if (live) setError(getUserErrorMessage(error, '记录加载失败'))
      },
    )
    return () => { live = false }
  }, [id, revision])

  const latest = detail?.latest_photos.find((photo) => photo.sheet_number === requestedSheet)
    ?? detail?.latest_photos[0]
  const selected = oldVersion?.sheet_number === latest?.sheet_number ? oldVersion ?? latest : latest

  const finalize = () => modal.confirm({
    title: '确认归档这批照片？',
    content: '归档后照片定稿，所有页面和历史版本仍可查阅。',
    okText: '确认归档',
    async onOk() {
      try {
        const value = await archiveIpcPhotoBatch(id)
        if (value.code !== 200) {
          message.error(getUserErrorMessage(value.message, '归档失败', value.code))
          return
        }
        setDetail(value.data)
        onChanged()
        message.success('已归档')
      } catch (error) {
        message.error(getUserErrorMessage(error, '归档失败'))
      }
    },
  })

  return (
    <Modal open title={detail ? `${productLabel(detail.product_code)} · ${detail.batch_no}` : '查看质控原图'}
      onCancel={onClose} footer={null} width="min(1180px, calc(100vw - 24px))">
      {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
      {!detail && !error && <Spin aria-label="正在加载台账" />}
      {detail && latest && selected && (
        <>
          <Space wrap style={{ marginBlockEnd: 14 }}>
            <Tag color={detail.archived_at ? 'success' : 'processing'}>
              {detail.archived_at ? '已归档' : '记录中'}
            </Tag>
            {canOperate && !detail.archived_at && (
              <>
                <Button type="primary" onClick={() => setUpload({ kind: 'version', id, sheet: latest.sheet_number })}>更新本页</Button>
                <Button onClick={() => setUpload({ kind: 'sheet', id })}>新增一页</Button>
                <Button onClick={finalize}>确认归档</Button>
              </>
            )}
          </Space>
          <div className="grid gap-4 md:grid-cols-[210px_minmax(0,1fr)]">
            <Space orientation="vertical" size={6} className="w-full">
              {detail.latest_photos.map((photo) => (
                <Button block key={photo.sheet_number}
                  type={photo.sheet_number === latest.sheet_number ? 'primary' : 'default'}
                  onClick={() => {
                    setRequestedSheet(photo.sheet_number)
                    setOldVersion(undefined)
                  }}>
                  第 {photo.sheet_number} 页 · {STAGES[photo.stage]}
                </Button>
              ))}
              <Button type="link" onClick={() => setShowHistory(!showHistory)}>
                {showHistory ? '收起历史版本' : '查看本页历史版本'}
              </Button>
              {showHistory && <PhotoHistory key={`${latest.sheet_number}-${revision}`}
                id={id} sheet={latest.sheet_number} selected={selected.id} onSelect={setOldVersion} />}
            </Space>
            <div className="min-w-0 text-center">
              <Typography.Paragraph type="secondary">
                第 {selected.version} 版 · {dateLabel(selected.created_at)}
              </Typography.Paragraph>
              <OriginalImage key={selected.id} id={id} photo={selected} />
            </div>
          </div>
        </>
      )}
      {upload && <UploadPhotoModal target={upload} onClose={() => setUpload(undefined)}
        onSaved={(_, sheet) => {
          setUpload(undefined)
          setRequestedSheet(sheet)
          setOldVersion(undefined)
          setRevision((value) => value + 1)
          onChanged()
        }} />}
    </Modal>
  )
}

export default function IpcPhotoLedger({ canOperate, operableProducts, canSync, products }: {
  canOperate: boolean
  operableProducts?: readonly string[]
  canSync: boolean
  products: typeof IPC_PHOTO_PRODUCTS
}) {
  const fields = useViewFields()
  const [query, setQuery] = useState(() => ({
    product: products.find(item => item.key === fields?.get('product'))?.key ?? products[0]?.key,
    batchNo: fields?.get('batch')?.slice(0, 64) ?? '',
    page: view.page.read(fields?.get('page') ?? '') ?? 1,
  }))
  const [batchNo, setBatchNo] = useState(query.batchNo)
  useSaveField('product', query.product)
  useSaveField('batch', query.batchNo || undefined)
  useSaveField('page', String(query.page))
  const canEditProduct = canOperate && Boolean(query.product)
    && (!operableProducts || operableProducts.some((code) => code === query.product))
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<{ items: Batch[]; total: number; error?: string; query: typeof query; revision: number }>()
  const [creating, setCreating] = useState(false)
  const [openId, setOpenId] = useState<string>()
  const refresh = () => setRevision((value) => value + 1)

  useEffect(() => {
    if (!query.product) return
    let live = true
    listIpcPhotoBatches(query).then(
      (value) => {
        if (!live) return
        setResult(value.code === 200
          ? { items: value.data, total: value.meta?.total ?? 0, query, revision }
          : { items: [], total: 0, error: getUserErrorMessage(value.message, '台账加载失败', value.code), query, revision })
      },
      (error: unknown) => {
        if (live) setResult({ items: [], total: 0, error: getUserErrorMessage(error, '台账加载失败'), query, revision })
      },
    )
    return () => { live = false }
  }, [query, revision])

  const columns: ColumnsType<Batch> = [
    { title: '产品', dataIndex: 'product_code', render: productLabel, width: 120 },
    { title: '生产批号', dataIndex: 'batch_no', render: (batch, row) => <Button type="link" onClick={() => setOpenId(row.id)}>{batch}</Button>, width: 170 },
    { title: '阶段', dataIndex: 'stages', render: stageLabel, width: 120 },
    { title: '页数', dataIndex: 'sheet_count', width: 75 },
    { title: '最后上传', dataIndex: 'last_uploaded_at', render: dateLabel, width: 150 },
    { title: '状态', width: 92, render: (_, row) => <Tag color={row.archived_at ? 'success' : 'processing'}>
      {row.archived_at ? '已归档' : '记录中'}
    </Tag> },
  ]
  const currentResult = result?.query === query && result.revision === revision ? result : undefined
  const search = () => setQuery((current) => ({ ...current, batchNo: batchNo.trim(), page: 1 }))
  return (
    <Card>
      {products.length > 0 && <Tabs activeKey={query.product}
        items={products.map(({ key, label }) => ({ key, label }))}
        onChange={(key) => {
          const product = products.find((item) => item.key === key)
          if (product) setQuery((current) => ({ ...current, product: product.key, page: 1 }))
        }} />}
      <Space wrap style={{ marginBlockEnd: 16 }}>
        {query.product && <>
          <Input aria-label="查询生产批号" placeholder="生产批号" allowClear maxLength={64}
            style={{ width: 180 }} value={batchNo} onChange={(event) => setBatchNo(event.target.value)} onPressEnter={search} />
          <Button icon={<SearchOutlined />} onClick={search}>查询</Button>
          {canEditProduct && <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            上传批次原图
          </Button>}
        </>}
        {canSync && <IpcPhotoFeishuSettings />}
      </Space>
      {!query.product ? <Empty description="尚未获得质控台账的产品权限" /> : currentResult?.error ? (
        <Space><PlatformNotice type="error" title={currentResult.error} showRulesLink={false} />
          <Button size="small" onClick={refresh}>重试</Button>
        </Space>
      ) : (
        <Table rowKey="id" size="small" columns={columns} dataSource={currentResult?.items ?? []}
          loading={!currentResult}
          scroll={{ x: 727 }} locale={{ emptyText: <Empty description="暂无符合条件的质控照片记录" /> }}
          pagination={{ current: query.page, pageSize: 20, total: currentResult?.total ?? 0, showSizeChanger: false,
            onChange: (page) => setQuery({ ...query, page }) }} />
      )}
      {creating && canEditProduct && query.product && <UploadPhotoModal target={{ kind: 'batch', product: query.product }} onClose={() => setCreating(false)}
        onSaved={(id) => {
          setCreating(false)
          refresh()
          setOpenId(id)
        }} />}
      {openId && <BatchDetails key={openId} id={openId} canOperate={canEditProduct}
        onClose={() => setOpenId(undefined)} onChanged={refresh} />}
    </Card>
  )
}
