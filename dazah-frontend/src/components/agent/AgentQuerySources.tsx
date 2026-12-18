import { DatabaseOutlined, DownOutlined } from "@ant-design/icons"
import { Button } from "antd"
import { z } from "zod"
import { AgentResultTable } from "./AgentResultTable"

const kinds = new Map([
  ["records", "业务记录"], ["statistics", "统计结果"],
  ["knowledge_index", "资料目录"], ["knowledge", "知识资料"],
])
const coverageLabels = new Map([
  ["complete", "已读完全部分页"], ["inconsistent", "分页数据不一致"],
  ["budget_exhausted", "已达查询上限"], ["timeout", "后续分页超时"],
  ["unavailable", "无法核实完整范围"],
])
const presentations = new Map([
  ["grouped", "按组汇总"], ["partial_groups", "分组不完整"],
  ["field_projection", "仅使用摘要"], ["partial_fields", "部分字段已省略"],
  ["unavailable", "内容超出展示范围"], ["preview", "抽取部分记录"],
  ["exact_identifiers", "按编号筛选"],
])

const count = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER)
const positive = count.min(1)
const quality = { complete: "完整", partial: "部分完整", invalid: "异常", no_data: "无数据", unavailable: "不可用" }
const kindsOfMetric = { plan: "生产计划", electricity: "用电实绩", forecast: "下月用电统计估算", error: "预测误差" }
const metricSchema = z.object({
  kind: z.enum(["plan", "electricity", "forecast", "error"]),
  status: z.enum(["complete", "partial", "invalid", "no_data", "unavailable"]),
  month: z.string(), through: z.string(), source: z.string(),
  workshop: z.string().nullish(), product: z.string().nullish(), unit: z.string().nullish(),
  version: z.string(), revision: z.string(), generated_at: z.string(),
  basis: z.array(z.string()).max(24).optional(),
  source_digest: z.string().max(64).optional(),
  values: z.record(z.string(), z.number().finite().nullable()),
  valid: count, expected: count, issues: z.array(z.string()), missing_dates: z.array(z.string()),
})
type Metric = z.infer<typeof metricSchema>

function MetricResults({ metrics }: { metrics: Metric[] }) {
  const columns = Array.from(new Set(metrics.flatMap(row => Object.keys(row.values))))
  const label = (row: Metric) => [row.month.slice(0, 7), row.workshop, row.product].filter(Boolean).join(" · ")
  const format = (row: Metric, name: string) => row.values[name]?.toLocaleString("zh-CN", { maximumFractionDigits: 8 }) ?? "—"
  const headers = ["月份 / 范围", "单位", ...columns, "有效 / 应有", "数据质量", "统计截至", "来源", "缺口与限制", "版本生成时间"]
  const rows = metrics.map(row => [
    label(row), row.unit || "未核实", ...columns.map(name => format(row, name)),
    `${row.valid} / ${row.expected}`, quality[row.status], row.through, row.source,
    [...row.issues, ...row.missing_dates].join("、") || "—", new Date(row.generated_at).toLocaleString("zh-CN"),
  ])
  return <AgentResultTable headers={headers} rows={rows}
    allowChart={new Set(metrics.map(row => row.unit)).size === 1 && !!metrics[0].unit && metrics.every(row => row.status === "complete")}>
    <div className="agent-business-card-list">
      {metrics.map(row => <article key={row.revision} className="agent-business-card">
        <b className="agent-business-card-title">{label(row)} · {kindsOfMetric[row.kind]}</b>
        <div>{quality[row.status]} · 有效 {row.valid} / {row.expected} · {row.unit || "单位未核实"}</div>
        {columns.map(name => <div key={name}>{name}　<strong>{format(row, name)}</strong></div>)}
        {row.issues.length > 0 && <div>{row.issues.join("，")}</div>}
        {row.missing_dates.length > 0 && <div>缺失日期　{row.missing_dates.join("、")}</div>}
        {row.kind === "forecast" && row.status === "complete" &&
          <div>最近三个已结束完整月的用电总量 ÷ 总天数 × 目标月天数，数据截至 {row.through}。仅供参考。</div>}
        {row.source_digest && <details className="text-xs break-all">
          <summary className="cursor-pointer">查看版本依据</summary>
          <div>记录版本　{row.revision}</div>
          <div>来源指纹　{row.source_digest}</div>
          {row.kind === "forecast" && !!row.basis?.length && <div>近三月指标版本　{row.basis.slice(-3).join("、")}</div>}
          {row.kind === "error" && row.basis?.length === 2 && <div>原预测版本　{row.basis[0]}<br />实绩版本　{row.basis[1]}</div>}
        </details>}
        <div className="text-xs text-[var(--color-text-secondary)]">
          {row.source} · {row.kind !== "forecast" && `截至 ${row.through} · `}口径 {row.version} ·
          {new Date(row.generated_at).toLocaleString("zh-CN")} · {row.revision.slice(0, 8)}
        </div>
      </article>)}
    </div>
  </AgentResultTable>
}

const sourceSchema = z.object({
  metrics: z.array(metricSchema).max(24).optional().catch(undefined),
  operation: z.string().min(1).max(120),
  result_kind: z.string(),
  label: z.string().trim().min(1).max(82).optional(),
  presentation: z.string().optional(),
  page: positive.optional(),
  page_size: positive.optional(),
  offset: count.optional(),
  next_offset: count.optional(),
  rows_returned: count.optional(),
  rows_presented: count.optional(),
  total: count.optional(),
  has_more: z.boolean().optional(),
  coverage: z.object({
    status: z.string(),
    pages_read: positive,
    rows_read: count,
    next_page: positive.optional(),
  }).optional(),
})

function readSource(raw: unknown) {
  const result = sourceSchema.safeParse(raw)
  if (!result.success) return
  const value = result.data
  const kind = kinds.get(value.result_kind)
  if (!kind) return
  const label = value.label ?? kind
  const { rows_returned: rows, rows_presented: presented, total, page, coverage, presentation } = value
  const details: string[] = []
  let limited = false
  let nextPage: number | undefined
  if (presented !== undefined && presented > (rows ?? 0)) return

  if (coverage) {
    const status = coverageLabels.get(coverage.status)
    const pages = coverage.pages_read
    if (!status || coverage.rows_read !== rows) return
    limited = coverage.status !== "complete"
    if (!limited && (value.has_more || coverage.next_page != null || total !== rows)) return
    details.push(status, `已读 ${pages} 页`)
    if (limited && coverage.status !== "inconsistent" && coverage.next_page === pages + 1) {
      details.push(`第 ${pages + 1} 页起待查`)
      if (page === 1 && value.page_size && rows === pages * value.page_size &&
        total !== undefined && rows < total && value.has_more !== false &&
        (coverage.status === "timeout" || coverage.status === "budget_exhausted")) {
        nextPage = pages + 1
      }
    }
  } else {
    limited = (page ?? 1) > 1 || value.has_more === true || value.next_offset !== undefined ||
      (value.offset ?? 0) > 0 || (rows !== undefined && total !== undefined && rows < total)
    if (page) details.push(`第 ${page} 页`)
    if (page && value.page_size && rows === value.page_size && total !== undefined &&
      page * value.page_size < total && value.has_more !== false && value.next_offset === undefined &&
      value.offset === undefined) {
      nextPage = page + 1
    }
    if (limited) details.push("仅覆盖部分范围")
    else if (page && total === undefined && value.has_more === undefined) {
      limited = true
      details.push("总数未核实")
    }
  }
  if (rows !== undefined) {
    const unit = value.result_kind === "statistics" ? "行" : "条"
    const reliableTotal = total !== undefined && total >= rows &&
      coverage?.status !== "inconsistent"
    details.push(`返回 ${rows} ${unit}` + (reliableTotal ? `，共 ${total} ${unit}` : ""))
  }
  if (typeof presentation === "string") {
    const text = presentations.get(presentation)
    if (text) details.push(text)
    if (["unavailable", "partial_groups", "partial_fields"].includes(presentation)) limited = true
  }
  if (rows !== undefined && presented !== undefined && presented < rows &&
    presentation !== "grouped" && presentation !== "partial_groups" && presentation !== "field_projection") {
    details.push(`用于回答的明细 ${presented} 条`)
    limited = true
  }
  const continuation = nextPage && value.page_size
    ? `请查询同一来源第 ${nextPage} 页，每页 ${value.page_size} 条，沿用原筛选条件。无法确定条件时先向我确认。`
    : undefined
  return { label, limited, metrics: value.result_kind === "statistics" ? value.metrics : undefined, description: details.join(" · ") || kind, continuation }
}

export function AgentQuerySources({ value, onDraft }: { value: unknown; onDraft?: (text: string) => void }) {
  if (!Array.isArray(value)) return null
  const sources = value.slice(0, 6).map(readSource).filter((source) => source !== undefined)
  if (!sources.length) return null
  const limited = sources.some((source) => source.limited)
  const continuation = value.length === 1 ? sources[0].continuation : undefined
  return (<>
    {sources.map((source, index) => source.metrics?.length
      ? <MetricResults key={index} metrics={source.metrics} /> : null)}
    <details className="agent-query-sources">
      <summary>
        <DatabaseOutlined aria-hidden="true" />
        查询依据 · {sources.length} 项
        {limited && <strong>部分范围待核实</strong>}
        <DownOutlined aria-hidden="true" />
      </summary>
      <ol>
        {sources.map((source, index) => (
          <li key={index}>
            <b>{source.label}</b>
            <span>{source.description}</span>
          </li>
        ))}
      </ol>
      {continuation && onDraft && (
        <Button type="link" size="small" onClick={() => onDraft(continuation)}>继续核对下一页</Button>
      )}
    </details>
  </>)
}
