import { describe, expect, it } from "vitest"
import { getAdminNavigationMenus, getAuthorizedPageMenus } from "@/lib/menu-config"
import type { User } from "@/types/user"
import { currentWorkPage, defaultFolders, insertPage, restorePreferences, workHref, workPages } from "./workFolders"

const user: User = {
  id: "test", name: "测试", role: "user", status: "active", auth_source: "local",
  grant_version: 1, module_codes: [], page_permission_rollouts: {},
  page_permissions: [{
    page_key: "equipment:inspection", module_code: "equipment", permissions: ["access", "query"],
    source: "user", sensitive_actions: [], data_scope: { scope_type: "not_applicable" },
  }],
}
const all = workPages(getAdminNavigationMenus(), { ...user, role: "admin" })
const allowed = workPages(getAuthorizedPageMenus([], user.page_permissions), user)

describe("personal work folders", () => {
  it("starts empty regardless of available pages and skips disabled entries", () => {
    for (const pages of [all, allowed, new Map<string, never>()]) {
      expect(restorePreferences(null, pages).folders).toEqual([{ title: "我的工作夹", items: [] }])
    }
    expect(all.has("rd:reports")).toBe(false)
    expect(all.has("production:plan")).toBe(false)
    expect(all.has("quality:inspection")).toBe(false)
    expect(allowed.has("equipment:inspection")).toBe(true)
    expect(allowed.has("equipment:assets")).toBe(false)
  })

  it("replaces only unchanged legacy presets and preserves history and custom folders", () => {
    const preset = { title: "生产值班", items: ["equipment:inspection"] }
    const saved = { folders: [preset], recent: preset.items, visible: true }
    expect(restorePreferences(JSON.stringify(saved), allowed)).toEqual({
      ...defaultFolders(), visible: true, recent: preset.items,
    })
    for (const custom of [
      { ...saved, version: 2 },
      { ...saved, folders: [{ ...preset, title: "值班" }] },
      { ...saved, folders: [{ ...preset, items: [] }] },
    ]) {
      expect(restorePreferences(JSON.stringify(custom), allowed).folders).toEqual(custom.folders)
    }
  })

  it("honors the dashboard alias for the summary and excludes the dashboard for detail-only access", () => {
    const grants: User["page_permissions"] = (user.page_permissions ?? []).map(grant => ({
      ...grant, page_key: "warehouse:materials:raw-summary", module_code: "warehouse",
    }))
    const pages = workPages(getAuthorizedPageMenus([], grants), { ...user, page_permissions: grants })
    expect(pages.has("warehouse:materials:raw-summary")).toBe(true)
    expect(pages.has("warehouse:materials")).toBe(true)
    const detail = grants.map(g => ({ ...g, page_key: "warehouse:materials:raw-detail" }))
    const restricted = workPages(getAuthorizedPageMenus([], detail), { ...user, page_permissions: detail })
    expect(restricted.has("warehouse:materials:raw-detail")).toBe(true)
    expect(restricted.has("warehouse:materials")).toBe(false)
  })

  it("discards revoked, repeated and forged destinations including last page and history", () => {
    const items = ["production:overview", "equipment:inspection", "equipment:inspection", "https://invalid.test"]
    const saved = JSON.stringify({
      active: -1, visible: true, recent: items,
      folders: [{ title: "  交接  ", items, last: items[0] }, { title: "交接", items }, null],
    })
    expect(restorePreferences(saved, allowed)).toEqual({
      active: 0, visible: true, recent: ["equipment:inspection"],
      folders: [{ title: "交接", items: ["equipment:inspection"] }],
    })
    for (const raw of [null, "{", "[]", '{"folders":[null]}']) {
      expect(restorePreferences(raw, allowed)).toEqual(defaultFolders())
    }
  })

  it("matches query-specific entries and only carries declared parameters", () => {
    const search = new URLSearchParams("module=inspection&workshop=101&filter=private")
    const page = currentWorkPage(all, "/equipment", search)
    expect(page?.id).toBe("equipment:inspection")
    if (!page) throw new Error("Missing inspection entry")
    expect(workHref(page, search)).toBe("/equipment?module=inspection&workshop=101")
    expect(currentWorkPage(all, "/production/batches/workshop/103/lovastatin", new URLSearchParams("product=MV"))?.item.statinProduct).toBe("MV")
  })

  it("moves existing pages without duplication, including drops on the folder cover", () => {
    const initial = ["a", "b", "c"]
    expect(insertPage(initial, "a", 3)).toEqual(["b", "c", "a"])
    expect(insertPage(initial, "c", 0)).toEqual(["c", "a", "b"])
    expect(insertPage(initial, "b", 2)).toEqual(initial)
    expect(insertPage(initial, "d", 1)).toEqual(["a", "d", "b", "c"])
    expect(initial).toEqual(["a", "b", "c"])
  })
})
