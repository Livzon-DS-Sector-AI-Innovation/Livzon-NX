import { readAgentChart } from "@/lib/agent-chart-data"

const filterKeys = new Set([
  "keyword", "status", "page", "page_size", "date_from", "date_to",
  "department_id", "product_id", "year", "month", "dataset",
])

const actionSelector = 'button, a[href], [role="button"], [role="tab"], [role="menuitem"], summary'
const excludedSelector = '[hidden], [aria-hidden="true"], [inert], [data-agent-private], .sr-only, script, style, template, iframe, canvas, svg, input, textarea, select, [contenteditable]:not([contenteditable="false"])'
const lineSelector = 'h1, h2, h3, h4, h5, h6, p, li, tr, dt, dd, [role="row"], [data-agent-record]'
const cellSelector = 'td, th, [role="cell"], [role="gridcell"], [role="columnheader"], [data-agent-record] > *'
const credential = /\b(?:api[ _-]?key|(?:access|refresh|session)[ _-]?token|authorization|password|cookie|(?:app|client)[ _-]?secret|(?:private|secret)[ _-]?key)\b|密钥|密码|令牌|凭据/i
const credentialValue = /\bBearer\s+\S+|\b(?:sk-[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b/i
const maxText = 3600
const maxCharts = 8

function isPrivate(value: string) {
  return credential.test(value) || credentialValue.test(value)
}

function readPageSnapshot(root: HTMLElement) {
  const charts: NonNullable<ReturnType<typeof readAgentChart>>[] = []
  const lines: string[] = []
  let line = ""
  let textLength = 0
  let truncated = false
  let visited = 0
  const tables = new WeakMap<Element, boolean>()

  function closeLine() {
    const clean = line.trim()
    line = ""
    if (!clean || isPrivate(clean)) return
    const remaining = maxText - textLength - Number(lines.length > 0)
    if (clean.length > remaining) {
      truncated = true
      return
    }
    lines.push(clean)
    textLength += clean.length + Number(lines.length > 1)
  }

  function read(node: Node) {
    if (++visited > 15000) {
      truncated = true
      return
    }
    if (node.nodeType === Node.TEXT_NODE) {
      line += (node.textContent ?? "").replace(/\s+/g, " ")
      return
    }
    if (!(node instanceof HTMLElement) || node.matches(excludedSelector)) return
    if (node.matches('form, [role="form"]')) return
    const style = window.getComputedStyle(node)
    if (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse"
      || style.opacity === "0" || style.contentVisibility === "hidden") return
    if (node instanceof HTMLDetailsElement && !node.open) return

    if (node.matches('table, [role="grid"], [role="table"]')) {
      // Ant Design can render a table header separately from the scrolling rows.
      const table = node.closest('.ant-table-container') ?? node
      let hasCredentials = tables.get(table)
      if (hasCredentials === undefined) {
        hasCredentials = Array.from(table.querySelectorAll('th, [role="columnheader"]'))
          .some((header) => credential.test(header.textContent ?? ""))
        tables.set(table, hasCredentials)
      }
      if (hasCredentials) return
    }

    // A record link is data. Its children still need the same visibility checks.
    const recordLink = node.matches('a[href]') && node.closest(cellSelector)
    if (node.matches(actionSelector) && !recordLink && !node.hasAttribute("data-agent-record")) return

    let chart
    try {
      chart = readAgentChart(node, isPrivate)
    } catch {
      // A chart can be disposed during refresh. Keep the other page sections.
      truncated = true
      return
    }
    if (chart) {
      if (charts.length < maxCharts) charts.push(chart)
      else truncated = true
      return
    }

    if (node.matches('dd') && credential.test(node.previousElementSibling?.textContent ?? "")) return
    const isLine = (node.matches(lineSelector) || ["block", "flex", "grid", "list-item"].includes(style.display))
      && !node.closest(cellSelector)
    if (isLine) closeLine()
    if (node.matches(cellSelector) && line.trim()) line = line.trimEnd() + " | "
    for (const child of node.childNodes) {
      read(child)
      if (visited > 15000) break
    }
    if (isLine) closeLine()
  }

  read(root)
  closeLine()
  return charts.length || lines.length
    ? { text: lines.join("\n"), ...(charts.length > 0 && { charts }), truncated }
    : undefined
}

/** Read the rendered dashboard at send time. The backend resolves names and grants. */
export function buildAgentPageHint(location: Pick<Location, "pathname" | "search">, pageRoot?: HTMLElement | null) {
  const filters: Record<string, string> = {}
  for (const [key, value] of new URLSearchParams(location.search)) {
    if (filterKeys.has(key) && value.length <= 200 && !isPrivate(value)) filters[key] = value
  }
  const snapshot = pageRoot?.dataset.agentPage === location.pathname
    && !/^\/system(\/|$)/.test(location.pathname) && !location.pathname.split("/").includes("settings")
    ? readPageSnapshot(pageRoot)
    : undefined
  return { route_path: location.pathname, filters, ...(snapshot && { snapshot }) }
}

export function currentPageHint(path: string) {
  if (window.location.pathname !== path) return
  const root = document.querySelector<HTMLElement>("main[data-agent-page]")
  if (root?.dataset.agentPage === path) return buildAgentPageHint(window.location, root)
}
