import { describe, expect, it } from "vitest"
import { getAdminNavigationMenus, moduleMenus, type ModuleMenu } from "@/lib/menu-config"
import { getNavigationHierarchy } from "./navigationHierarchy"

const moduleMenu: ModuleMenu = {
  key: "quality", moduleCode: "quality", label: "质量管理", icon: "quality", path: "/quality",
  children: [
    { key: "home", label: "模块首页", path: "/quality" },
    { key: "records", label: "记录管理", path: "", children: [
      { key: "ledger", label: "偏差台账", path: "/quality/deviations" },
    ] },
  ],
}

describe("getNavigationHierarchy", () => {
  it('uses the selected 103 product in the breadcrumb and keeps batch links under their product', () => {
    const production = getAdminNavigationMenus().find(item => item.key === 'production')!
    const workshop = '/production/batches/workshop/103/lovastatin'
    expect(getNavigationHierarchy(production, workshop).levels.at(-1)?.label).toBe('洛伐他汀')
    expect(getNavigationHierarchy(production, workshop, 'MV').levels.at(-1)?.label).toBe('美伐他汀')
    expect(getNavigationHierarchy(production, '/production/batches/data/mevastatin').levels.at(-1)?.label).toBe('美伐他汀')
  })

  it('keeps the legacy energy entry route inside the ledger breadcrumb', () => {
    const energy = moduleMenus.find(item => item.key === 'energy')!
    expect(getNavigationHierarchy(energy, '/energy/reports').levels.map(level => level.label)).toEqual(['能源管理', '能源报表'])
  })
  it('treats the equipment console root as the module home without an extra level', () => {
    const equipment = moduleMenus.find(item => item.key === 'equipment')!
    const result = getNavigationHierarchy(equipment, '/equipment')
    // 工作台没有独立首页：模块入口落到菜单首个功能模块（检修汇总），不多出一层面包屑
    expect(result.modulePath).toBe('/equipment?module=summary')
    expect(result.levels.map(level => level.label)).toEqual(['设备管理'])
  })
  it('falls back to the next equipment entry when the summary entry is not visible', () => {
    const equipment = moduleMenus.find(item => item.key === 'equipment')!
    const restricted = { ...equipment, children: equipment.children.filter(item => item.key !== 'summary') }
    expect(getNavigationHierarchy(restricted, '/equipment').modulePath).toBe('/equipment?module=inspection')
  })
  it("builds clickable ancestors and menu choices for a detail route", () => {
    const result = getNavigationHierarchy(moduleMenu, "/quality/deviations/123")
    expect(result.levels.map((level) => level.label)).toEqual(["质量管理", "记录管理", "偏差台账", "详情"])
    expect(result.levels[0].path).toBe("/quality")
    expect(result.levels[1].options).toEqual([{ label: "偏差台账", path: "/quality/deviations" }])
    expect(result.levels[2].path).toBe("/quality/deviations")
    expect(result.modulePath).toBe("/quality")
  })

  it("links a menu page to the module entry", () => {
    const result = getNavigationHierarchy(moduleMenu, "/quality/deviations")
    expect(result.levels[0].path).toBe("/quality")
  })

  it("uses the first visible page when the module landing page is unavailable", () => {
    const restricted = { ...moduleMenu, children: [moduleMenu.children[1]] }
    const result = getNavigationHierarchy(restricted, "/quality/deviations/123")
    expect(result.modulePath).toBe("/quality/deviations")
    expect(result.levels[0].path).toBe("/quality/deviations")
    expect(result.levels[1].options).toEqual([{ label: "偏差台账", path: "/quality/deviations" }])
  })
})
