'use client'

import { useCallback, useEffect, useState } from 'react'
import { Button, Drawer, Empty, Input, Pagination, Spin, Tag, Typography } from 'antd'
import { HistoryOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { fetchTrainingSessionDrafts, type TrainingSessionDraftVM } from '@/lib/api/client/hr'
import { getUserErrorMessage } from '@/lib/user-error'

/** 与 TrainingSignInTabsClient 的挂载恢复逻辑约定一致：恢复时优先读 ?session=，其次读该键 */
export const TRAINING_LAST_SESSION_KEY = 'hr_training_last_session'

const DOC_LABELS: Record<string, string> = {
  sign_in: '签到表',
  evaluation: '评估表',
  notification: '通知',
  oral_exam: '口试',
  practical_exam: '实操',
  ai_written_exam: '笔试',
  attachment: '附件',
}

const PAGE_SIZE = 20

interface Props {
  open: boolean
  onClose: () => void
  /** 点击"恢复"：由培训资料页负责整体重置并恢复该会话 */
  onRestore: (sessionId: string) => void
}

export default function TrainingDraftRecoveryDrawer({ open, onClose, onRestore }: Props) {
  const [items, setItems] = useState<TrainingSessionDraftVM[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async (targetPage: number, search: string) => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetchTrainingSessionDrafts({
        keyword: search || undefined,
        page: targetPage,
        page_size: PAGE_SIZE,
      })
      setItems(res.data)
      setTotal(res.total)
    } catch (err) {
      setError(getUserErrorMessage((err instanceof Error ? err.message : '') || '获取培训资料历史列表失败'))
      setItems([])
      setTotal(0)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    // 与岗位培训清单同款：微任务里发起加载，避免在 effect 体内同步 setState
    queueMicrotask(() => {
      void load(page, keyword)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, page])

  const handleSearch = (value: string) => {
    const next = value.trim()
    setKeyword(next)
    setPage(1)
    load(1, next)
  }

  // 恢复：交给培训资料页原地重置并恢复（恢复逻辑持有全部表单状态，只能由它执行）；
  // 同时更新"最后会话"指针，保证之后刷新仍回到这份资料
  const handleRestore = (draft: TrainingSessionDraftVM) => {
    try {
      localStorage.setItem(TRAINING_LAST_SESSION_KEY, draft.id)
    } catch {
      // localStorage 不可用时本次恢复仍生效，只是刷新后不保证回到同一份
    }
    onClose()
    onRestore(draft.id)
  }

  return (
    <Drawer
      title="找回培训资料"
      open={open}
      onClose={onClose}
      size={560}
      styles={{ body: { padding: '16px 24px' } }}
    >
      <div className="mb-3 flex gap-2">
        <Input.Search
          allowClear
          placeholder="按培训题目搜索"
          enterButton={<SearchOutlined />}
          onSearch={handleSearch}
          className="flex-1"
        />
        <Button icon={<ReloadOutlined />} onClick={() => load(page, keyword)} />
      </div>

      {error && <Typography.Text type="danger">{error}</Typography.Text>}

      {loading ? (
        <div className="py-10 text-center">
          <Spin />
        </div>
      ) : !error && items.length === 0 ? (
        <Empty description={keyword ? '没有匹配的培训资料' : '暂无可找回的培训资料'} />
      ) : (
        <>
          <div>
            {items.map((draft) => {
              const scope = draft.training_level === '部门级' ? draft.department : draft.training_level
              return (
                <div
                  key={draft.id}
                  className="flex items-start justify-between gap-3 border-b border-gray-100 py-3 last:border-b-0"
                >
                  <div className="min-w-0 flex-1">
                    <Typography.Text strong className="block truncate" title={draft.topic || undefined}>
                      {draft.topic || '（未填写培训题目）'}
                    </Typography.Text>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500">
                      {scope && <span>{scope}</span>}
                      {draft.training_date && <span>培训日期 {draft.training_date}</span>}
                      <span>{draft.trainee_count} 人</span>
                      {draft.instructor && <span>授课人 {draft.instructor}</span>}
                    </div>
                    <div className="mt-1 text-xs text-gray-500">
                      最后保存 {draft.updated_at ? dayjs(draft.updated_at).format('YYYY-MM-DD HH:mm') : '-'}
                      {draft.created_by_name && <span className="ml-3">创建人 {draft.created_by_name}</span>}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {draft.in_ledger && <Tag color="green">已入台账</Tag>}
                      {!draft.has_sign_in && draft.doc_types.length > 0 && (
                        <Tag color="orange">仅试卷</Tag>
                      )}
                      {draft.doc_types.length === 0 && <Tag>仅培训信息</Tag>}
                      {draft.doc_types.map((t) => (
                        <Tag key={t} variant="filled">
                          {DOC_LABELS[t] ?? t}
                        </Tag>
                      ))}
                    </div>
                  </div>
                  <Button type="link" size="small" icon={<HistoryOutlined />} onClick={() => handleRestore(draft)}>
                    恢复
                  </Button>
                </div>
              )
            })}
          </div>
          {total > PAGE_SIZE && (
            <div className="mt-4 text-right">
              <Pagination
                current={page}
                pageSize={PAGE_SIZE}
                total={total}
                size="small"
                showSizeChanger={false}
                showTotal={(t) => `共 ${t} 份`}
                onChange={(p) => setPage(p)}
              />
            </div>
          )}
        </>
      )}
    </Drawer>
  )
}
