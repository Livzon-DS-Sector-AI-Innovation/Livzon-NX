import {
  canManageProcurementImports, expandEquipmentPagePermissions, getPageKeyByPath,
  type ModuleMenu, type SubMenuItem,
} from "@/lib/menu-config"
import type { User } from "@/types/user"

export type WorkPage = {
  id: string
  module: string
  group: string
  section: string
  item: SubMenuItem
}
export type Folder = { title: string; items: string[]; last?: string }
export type Preferences = { folders: Folder[]; active: number; visible: boolean; recent: string[] }

export function workPages(modules: ModuleMenu[], user: User) {
  const pages = new Map<string, WorkPage>()
  const grants = expandEquipmentPagePermissions(user.page_permissions)
  const allowed = new Set(grants.filter(g => g.permissions?.includes("access")).map(g => g.page_key))
  const admin = user.role === "admin"
  for (const mod of modules) {
    function visit(items: SubMenuItem[], parent: string, section: string) {
      for (const item of items) {
        if (item.disabled || (item.adminOnly && !admin &&
          !(item.path === "/purchasing/settings" && canManageProcurementImports(grants)))) continue
        const id = parent + ":" + item.key
        // A parent can be present solely because one child is authorized.
        const expandOnly = !section && item.children?.length && !item.dashboard &&
          ["registration", "quality", "hr", "warehouse"].includes(mod.key)
        if (!expandOnly && /^\/(?!\/)/.test(item.path)) {
          const key = !admin && (getPageKeyByPath(item.path, grants) || getPageKeyByPath(item.path.split("?")[0], grants))
          if (admin || (key && allowed.has(key)) || item.anyOfPageKeys?.some(k => allowed.has(k))) {
            pages.set(id, { id, module: mod.key, group: mod.label, section, item })
          }
        }
        if (item.children) visit(item.children, id, [section, item.label].filter(Boolean).join(" / "))
      }
    }
    visit(mod.children, mod.key, "")
  }
  return pages
}

export function currentWorkPage(pages: Map<string, WorkPage>, path: string, search: URLSearchParams) {
  let match: WorkPage | undefined
  for (const page of pages.values()) {
    const [base, params] = page.item.path.split("?")
    if (base !== path && !page.item.activePaths?.includes(path)) continue
    if (params && !Array.from(new URLSearchParams(params)).every(([k, v]) => search.get(k) === v)) continue
    if (!match || params) match = page
  }
  return match
}

export function workHref(page: WorkPage, search: URLSearchParams) {
  const [base, params] = page.item.path.split("?")
  const query = new URLSearchParams(params)
  for (const key of page.item.carryQuery ?? []) {
    const value = search.get(key)
    if (value && !query.has(key)) query.set(key, value)
  }
  return query.size ? base + "?" + query : base
}

export function defaultFolders(): Preferences {
  return { folders: [{ title: "我的工作夹", items: [] }], active: 0, visible: false, recent: [] }
}

// v1 persisted the presets even when the user never edited a folder.
function matchesLegacyDefaults(folders: unknown[], pages: Map<string, WorkPage>) {
  const presets = [
    ["生产值班", "production:overview", "production:plan:scheduling", "equipment:inspection", "production:daily-report"],
    ["质量复核", "quality:inspection:inspection-solid", "production:plan:scheduling", "quality:deviations", "quality:deviations:deviation-records"],
    ["仓储交接", "warehouse:materials:raw-summary", "purchasing:order", "warehouse:materials:inbound-ledger", "warehouse:materials:raw-ledger"],
  ]
  const legacy = presets.map(([title, ...ids]) => ({ title, items: ids.filter(id => pages.has(id)) }))
    .filter(folder => folder.items.length)
  return legacy.length > 0 && legacy.length === folders.length && legacy.every(({ title, items }, i) => {
    const folder = folders[i]
    if (!folder || typeof folder !== "object" || !("title" in folder) || folder.title !== title ||
      !("items" in folder) || !Array.isArray(folder.items)) return false
    const ids = folder.items
    return ids.length === items.length && items.every((id, j) => ids[j] === id)
  })
}

export function restorePreferences(raw: string | null, pages: Map<string, WorkPage>): Preferences {
  const clean = (items: unknown) => Array.isArray(items)
    ? [...new Set(items.filter((id): id is string => typeof id === "string" && pages.has(id)))] : []
  try {
    const saved: unknown = raw && JSON.parse(raw)
    if (!saved || typeof saved !== "object" || !("folders" in saved) || !Array.isArray(saved.folders)) return defaultFolders()
    const source = !("version" in saved) && matchesLegacyDefaults(saved.folders, pages)
      ? defaultFolders().folders : saved.folders
    const folders: Folder[] = []
    for (const f of source) {
      if (typeof f?.title !== "string" || !Array.isArray(f.items)) continue
      const title = f.title.trim().slice(0, 14)
      if (!title || folders.some(folder => folder.title === title)) continue
      const items = clean(f.items)
      folders.push({ title, items, last: items.includes(f.last) ? f.last : undefined })
    }
    if (folders.length) return {
      folders,
      active: "active" in saved && typeof saved.active === "number" && Number.isInteger(saved.active) && folders[saved.active] ? saved.active : 0,
      recent: clean("recent" in saved && saved.recent).slice(0, 20),
      visible: "visible" in saved && saved.visible === true,
    }
  } catch { /* Ignore malformed browser preferences. */ }
  return defaultFolders()
}

// The insertion slot belongs to the original list, before removing a dragged row.
export function insertPage(items: string[], id: string, slot: number) {
  const from = items.indexOf(id)
  const next = items.filter(item => item !== id)
  next.splice(Math.max(0, slot - Number(from >= 0 && from < slot)), 0, id)
  return next
}
