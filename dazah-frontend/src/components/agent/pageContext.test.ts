/* @vitest-environment happy-dom */

import { afterEach, describe, expect, it } from "vitest"
import { registerAgentChart } from "@/lib/agent-chart-data"
import { buildAgentPageHint } from "./pageContext"

describe("agent page hints", () => {
  afterEach(() => document.body.replaceChildren())

  it("keeps the current route and supported query hints without identity or credentials", () => {
    expect(buildAgentPageHint({ pathname: "/production/batches", search: "?keyword=API&status=open&token=private&user_id=spoof#ignored" }))
      .toEqual({ route_path: "/production/batches", filters: { keyword: "API", status: "open" } })
  })

  it("drops oversized values and unrelated query parameters", () => {
    expect(buildAgentPageHint({ pathname: "/quality", search: `?keyword=${"a".repeat(201)}&return_to=/settings&page=2` }))
      .toEqual({ route_path: "/quality", filters: { page: "2" } })
  })

  it("captures visible business data while leaving operations and form drafts on the page", () => {
    document.body.innerHTML = `
      <nav>全局菜单</nav>
      <main data-agent-page="/production/batches">
        <h1>生产批次</h1>
        <button aria-pressed="true">进行中</button>
        <button aria-label="导出批次" disabled></button>
        <button>新增批次</button>
        <table><thead><tr><th>批号</th><th>状态</th></tr></thead>
          <tbody><tr><td><a href="/batches/B-01?token=private">B-01<span aria-hidden="true">隐藏的辅助内容</span><span class="sr-only">屏幕阅读器备注</span></a></td><td>待审核</td></tr>
          <tr><td><a href="/batches/B-01">B-01</a></td><td>已复核</td></tr></tbody></table>
        <div hidden><button>隐藏操作</button><p>隐藏记录</p></div>
        <div style="display: none">其他标签的数据</div>
        <div aria-hidden="true">其他展开区域的数据</div>
        <details><summary>更多详情</summary><p>未展开详情</p></details>
        <p>app_secret | synthetic</p>
        <p data-agent-private>手动排除的字段</p>
        <form><p>未提交的草稿</p><input value="未提交内容"><button>保存</button></form>
        <dl><dt>密码</dt><dd>synthetic-sensitive-value</dd></dl>
        <table><tr><th>API Key</th></tr><tr><td>另一个敏感值</td></tr></table>
      </main>
      <aside>助手对话内容</aside>`
    const result = buildAgentPageHint(
      { pathname: "/production/batches", search: "?page=2" }, document.querySelector("main"),
    )

    expect(result).toEqual({
      route_path: "/production/batches", filters: { page: "2" },
      snapshot: {
        text: "生产批次\n批号 | 状态\nB-01 | 待审核\nB-01 | 已复核",
        truncated: false,
      },
    })
  })

  it("reads newly populated interactive records without leaking private fields or actions", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/reports"
    document.body.append(main)
    const capture = () => buildAgentPageHint({ pathname: "/reports", search: "" }, main).snapshot
    expect(capture()).toBeUndefined()
    main.innerHTML = `<button data-agent-record><span>用量</span><span>0</span><span hidden>旧数据</span>
      <span data-agent-private>内部</span><span>当月</span></button>
      <button>提交</button><button data-agent-record><span>密码</span><span>私密</span></button>`
    expect(capture()?.text).toBe("用量 | 0 | 当月")
    main.querySelectorAll("span")[1].textContent = "18.5"
    expect(capture()?.text).toBe("用量 | 18.5 | 当月")
  })

  it("does not spend the page budget traversing excluded drafts", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/reports"
    main.innerHTML = `<form><span>草稿</span></form><p>库存 18</p>`
    main.querySelector("form")!.append(...Array.from({ length: 15000 }, () => document.createTextNode("x")))
    document.body.append(main)
    expect(buildAgentPageHint({ pathname: "/reports", search: "" }, main).snapshot)
      .toEqual({ text: "库存 18", truncated: false })
  })

  it("keeps other records when a chart fails during refresh", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/reports"
    main.innerHTML = "<div></div><p>已入库 16</p>"
    document.body.append(main)
    registerAgentChart({
      getDom: () => main.querySelector("div")!,
      isDisposed: () => false,
      getOption: () => { throw new Error("disposed") },
    })
    expect(buildAgentPageHint({ pathname: "/reports", search: "" }, main).snapshot)
      .toEqual({ text: "已入库 16", truncated: true })
  })

  it("bounds captured content and skips a stale or management page root", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/production/batches"
    main.innerHTML = `<p>${"数据".repeat(2000)}</p><p>剩余可显示数据</p>`
    document.body.append(main)

    const result = buildAgentPageHint({ pathname: main.dataset.agentPage, search: "" }, main)
    expect(result.snapshot).toMatchObject({ text: "剩余可显示数据", truncated: true })
    expect(buildAgentPageHint({ pathname: "/quality", search: "" }, main).snapshot).toBeUndefined()
    main.dataset.agentPage = "/hr/settings/feishu"
    expect(buildAgentPageHint({ pathname: main.dataset.agentPage, search: "" }, main).snapshot).toBeUndefined()
  })

  it("captures live chart series, units and visible ranges without reading hidden charts", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/energy/reports"
    const live = document.createElement("div")
    const hidden = document.createElement("div")
    hidden.hidden = true
    const loading = document.createElement("div")
    loading.setAttribute("data-agent-chart-loading", "true")
    main.append(live, hidden, loading)
    document.body.append(main)
    let zoomStart = 1
    registerAgentChart({
      getDom: () => live,
      isDisposed: () => false,
      getOption: () => ({
        title: [{ text: "蒸汽趋势" }],
        legend: [{ selected: { "不可见系列": false } }],
        xAxis: [{ type: "category", data: ["周一", "周二", "周三"] }],
        yAxis: [{ name: "t" }],
        dataZoom: [{ xAxisIndex: [0], startValue: zoomStart, endValue: 2 }],
        series: [
          { name: "蒸汽", data: [42, 0, null] },
          { name: "不可见系列", data: [90, 91, 92] },
          { name: "密码", data: [98, 99, 100] },
        ],
      }),
    })
    for (const node of [hidden, loading]) registerAgentChart({
      getDom: () => node,
      isDisposed: () => false,
      getOption: () => ({ series: [{ name: "不可见图表", data: [200] }] }),
    })

    const capture = () => buildAgentPageHint({ pathname: "/energy/reports", search: "" }, main).snapshot
    expect(capture()?.charts).toEqual([
      { title: "蒸汽趋势", data: "蒸汽（t）：周二=0、周三=缺失", truncated: false },
    ])
    zoomStart = 0
    expect(capture()?.charts?.[0].data).toContain("周一=42")
  })

  it("retains named values from a pie chart and marks a long series as partial", () => {
    const main = document.createElement("main")
    main.dataset.agentPage = "/energy"
    const pie = document.createElement("div")
    const long = document.createElement("div")
    main.append(pie, long)
    document.body.append(main)
    registerAgentChart({
      getDom: () => pie,
      isDisposed: () => false,
      getOption: () => ({
        legend: [{ selected: { "未选来源": false } }],
        series: [{ name: "来源构成", data: [{ name: "外供", value: 7 }, { name: "未选来源", value: 8 }] }],
      }),
    })
    registerAgentChart({
      getDom: () => long,
      isDisposed: () => false,
      getOption: () => ({ series: [{ name: "日用量", data: Array.from({ length: 45 }, (_, index) => index) }] }),
    })
    const charts = buildAgentPageHint({ pathname: "/energy", search: "" }, main).snapshot?.charts
    expect(charts?.[0]).toEqual({ title: "来源构成", data: "来源构成：外供=7", truncated: false })
    expect(charts?.[1]).toMatchObject({ title: "日用量", truncated: true })
    expect(charts?.[1].data).not.toContain("45=")
  })
})
