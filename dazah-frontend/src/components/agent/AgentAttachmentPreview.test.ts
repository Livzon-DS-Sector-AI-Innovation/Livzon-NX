import { describe, expect, it } from "vitest"
import { utils, write } from "xlsx"
import { previewText } from "./AgentAttachmentPreview"

function file(filename: string, data: Buffer) {
  return { filename, size: data.length, content_type: "application/octet-stream", data_base64: data.toString("base64") }
}

describe("local agent attachment preview", () => {
  it("only reads the first worksheet and limits the rows and columns", async () => {
    const workbook = utils.book_new()
    const rows = Array.from({ length: 80 }, (_, i) => Array.from({ length: 25 }, (_, j) => "行" + i + "列" + j))
    utils.book_append_sheet(workbook, utils.aoa_to_sheet(rows), "产量")
    utils.book_append_sheet(workbook, utils.aoa_to_sheet([["不展示的工作表"]]), "备注")
    const text = await previewText(file("报表.xlsx", write(workbook, { type: "buffer", bookType: "xlsx" })))
    expect(text).toContain("行59列19")
    expect(text).not.toMatch(/行60列|列20|不展示的工作表/)
  })

  it("preserves literal text without evaluating markup", async () => {
    expect(await previewText(file("说明.md", Buffer.from("<b>内容</b>")))).toBe("<b>内容</b>")
  })
})
