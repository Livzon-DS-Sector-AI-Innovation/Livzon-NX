import { useState } from "react"
import { Button, Modal, Typography } from "antd"
import { ArrowUpOutlined, FileDoneOutlined } from "@ant-design/icons"
import { fetchPurchaseRequest } from "@/lib/api/purchasing"
import { getPageKeyByPath } from "@/lib/menu-config"
import { useAuthStore } from "@/stores/auth"
import type { PurchaseRequestApiResponse } from "@/types/purchasing"

const identifier = /^[a-zA-Z0-9_-]{1,100}$/
const uuid = /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i

function statusText(status: unknown) {
  if (typeof status !== "string") return ""
  if (status.startsWith("pending_")) return "等待审批"
  return new Map(Object.entries({ approved: "已通过", rejected: "已驳回", draft: "草稿", completed: "已完成" })).get(status) ?? ""
}

function PurchaseDetail({ id }: { id: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const [record, setRecord] = useState<PurchaseRequestApiResponse["data"]>()
  async function open() {
    setBusy(true)
    setError(false)
    try {
      const { data } = await fetchPurchaseRequest(id)
      if (data?.id !== id) setError(true)
      else setRecord(data)
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }
  return <>
    <Button size="small" loading={busy} onClick={() => void open()}>查看采购申请</Button>
    {error && <span role="status">无法读取单据，请核对查看权限或稍后重试。</span>}
    {record && <Modal open title="采购申请详情" footer={null} onCancel={() => setRecord(undefined)}>
      <dl className="agent-decision-fields">
        <dt>申请编号</dt><dd>{record.id}</dd>
        <dt>申购部门</dt><dd>{record.request_department}</dd>
        <dt>申请日期</dt><dd>{record.request_date}</dd>
        <dt>合计金额</dt><dd>{record.total_amount} 元</dd>
        <dt>当前状态</dt><dd>{statusText(record.status) || "请在业务页面核对"}</dd>
      </dl>
    </Modal>}
  </>
}

export function AgentReceipt({ value }: { value: unknown }) {
  const receipt: Record<string, unknown> = value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value)) : {}
  const path = receipt.page_path
  const key = typeof path === "string" && /^\/[a-z0-9-]+(?:\/[a-z0-9-]+)*$/.test(path)
    ? getPageKeyByPath(path) : undefined
  const allowed = useAuthStore(state => !!key && state.hasPagePermission(key, "access"))
  const canQuery = useAuthStore(state => !!key && state.hasPagePermission(key, "query"))
  if (!allowed || typeof path !== "string") return null
  const title = typeof receipt.page_name === "string" ? receipt.page_name : "业务记录"
  const ids: unknown[] = Array.isArray(receipt.record_ids) ? receipt.record_ids : [receipt.record_id]
  const valid = ids.filter((id): id is string => typeof id === "string" && identifier.test(id))
  const state = statusText(receipt.status)
  return <section className="agent-receipt" aria-label="业务回执">
    <strong><FileDoneOutlined aria-hidden="true" /> {title}</strong>
    {state && <span>{state}</span>}
    {valid.length > 0 && <Typography.Text copyable={{ text: valid.join("\n") }}>
      {valid.length === 1 ? valid[0] : valid.length + " 条记录"}
    </Typography.Text>}
    {path.startsWith("/purchasing/request/") && valid.length === 1 && uuid.test(valid[0])
      && canQuery && <PurchaseDetail key={valid[0]} id={valid[0]} />}
    <a href={path} target="_blank" rel="noopener noreferrer">打开业务页面 <ArrowUpOutlined rotate={45} /></a>
  </section>
}
