import { Fragment, useState } from "react"
import { Button, Input, Modal } from "antd"
import { UndoOutlined } from "@ant-design/icons"
import type { components } from "@/types/generated/schema"

export type ParameterChanges = components["schemas"]["ConfirmationRevision"]["changes"]

export const parameterLabels = new Map(Object.entries({
  title: "标题", quantity: "数量", material_name: "物料名称", material_code: "物料编码",
  department: "部门", request_department: "申购部门", unit: "单位", unit_price: "单价",
  record_id: "记录编号", status: "状态", date: "日期", reason: "原因", items: "明细",
  description: "说明", remark: "备注", start_date: "开始日期", end_date: "结束日期",
  product_name: "产品名称", workshop: "车间", plan_date: "计划日期", request_date: "申购日期",
  purpose: "用途", remarks: "备注", affected_items: "影响范围", deviation_code: "偏差编号",
  year: "年度", version: "版本", content: "正文", category_id: "分类编号", category: "采购类别",
  time: "提醒时间", repeat: "重复周期", timezone: "时区", page_key: "台账页面",
  specification: "规格", rule_model: "规格型号", material_description: "物料说明",
  material: "材质", brand: "品牌", item_category: "明细类型",
}))

export function parameterLabel(path: string) {
  const [group, index, name] = path.split(".")
  const label = parameterLabels.get(name || group) ?? path
  return name ? "明细 " + (Number(index) + 1) + " · " + label : label
}

function issue(name: string, value: string, purchase: boolean) {
  if (!value && !["purpose", "remarks"].includes(name)) return "请填写此项"
  if (name === "year" && (!/^\d{4}$/.test(value) || Number(value) < 2000 || Number(value) > 2100)) {
    return "请输入 2000 到 2100 之间的年份"
  }
  if (name === "quantity" || name === "unit_price") {
    if (!/^\d{1,14}(?:\.\d{1,4})?$/.test(value)) return "请输入非负数，最多四位小数"
    if (purchase && !/[1-9]/.test(value)) return "单价必须大于零"
  }
  if (Array.from(value).length > 3000) return "内容过长"
  return ""
}

function formatValue(field: string, text: string) {
  if (field === "repeat") return text === "weekdays" ? "工作日" : "每天"
  return text || "未填写"
}

function rowIndex(path: string) {
  const index = /^items\.(\d+)\./.exec(path)?.[1]
  return index === undefined ? -1 : Number(index)
}

function itemTitle(args: unknown, index: number) {
  const row: unknown = args && typeof args === "object" && "items" in args && Array.isArray(args.items)
    ? args.items[index] : null
  if (!row || typeof row !== "object") return ""
  const name = "product_name" in row && typeof row.product_name === "string" ? row.product_name : ""
  const code = "material_code" in row && typeof row.material_code === "string" ? row.material_code : ""
  const unit = "unit" in row && typeof row.unit === "string" ? row.unit : ""
  return [name, code, unit && "单位 " + unit].filter(Boolean).join(" · ")
}

export function AgentParameterEditor({ fields, args, summary, busy, error, expired, purchase, onCancel, onSave }: {
  fields: ParameterChanges
  args: unknown
  summary: string
  busy: boolean
  error: string
  expired: boolean
  purchase: boolean
  onCancel: () => void
  onSave: (changes: ParameterChanges) => void
}) {
  const [draft, setDraft] = useState(fields)
  const entries = Object.entries(fields).sort(([a], [b]) => rowIndex(a) - rowIndex(b))
  const changes = Object.fromEntries(entries.filter(([path, original]) => draft[path].trim() !== original.trim())
    .map(([path]) => [path, draft[path].trim()]))
  const changed = Object.keys(changes).length
  const invalid = Object.entries(changes).some(([path, value]) => issue(path.split(".").at(-1) ?? path, value, purchase))
  return <Modal open title="修改参数" width={520} onCancel={onCancel}
    mask={{ closable: false }} closable={!busy} keyboard={!busy} confirmLoading={busy}
    okText="更新预览" cancelText="放弃修改" cancelButtonProps={{ disabled: busy }}
    okButtonProps={{ disabled: expired || !changed || invalid }}
    onOk={() => onSave(changes)}>
    <div className="agent-parameter-editor">
      <header><strong>{summary}</strong><span>已修改 {changed} 项</span></header>
      <div className="agent-parameter-inputs">
        {entries.map(([path, original], index) => {
          const row = rowIndex(path)
          const heading = row >= 0 && (index === 0 || rowIndex(entries[index - 1][0]) !== row)
            ? itemTitle(args, row) : ""
          const name = path.split(".").at(-1) ?? path
          const value = draft[path]
          const label = parameterLabel(path)
          const dirty = Object.hasOwn(changes, path)
          const problem = dirty && issue(name, value.trim(), purchase)
          const props = {
            "aria-label": label, "aria-invalid": !!problem, value, disabled: busy || expired,
            required: !["purpose", "remarks"].includes(name),
            onChange: (event: { target: { value: string } }) => setDraft({ ...draft, [path]: event.target.value }),
          }
          return <Fragment key={path}>
            {heading && <strong className="agent-item-heading">明细 {row + 1} · {heading}</strong>}
            <div className="agent-parameter-field" data-dirty={dirty || undefined}>
              <label>
                <span>{label}{props.required && <span aria-hidden="true"> *</span>}</span>
                {name === "repeat" ? <select {...props}>
                  <option value="daily">每天</option><option value="weekdays">工作日（周一至周五）</option>
                </select> : ["content", "description", "remarks", "remark", "affected_items", "purpose"].includes(name)
                  ? <Input.TextArea {...props} autoSize={{ minRows: 2, maxRows: 6 }} />
                  : <Input {...props} type={name.endsWith("_date") ? "date" : name === "time" ? "time" : "text"}
                      inputMode={["quantity", "unit_price"].includes(name) ? "decimal" : name === "year" ? "numeric" : "text"} />}
              </label>
              {problem && <span role="status" className="agent-parameter-error">{problem}</span>}
              {dirty && <div className="agent-parameter-original">
                <span>原值  {formatValue(name, original)}</span>
                <Button type="text" size="small" disabled={busy} aria-label={"还原" + label}
                  icon={<UndoOutlined />} onClick={() => setDraft({ ...draft, [path]: original })}>还原</Button>
              </div>}
            </div>
          </Fragment>
        })}
      </div>
      {(expired || error) && <span role="status" className="agent-parameter-error">
        {expired ? "确认已过期，请返回核对任务状态。" : error}
      </span>}
    </div>
  </Modal>
}
