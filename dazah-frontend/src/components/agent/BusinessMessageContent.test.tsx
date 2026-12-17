import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { describe, expect, it } from "vitest"

import { BusinessMessageContent } from "./BusinessMessageContent"
import { useAuthStore } from "@/stores/auth"

describe("assistant message presentation", () => {
  it("hides legacy task and evidence details while preserving the answer", () => {
    const content = [
      "能力介绍 query_access_scope：已完成",
      "任务：查询当前用户可访问的平台模块、工具与权限范围",
      "我可以帮助你查询库存和处理业务草稿。",
      "来源：实时授权目录；时间：2026-10-12T01:50:29+00:00；证据：",
      "665e7debf64248e9aace7cfbc643c4fc",
      '查询条件：{"query":"当前用户可以查询哪些模块","limit":50}',
      "任务需要你确认后才会执行。",
    ].join("\n\n")
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content }))
    expect(html).toContain("我可以帮助你查询库存和处理业务草稿。")
    expect(html).toContain("任务需要你确认后才会执行。")
    for (const detail of ["能力介绍", "query_access_scope", "任务：", "来源：", "查询条件：", "665e7debf", "2026-10-12"]) {
      expect(html).not.toContain(detail)
    }
  })

  it("does not render evidence metadata as a data basis section", () => {
    const metadata = { evidence: {
      sources: [{ operation: "agent.get_my_access_scope", params: { limit: 50 }, ok: true }],
      queried_at: "2026-10-12T01:51:10Z", scope: ["warehouse"], truncated: true,
    } }
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content: "可查询仓储记录。", metadata }))
    expect(html).toContain("可查询仓储记录。")
    for (const detail of ["数据依据", "agent.get_my_access_scope", "查询时间", "请求模块范围", "agent-evidence"]) {
      expect(html).not.toContain(detail)
    }
    expect(metadata.evidence.sources).toHaveLength(1)
  })

  it("only links a permitted internal business page from a runtime receipt", () => {
    const show = (path: string, source = "runtime") => renderToStaticMarkup(createElement(BusinessMessageContent, {
      content: "已处理", metadata: { source, business: { page_path: path, record_id: "B-01" } },
    }))
    const path = "/purchasing/request/raw-auxiliary"
    const current = useAuthStore.getState().user
    try {
      useAuthStore.getState().setUser(null)
      expect(show(path)).not.toContain("打开业务页面")
      useAuthStore.getState().setUser({ id: "viewer", name: "测试", role: "admin" })
      expect(show("//example.invalid")).not.toContain("打开业务页面")
      expect(show("/api/v1/agent/sessions")).not.toContain("打开业务页面")
      expect(show(path, "model")).not.toContain("打开业务页面")
      expect(show(path)).toContain("打开业务页面")
    } finally {
      useAuthStore.getState().setUser(current)
    }
  })

  it("only offers comparable measures for charting", () => {
    const render = (column: string, value: string) => renderToStaticMarkup(createElement(BusinessMessageContent, {
      content: `| 车间 | ${column} |\n|---|---|\n| 甲 | 14 |\n| 乙 | ${value} |`,
    }))
    expect(render("数量", "25")).toContain("图表")
    expect(render("编号", "25")).not.toContain("图表")
    expect(render("数量", "25%")).not.toContain("图表")
    expect(render("数量", "待查")).not.toContain("图表")
  })

  it("keeps business tables and confirmation warnings", () => {
    const content = "| 产品 | 数量 |\n| --- | --- |\n| 物料A | 12 |\n\n待确认，尚未执行。"
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content }))
    expect(html).toContain("物料A")
    expect(html).toContain("12")
    expect(html).toContain("待确认，尚未执行。")
  })

  it.each([false, true])("renders Chinese Markdown emphasis and nested lists (streaming: %s)", (streaming) => {
    const content = [
      "- **月累计：** 17,025,360",
      "- **月末明显异常偏低：**10月29日显示为0。",
      "  1. **峰值：**640,200",
      "",
      "**趋势判断：**整体维持在59万—64万/日。",
    ].join("\n")
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content, streaming }))

    expect(html).toContain("<li><strong>月累计：</strong> 17,025,360</li>")
    expect(html).toContain("<li><strong>月末明显异常偏低：</strong>10月29日显示为0。")
    expect(html).toContain("<li><strong>峰值：</strong>640,200</li>")
    expect(html).toContain("<p><strong>趋势判断：</strong>整体维持在59万—64万/日。</p>")
  })

  it("preserves literal Markdown in code and renders emphasized details in business cards", () => {
    const content = [
      "行内代码 `**峰值：**640,200` 和转义的 \\*\\*峰值：\\*\\*640,200。",
      "",
      "```text",
      "**峰值：**640,200",
      "```",
      "",
      "| 项目 | 内容 |",
      "| --- | --- |",
      "| 状态 | **完成：**本月记录已汇总 |",
      "| 明细 | **峰值：**640,200；日期为10月7日 |",
    ].join("\n")
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content }))

    expect(html).toContain("<code>**峰值：**640,200</code> 和转义的 **峰值：**640,200。")
    expect(html).toContain('<pre><code class="language-text">**峰值：**640,200\n</code></pre>')
    expect(html).toContain("<strong>完成：</strong>本月记录已汇总")
    expect(html).toContain("<p><strong>峰值：</strong>640,200；日期为10月7日</p>")
  })

  it("keeps image descriptions as text without requesting remote media from agent replies", () => {
    const content = [
      "![报表缩略图](https://media.example.invalid/report.png)",
      "",
      "| 项目 | 说明 |",
      "| --- | --- |",
      "| 图表 | ![趋势示意](https://media.example.invalid/trend.png) |",
    ].join("\n")
    const html = renderToStaticMarkup(createElement(BusinessMessageContent, { content }))
    expect(html).toContain("报表缩略图")
    expect(html).toContain("趋势示意")
    expect(html).not.toContain("media.example.invalid")
    expect(html).not.toContain("<img")
  })
})
