/* @vitest-environment happy-dom */
import { App } from "antd"
import { act, useState } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { AgentParameterEditor } from "./AgentParameterEditor"
import { AgentSemanticSearch } from "./AgentSemanticSearch"
import { AgentSharingScope, useAgentShortcuts } from "./AgentShortcuts"
import { AgentConversationFind } from "./AgentConversationFind"
import { AgentResultTable } from "./AgentResultTable"

const search = vi.hoisted(() => vi.fn())
vi.mock("@/actions/agent-runtime", () => ({ searchMemory: search }))
vi.mock("./pageContext", () => ({
  currentPageHint: () => ({
    filters: { year: "2026" },
    snapshot: { text: "A | 20", charts: [{ title: "产量", data: "20" }] },
  }),
}))

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  search.mockReset()
})

function field(label: string) {
  const element = document.querySelector<HTMLInputElement | HTMLSelectElement>(`[aria-label="${label}"]`)
  if (!element) throw new Error(label)
  return element
}

async function input(label: string, value: string) {
  const el = field(label)
  await act(async () => {
    const select = el instanceof HTMLSelectElement
    const proto = select ? HTMLSelectElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, "value")?.set?.call(el, value)
    el.dispatchEvent(new Event(select ? "change" : "input", { bubbles: true }))
  })
}

function button(label: string) {
  const match = Array.from(document.querySelectorAll("button")).find(el =>
    el.getAttribute("aria-label") === label || el.textContent?.replace(/\s/g, "").startsWith(label))
  if (!match) throw new Error(label)
  return match
}
async function click(label: string) {
  await act(async () => button(label).click())
}

it("validates item prices and years, restores originals and submits only edited fields", async () => {
  const save = vi.fn()
  const props = {
    fields: { "items.0.unit_price": "12", year: "2025", repeat: "weekdays", purpose: "" },
    args: { items: [{ product_name: "滤纸", material_code: "F01", unit: "盒" }] },
    summary: "核对采购", busy: false, error: "", purchase: true, onCancel: vi.fn(), onSave: save,
  }
  await act(async () => root.render(<AgentParameterEditor {...props} expired={false} />))
  expect(document.body.textContent).toContain("滤纸 · F01 · 单位 盒")
  expect(button("更新预览").disabled).toBe(true)
  const price = "明细 1 · 单价"
  for (const [value, error] of [["0", "单价必须大于零"], ["1.23456", "最多四位小数"], ["", "请填写此项"]]) {
    await input(price, value)
    expect(document.body.textContent).toContain(error)
    expect(button("更新预览").disabled).toBe(true)
  }
  await input(price, " 12.5 ")
  await input("年度", "1999")
  expect(document.body.textContent).toContain("2000 到 2100")
  await click("还原年度")
  expect(field("年度").value).toBe("2025")
  await input("重复周期", "daily")
  expect(document.body.textContent).toContain("已修改 2 项")
  await click("更新预览")
  expect(save).toHaveBeenCalledWith({ "items.0.unit_price": "12.5", repeat: "daily" })
  await act(async () => root.render(<AgentParameterEditor {...props} expired />))
  expect(field(price).disabled).toBe(true)
  expect(button("更新预览").disabled).toBe(true)
})

it("keeps search results read-only and clears stale references on a new or failed search", async () => {
  const open = vi.fn()
  const pick = vi.fn()
  const item = { message_id: "m", session_id: "s", title: "产量", text: "上月产量", created_at: "2026-10-01", matches: ["上月"] }
  search.mockResolvedValueOnce({ ok: true, data: { mode: "local", items: [item] } })
    .mockResolvedValueOnce({ ok: false, message: "无权检索" })
    .mockRejectedValueOnce(new Error("offline"))
  await act(async () => root.render(<AgentSemanticSearch initial="月" onOpen={open} onPick={pick} onClose={vi.fn()} />))
  expect(button("检索").disabled).toBe(true)
  await input("检索主题", " 上月 ")
  await click("检索")
  expect(search).toHaveBeenCalledWith({ query: "上月" })
  expect(document.body.textContent).toContain("本地匹配")
  await click("打开会话")
  await click("只读引用")
  expect(open).toHaveBeenCalledWith("s")
  expect(pick).toHaveBeenCalledWith({ sessionId: "s", title: "产量", message_id: "m", text: "上月产量", created_at: item.created_at })
  await input("检索主题", "库存")
  expect(document.body.textContent).not.toContain("上月产量")
  await click("检索")
  expect(document.body.textContent).toContain("无权检索")
  await click("检索")
  expect(document.body.textContent).toContain("检索失败")
})

function Composer() {
  const [draft, setDraft] = useState("")
  const page = { path: "/production", name: "生产" }
  const menu = useAgentShortcuts({ composer: { current: null }, draft, setDraft, page, attachments: [], disabled: false })
  return <><AgentSharingScope page={page} />{menu.buttons}{menu.popup}
    <textarea value={draft} onChange={event => menu.change(event.target)} onKeyDown={menu.keyDown} {...menu.inputProps} />
  </>
}

it("navigates shortcut choices without submitting and previews only the shared context", async () => {
  await act(async () => root.render(<Composer />))
  const composer = host.querySelector("textarea")!
  async function press(key: string) {
    await act(async () => { composer.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true })) })
  }
  await click("快捷指令")
  await press("ArrowUp")
  expect(host.querySelector('[aria-selected="true"]')?.textContent).toContain("总结对话")
  await press("Enter")
  expect(composer.value).toContain("请总结本次对话")
  await click("引用上下文")
  await press("ArrowDown")
  await press("Escape")
  expect(host.querySelector('[role="listbox"]')).toBeNull()
  await click("引用上下文")
  await click("产量")
  expect(composer.value).toContain("图表「产量」")
  await click("引用上下文")
  await press("Tab")
  expect(host.querySelector('[role="listbox"]')).toBeNull()
  await click("查看共享范围 生产")
  expect(document.body.textContent).toContain("年份　2026")
  expect(document.body.textContent).toContain("A | 20")
})

it("reindexes updated messages, including newly streamed blocks, and removes obsolete matches", async () => {
  const body = document.createElement("div")
  body.innerHTML = '<div class="agent-message-content">甲</div><div class="agent-message-content">乙</div>'
  await act(async () => root.render(<AgentConversationFind transcript={{ current: body }} onClose={vi.fn()} />))
  await input("查找当前对话", "甲")
  expect(host.textContent).toContain("1 / 1")
  await act(async () => {
    body.lastElementChild!.textContent = "甲"
    await new Promise(resolve => setTimeout(resolve, 200))
  })
  expect(host.textContent).toContain("1 / 2")
  await click("下一处")
  expect(host.textContent).toContain("2 / 2")
  await click("上一处")
  expect(host.textContent).toContain("1 / 2")
  await act(async () => {
    body.replaceChildren()
    await new Promise(resolve => setTimeout(resolve, 200))
  })
  expect(host.textContent).toContain("无匹配")
  expect(button("下一处").disabled).toBe(true)
})

it("sorts numeric results, filters exports, escapes spreadsheet formulas and switches chart metrics", async () => {
  const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined)
  await act(async () => root.render(<App><AgentResultTable headers={["名称", "数量", "占比"]}
    rows={[["=A", "12", "60%"], ["B", "8", "40%"]]}>摘要</AgentResultTable></App>))
  await click("表格")
  await click("数量")
  expect(host.querySelector("tbody td")?.textContent).toBe("B")
  await click("数量")
  expect(host.querySelector("tbody td")?.textContent).toBe("=A")
  await input("筛选查询结果", "=A")
  await click("复制表格")
  expect(write).toHaveBeenCalledWith("名称\t数量\t占比\n'=A\t12\t60%")
  await input("筛选查询结果", "不存在")
  expect(button("复制表格").disabled).toBe(true)
  await input("筛选查询结果", "")
  await click("图表")
  await input("图表指标", "2")
  expect(host.querySelector("li strong")?.textContent).toBe("60%")
  await click("放大结果")
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain("40%")
})
