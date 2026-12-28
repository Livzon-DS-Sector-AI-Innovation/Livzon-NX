/* @vitest-environment happy-dom */
import { act, type ReactNode } from "react"
import { createRoot } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { getAdminNavigationMenus } from "@/lib/menu-config"
import { interceptSidebarNavigation } from "@/lib/sidebar-navigation"
import type { User } from "@/types/user"
import { WorkFolderProvider } from "./WorkFolderProvider"
import { SystemSettings } from "./SystemSettings"
import { PageHistory, FolderFooter, FolderRail, FolderSwitch, FolderTools } from "./WorkFolderRail"
import { useWorkFolders } from "./workFolderContext"

const location = vi.hoisted(() => ({ path: "/production" }))
const push = vi.hoisted(() => vi.fn())
vi.mock("next/navigation", () => ({
  usePathname: () => location.path,
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams("filter=private"),
}))
vi.mock("./AppearanceMenu", () => ({ AppearanceMenu: () => null }))
vi.mock("antd", () => ({
  Modal: ({ title, children }: { title: ReactNode; children: ReactNode }) =>
    <div role="dialog">{title}{children}</div>,
}))

const user: User = {
  id: "one", name: "测试", role: "admin", status: "active", auth_source: "local", grant_version: 1,
  module_codes: [], page_permissions: [], page_permission_rollouts: {},
}
const modules = getAdminNavigationMenus()
function Rail() {
  const work = useWorkFolders()
  return work && <>
    <FolderSwitch work={work} />
    {work.visible && <FolderRail work={work} />}
    <FolderFooter work={work} />
    <PageHistory />
    <FolderTools />
  </>
}

const host = document.createElement("div")
let root: ReturnType<typeof createRoot>
const frame = () => act(async () => { await new Promise(requestAnimationFrame) })
async function mount(account: User) {
  await act(async () => root.render(
    <WorkFolderProvider key={account.id + !!account.impersonation} modules={modules} user={account}><Rail /></WorkFolderProvider>,
  ))
  await frame()
  await frame()
}
function click(name: string) {
  const button = [...host.querySelectorAll("button")].find(el =>
    el.getAttribute("aria-label") === name || el.textContent?.trim() === name)
  if (!button) throw new Error("Missing action: " + name)
  return act(async () => button.click())
}
function fill(value: string) {
  const input = host.querySelector("input")
  if (!input) throw new Error("Missing input")
  return act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value)
    input.dispatchEvent(new Event("input", { bubbles: true }))
  })
}
const rows = () => Array.from(host.querySelectorAll("[data-folder-row]"), el => el.textContent)

async function drag(name: string, from: number, to: number, cancel = false) {
  const button = host.querySelector<HTMLButtonElement>(`[aria-label="拖动排序「${name}」"]`)
  const list = button?.parentElement?.parentElement
  if (!button || !list?.parentElement) throw new Error("Missing sortable list or handle")
  for (const el of [list, list.parentElement]) {
    vi.spyOn(el, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 300, list.children.length * 40))
  }
  const pointer = (type: string, y: number) => act(async () => {
    button.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerId: 1, isPrimary: true, clientX: 260, clientY: y }))
  })
  await pointer("pointerdown", from)
  await pointer("pointermove", to)
  if (cancel) await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })) })
  await pointer("pointerup", to)
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  delete host.dataset.theme
  localStorage.clear()
  vi.unstubAllGlobals()
  location.path = "/production"
  push.mockClear()
})

it("creates and organizes a cross-module folder, then keeps users and simulated sessions separate", async () => {
  await mount(user)
  expect(host.textContent).not.toContain("对照")
  expect(host.textContent).toContain("我的工作夹0 页")
  await click("工作夹")
  await click("切换工作夹，当前为我的工作夹")
  await click("新建工作夹")
  await fill("  ")
  await click("创建并添加页面")
  expect(host.querySelector('[role="alert"]')?.textContent).toBe("请填写工作夹名称")
  await fill("我的工作夹")
  await click("创建并添加页面")
  expect(host.querySelector('[role="alert"]')?.textContent).toBe("已存在同名工作夹")
  await fill("交接")
  await click("创建并添加页面")
  await fill("采购订单")
  await click("添加")
  await fill("生产日报")
  await click("添加")
  await click("完成")
  expect(rows()).toEqual(["01采购订单", "02生产日报"])
  await click("整理页面与顺序")
  expect(host.querySelector('[aria-label^="上移"],[aria-label^="下移"]')).toBeNull()
  await drag("生产日报", 60, 20)
  await click("重命名工作夹")
  await fill("交接清单")
  await click("保存")
  const saved = localStorage.getItem("dazah-work-folders:v1:one")
  expect(saved).toContain("交接清单")
  expect(saved).not.toContain("private")
  await mount({ ...user, id: "two" })
  expect(host.textContent).not.toContain("交接清单")
  await mount({ ...user, impersonation: { expires_at: "2099-01-01" } })
  await click("工作夹")
  expect(host.textContent).not.toContain("交接清单")
  expect(localStorage.getItem("dazah-work-folders:v1:one")).toBe(saved)
  await mount(user)
  expect(rows()).toEqual(["01生产日报", "02采购订单"])
  await click("整理页面与顺序")
  await click("从工作夹移除「生产日报」")
  await click("删除这个工作夹")
  await click("取消")
  expect(rows()).toEqual(["01采购订单"])
  await click("整理页面与顺序")
  await click("删除这个工作夹")
  await click("删除工作夹")
  expect(host.textContent).toContain("我的工作夹")
  expect(host.textContent).not.toContain("交接清单")
})

it("respects navigation interception, opens only authorized destinations and supports Ctrl K", async () => {
  localStorage.setItem("dazah-work-folders:v1:one", JSON.stringify({
    folders: [{ title: "计划", items: ["production:overview", "production:plan:scheduling"] }],
  }))
  await mount(user)
  const confirm = vi.fn()
  const stop = interceptSidebarNavigation(confirm)
  try {
    await click("工作夹")
    await click("02排产计划")
    expect(push).not.toHaveBeenCalled()
    expect(confirm).toHaveBeenCalledOnce()
    await act(async () => confirm.mock.calls[0][0]())
    expect(push).toHaveBeenCalledWith("/production/scheduling")
  } finally { stop() }
  await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true })) })
  await fill("采购订单")
  const input = host.querySelector("input")
  await act(async () => { input?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })) })
  expect(push).toHaveBeenLastCalledWith("/purchasing/order")
  expect(host.querySelector('[role="dialog"]')).toBeNull()
})

it("does not write back a second window's updates or confirm deletion of the wrong folder", async () => {
  await mount(user)
  await click("工作夹")
  await click("整理页面与顺序")
  await click("删除这个工作夹")
  const write = vi.spyOn(Storage.prototype, "setItem")
  try {
    const key = "dazah-work-folders:v1:one"
    const newValue = JSON.stringify({
      visible: true, active: 0, folders: [{ title: "交班", items: ["production:daily-report"] }],
    })
    await act(async () => {
      window.dispatchEvent(new StorageEvent("storage", { key, newValue }))
    })
    expect(host.querySelector('[role="dialog"]')).toBeNull()
    expect(host.textContent).toContain("交班")
    expect(rows()).toEqual(["01生产日报"])
    expect(write).not.toHaveBeenCalled()
  } finally { write.mockRestore() }
})

it("moves through authorized page history without replaying private filters", async () => {
  await mount(user)
  location.path = "/production/scheduling"
  await mount(user)
  await click("返回上一页")
  expect(push).toHaveBeenLastCalledWith("/production")
  location.path = "/production"
  await mount(user)
  await click("前进")
  expect(push).toHaveBeenLastCalledWith("/production/scheduling")
})

it("shows settings navigation on entry and preserves the business folder preference", async () => {
  localStorage.setItem("dazah-work-folders:v1:one", JSON.stringify({
    folders: [{ title: "日报", items: ["production:daily-report"] }],
  }))
  await mount(user)
  await click("工作夹")
  expect(rows()).toEqual(["01生产日报"])
  location.path = "/settings"
  await mount(user)
  expect(rows()).toHaveLength(0)
  await click("工作夹")
  expect(rows()).toEqual(["01生产日报"])
  await click("模块菜单")
  await click("返回上一页")
  expect(push).toHaveBeenLastCalledWith("/production")
  location.path = "/production"
  await mount(user)
  expect(rows()).toEqual(["01生产日报"])
})

it("places reset below folder management in settings and returns without resetting", async () => {
  await act(async () => root.render(
    <WorkFolderProvider modules={modules} user={user}><SystemSettings /></WorkFolderProvider>,
  ))
  await click("系统设置")
  const manage = [...host.querySelectorAll("button")].find(button => button.textContent === "整理当前工作夹")
  expect(manage?.nextElementSibling?.textContent).toBe("恢复初始工作夹")
  await click("恢复初始工作夹")
  expect(host.textContent).toContain("确认恢复")
  await click("返回上一级")
  expect(host.textContent).toContain("整理当前工作夹")
  await click("恢复初始工作夹")
  await click("取消")
  expect(host.querySelector('[role="dialog"]')).toBeNull()
})

it("returns one folder level at a time without committing, and close clears the stack", async () => {
  await mount(user)
  await click("工作夹")
  await click("切换工作夹，当前为我的工作夹")
  await click("整理当前工作夹")
  await click("重命名工作夹")
  await fill("不应保存")
  await click("返回上一级")
  expect(host.textContent).toContain("整理「我的工作夹」")
  await click("删除这个工作夹")
  await click("返回上一级")
  expect(host.textContent).toContain("整理「我的工作夹」")
  await click("返回上一级")
  expect(host.textContent).toContain("我的工作夹")
  expect(host.querySelector('[aria-label="返回上一级"]')).toBeNull()
  await click("新建工作夹")
  await click("关闭")
  expect(host.querySelector('[role="dialog"]')).toBeNull()
  await click("整理页面与顺序")
  expect(host.querySelector('[aria-label="返回上一级"]')).toBeNull()
})

it.each(["light", "dark"])("keeps the selected folder and its pages while reordering in %s mode", async theme => {
  const key = "dazah-work-folders:v1:one"
  localStorage.setItem(key, JSON.stringify({
    visible: true, active: 1, folders: [
      { title: "交班", items: [] }, { title: "排产", items: ["production:plan:scheduling"] },
      { title: "巡检", items: [] },
    ],
  }))
  host.dataset.theme = theme
  await mount(user)
  await click("切换工作夹，当前为排产")
  const order = () => Array.from(host.querySelectorAll('[role="dialog"] button[aria-pressed]'),
    el => el.getAttribute("title"))
  expect(host.querySelector('[aria-label^="上移工作夹"],[aria-label^="下移工作夹"]')).toBeNull()
  await drag("交班", 20, 100, true)
  expect(order()).toEqual(["交班", "排产", "巡检"])
  await drag("交班", 20, 100)
  expect(order()).toEqual(["排产", "巡检", "交班"])
  await drag("巡检", 60, 20)
  expect(order()).toEqual(["巡检", "排产", "交班"])
  expect(rows()).toEqual(["01排产计划"])
  expect(push).not.toHaveBeenCalled()
  await mount({ ...user, id: "two" })
  await mount(user)
  await click("切换工作夹，当前为排产")
  expect(order()).toEqual(["巡检", "排产", "交班"])
  await click("整理当前工作夹")
  await click("恢复初始工作夹")
  await click("确认恢复")
  expect(host.textContent).toContain("我的工作夹0 页")
})

it("confirms removing the last folder and keeps an empty default", async () => {
  await mount(user)
  await click("工作夹")
  await click("整理页面与顺序")
  await click("重命名工作夹")
  await fill("临时")
  await click("保存")
  await click("整理页面与顺序")
  await click("删除这个工作夹")
  expect(host.textContent).toContain("删除「临时」")
  expect(host.textContent).toContain("空的「我的工作夹」")
  await click("删除工作夹")
  expect(rows()).toEqual([])
  await click("切换工作夹，当前为我的工作夹")
  expect(host.querySelectorAll('[role="dialog"] button[aria-pressed]')).toHaveLength(1)
})

it.each(["light", "dark"])("reorders pages only on drop and preserves the folder in %s mode", async theme => {
  host.dataset.theme = theme
  localStorage.setItem("dazah-work-folders:v1:one", JSON.stringify({
    visible: true, folders: [{ title: "日常", items: ["production:daily-report", "production:plan:scheduling", "purchasing:order"] }],
  }))
  await mount(user)
  await click("整理页面与顺序")
  await drag("生产日报", 20, 100, true)
  expect(rows()).toEqual(["01生产日报", "02排产计划", "03采购订单"])
  await drag("生产日报", 20, 100)
  expect(rows()).toEqual(["01排产计划", "02采购订单", "03生产日报"])
  expect(push).not.toHaveBeenCalled()
  await click("从工作夹移除「采购订单」")
  await click("从工作夹移除「生产日报」")
  expect(rows()).toEqual(["01排产计划"])
  expect(host.querySelector('[aria-label^="拖动排序"]')).toBeNull()
})
