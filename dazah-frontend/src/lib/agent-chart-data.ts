import type { EChartsType } from "echarts"

type ChartReader = Pick<EChartsType, "getDom" | "getOption" | "isDisposed">
  & { on?: (event: "finished", notify: () => void) => void }

export const agentChartChanged = "dazah:agent-chart-changed"

const chartInstances = new WeakMap<HTMLElement, ChartReader>()
const pointsPerSeries = 40
const maxSeries = 8
const maxChartText = 1800

export function registerAgentChart(chart: ChartReader) {
  const node = chart.getDom()
  if (chartInstances.get(node) === chart) return
  chartInstances.set(node, chart)
  // Canvas redraws don't produce DOM mutations. Only signal a refresh, never broadcast values.
  const notify = () => {
    if (chartInstances.get(node) === chart) node.dispatchEvent(new Event(agentChartChanged, { bubbles: true }))
  }
  chart.on?.("finished", notify)
  notify()
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value))
    : {}
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function text(value: unknown, limit = 100) {
  if (typeof value !== "string" || value.length > limit) return ""
  return value.replace(/\s+/g, " ").trim()
}

function label(value: unknown) {
  return text(record(value).value ?? value, 64)
    || (typeof value === "number" && Number.isFinite(value) ? String(value) : "")
}

function pointValue(value: unknown, dimensions: unknown[]): string | undefined {
  if (value === null || value === "-") return "缺失"
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : undefined
  if (typeof value === "string" && /^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(value) && value.length <= 40) return value
  if (!Array.isArray(value) || !value.length || value.length > 12) return
  const values = value.map((entry, index) => {
    const valueText = Array.isArray(entry) ? undefined : pointValue(entry, []) ?? text(entry, 64)
    if (!valueText) return undefined
    const dimension = text(record(dimensions[index]).name)
    return dimension ? `${dimension}=${valueText}` : valueText
  })
  if (values.every(item => item !== undefined)) return `(${values.join(", ")})`
}

function zoomRange(zooms: unknown[], size: number, axisKey: string, axisIndex: number) {
  let first = 0
  let last = size - 1
  for (const value of zooms) {
    const zoom = record(value)
    const indexes = zoom[axisKey]
    if (!(Array.isArray(indexes) ? indexes.includes(axisIndex) : indexes === axisIndex)) continue
    if (typeof zoom.startValue === "number") first = Math.max(first, Math.ceil(zoom.startValue))
    else if (typeof zoom.start === "number") first = Math.max(first, Math.ceil(zoom.start * (size - 1) / 100))
    if (typeof zoom.endValue === "number") last = Math.min(last, Math.floor(zoom.endValue))
    else if (typeof zoom.end === "number") last = Math.min(last, Math.floor(zoom.end * (size - 1) / 100))
  }
  return { first, last }
}

/** Project the chart's current rendered series using only its public read APIs. */
export function readAgentChart(node: HTMLElement, isPrivate: (value: string) => boolean) {
  const chart = chartInstances.get(node)
  if (!chart || chart.isDisposed() || node.hasAttribute("data-agent-chart-loading")) return
  const option = record(chart.getOption())
  const legendSelections = list(option.legend).map(entry => record(record(entry).selected))
  const series = list(option.series).map(record).filter(item =>
    list(item.data).length && !legendSelections.some(selection => selection[text(item.name)] === false),
  )
  const lines: string[] = []
  let truncated = series.length > maxSeries
  const lineLimit = Math.floor(maxChartText / Math.max(1, Math.min(series.length, maxSeries))) - 1
  for (const [index, item] of series.slice(0, maxSeries).entries()) {
    const xIndex = typeof item.xAxisIndex === "number" ? item.xAxisIndex : 0
    const yIndex = typeof item.yAxisIndex === "number" ? item.yAxisIndex : 0
    const xAxis = record(list(option.xAxis)[xIndex])
    const yAxis = record(list(option.yAxis)[yIndex])
    const horizontal = yAxis.type === "category"
    const categories = list((horizontal ? yAxis : xAxis).data)
    const units = text((horizontal ? xAxis : yAxis).name)
    const name = text(item.name) || `系列 ${index + 1}`
    if (isPrivate(name) || isPrivate(units)) continue
    const data = list(item.data)
    const { first, last } = categories.length
      ? zoomRange(list(option.dataZoom), data.length, horizontal ? "yAxisIndex" : "xAxisIndex", horizontal ? yIndex : xIndex)
      : { first: 0, last: data.length - 1 }
    const dimensions = list(record(list(option.radar)[typeof item.radarIndex === "number" ? item.radarIndex : 0]).indicator)
    const prefix = units ? `${name}（${units}）` : name
    let line = `${prefix}：`
    for (let position = first; position <= last && position < first + pointsPerSeries; position++) {
      const point = data[position]
      const item = record(point)
      const pointLabel = text(item.name, 64) || label(categories[position]) || String(position + 1)
      if (isPrivate(pointLabel)) continue
      if (legendSelections.some(selection => selection[pointLabel] === false)) continue
      const value = pointValue("value" in item ? item.value : point, dimensions)
      if (value === undefined || isPrivate(value)) continue
      const entry = `${pointLabel}=${value}`
      const separator = line.endsWith("：") ? "" : "、"
      if (line.length + separator.length + entry.length > lineLimit) {
        truncated = true
        break
      }
      line += separator + entry
    }
    truncated ||= last - first + 1 > pointsPerSeries
    if (!line.endsWith("：")) lines.push(line)
  }
  if (!lines.length) return
  const title = text(record(list(option.title)[0]).text) || text(node.getAttribute("aria-label"))
    || text(node.closest(".ant-card")?.querySelector(".ant-card-head-title")?.textContent)
    || text(node.parentElement?.closest("section[aria-label], [role='region'][aria-label]")?.getAttribute("aria-label"))
    || text(series[0]?.name) || "图表"
  if (isPrivate(title)) return
  return { title, data: lines.join("\n"), truncated }
}
