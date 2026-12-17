import { useState, type ReactNode } from "react"
import { App, Button, Input, Modal, Tooltip } from "antd"
import { CopyOutlined, ExpandOutlined, SearchOutlined } from "@ant-design/icons"

const numberPattern = /^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?%?$/
const valueOf = (text: string) => Number(text.replace(/[,%]/g, ""))
const plain = (text: string) => text.replace(/\*\*/g, "").trim()

export function AgentResultTable({ headers, rows, children, allowChart = true }: {
  headers: string[]; rows: string[][]; children: ReactNode; allowChart?: boolean
}) {
  const { message } = App.useApp()
  const [mode, setMode] = useState("卡片")
  const [wide, setWide] = useState(false)
  const [filter, setFilter] = useState("")
  const [sort, setSort] = useState({ column: -1, direction: 1 })
  const numeric = headers.flatMap((name, i) => {
    if (!i || /编号|编码|序号|日期|证件|电话|批号|代码|ID/i.test(name)) return []
    const percent = plain(rows[0][i]).endsWith("%")
    return rows.every(row => {
      const text = plain(row[i])
      return numberPattern.test(text) && text.endsWith("%") === percent && Number.isFinite(valueOf(text))
    }) ? [i] : []
  })
  const [selected, setSelected] = useState(-1)
  const metric = numeric.includes(selected) ? selected : numeric[0]
  const modes = allowChart && numeric.length ? ["卡片", "表格", "图表"] : ["卡片", "表格"]
  const view = modes.includes(mode) ? mode : "表格"
  const term = filter.trim().toLowerCase()
  const shown = rows.filter(row => row.some(cell => cell.toLowerCase().includes(term)))
  if (sort.column >= 0 && sort.column < headers.length) {
    const column = sort.column
    shown.sort((a, b) => sort.direction * (numeric.includes(column)
      ? valueOf(plain(a[column])) - valueOf(plain(b[column]))
      : a[column].localeCompare(b[column], "zh-CN", { numeric: true })))
  }
  const maximum = view === "图表" ? shown.reduce((max, row) => Math.max(max, valueOf(plain(row[metric]))), 0) : 0

  async function copy() {
    try {
      const data = view === "卡片" ? rows : shown
      await navigator.clipboard.writeText([headers, ...data].map(row => row.map(cell => {
        const text = plain(cell).replace(/[\r\n\t]/g, " ")
        return /^[=+@-]/.test(text) && !/^-\d+(?:\.\d+)?$/.test(text) ? "'" + text : text
      }).join("\t")).join("\n"))
      message.success("已复制表格")
    } catch {
      message.error("无法复制，请手动选择表格内容")
    }
  }

  function body() {
    return <div className="agent-results">
      <div className="agent-result-tools">
        {modes.map(label => <button key={label} type="button" aria-pressed={label === view}
          onClick={() => setMode(label)}>{label}</button>)}
        <Tooltip title="复制表格" trigger={["hover", "focus"]}>
          <Button icon={<CopyOutlined />} aria-label="复制表格" size="small" type="text"
            disabled={view !== "卡片" && !shown.length} onClick={() => void copy()} />
        </Tooltip>
        {!wide && <Button icon={<ExpandOutlined />} type="text" size="small" aria-label="放大结果"
          onClick={() => setWide(true)} />}
      </div>
      {view === "卡片" ? children : <>
        <div className="agent-result-filter">
          <Input allowClear prefix={<SearchOutlined />} aria-label="筛选查询结果" placeholder="筛选当前结果"
            value={filter} onChange={event => setFilter(event.target.value)} />
          <span>{shown.length} 条</span>
        </div>
        {!shown.length ? <p role="status">没有匹配的记录</p> : view === "表格" ?
          <div className="agent-result-scroll" tabIndex={0} role="region" aria-label="查询结果表">
            <table>
              <thead><tr>{headers.map((header, i) =>
                <th key={i} aria-sort={sort.column !== i ? "none" : sort.direction === 1 ? "ascending" : "descending"}>
                  <button type="button" onClick={() => setSort({ column: i, direction: sort.column === i ? -sort.direction : 1 })}>
                    {plain(header)} <span aria-hidden="true">{sort.column !== i ? "↕" : sort.direction === 1 ? "↑" : "↓"}</span>
                  </button>
                </th>)}</tr></thead>
              <tbody>{shown.map((row, i) => <tr key={i}>{row.map((cell, j) =>
                <td key={j}>{plain(cell) || "—"}</td>)}</tr>)}</tbody>
            </table>
          </div> :
          <div className="agent-result-bars">
            <select aria-label="图表指标" value={metric} onChange={event => setSelected(Number(event.target.value))}>
              {numeric.map(i => <option key={i} value={i}>{plain(headers[i])}</option>)}
            </select>
            <ol>{shown.map((row, i) => <li key={i}>
              <span>{plain(row[0]) || "未命名"}</span><strong>{plain(row[metric])}</strong>
              <div aria-hidden="true"><div style={{ width: (maximum ? valueOf(plain(row[metric])) / maximum * 100 : 0) + "%" }} /></div>
            </li>)}</ol>
          </div>}
      </>}
    </div>
  }

  return <section className="agent-business-panel" aria-label="业务卡片列表">
    <div className="agent-business-panel-head"><span>查询结果</span><span>共 {rows.length} 条</span></div>
    {!wide && body()}
    {wide && <Modal open width={960} title="查询结果" footer={null} onCancel={() => setWide(false)}>{body()}</Modal>}
  </section>
}
