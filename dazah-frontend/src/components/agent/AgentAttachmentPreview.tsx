import { useEffect, useMemo, useState } from "react"
import { Modal, Spin } from "antd"
import { FeishuPdfPreview } from "@/components/shared/FeishuPdfPreview"
import type { AgentAttachmentInput } from "@/lib/api/agent"

const maxChars = 24000
const maxRows = 60
const maxCols = 20

function bytes(data: string) {
  return Uint8Array.from(atob(data), char => char.charCodeAt(0))
}

export async function previewText(file: AgentAttachmentInput) {
  const name = file.filename.toLowerCase()
  if (name.endsWith(".xlsx")) {
    const xlsx = await import("xlsx")
    const book = xlsx.read(bytes(file.data_base64), { type: "array", sheetRows: maxRows, sheets: 0, cellHTML: false })
    const title = book.SheetNames[0]
    const sheet = book.Sheets[title]
    if (!sheet?.["!ref"]) throw new Error("空白工作表")
    const range = xlsx.utils.decode_range(sheet["!ref"])
    range.e.c = Math.min(range.e.c, range.s.c + maxCols - 1)
    range.e.r = Math.min(range.e.r, range.s.r + maxRows - 1)
    const rows = xlsx.utils.sheet_to_json<string[]>(sheet, { header: 1, raw: false, range })
    return "首张工作表 · " + title + "（最多 60 行、20 列）\n\n" + rows.map(row => row.join("\t")).join("\n")
  }
  if (name.endsWith(".docx")) {
    const { extractRawText } = await import("mammoth")
    return (await extractRawText({ arrayBuffer: bytes(file.data_base64).buffer })).value
  }
  // Decode only the beginning of large text files. Never render markup from an upload.
  return new TextDecoder().decode(bytes(file.data_base64.slice(0, (maxChars + 1) * 4)))
}

function DocumentContent({ file }: { file: AgentAttachmentInput }) {
  const [text, setText] = useState<string>()
  useEffect(() => {
    let active = true
    void previewText(file).then(value => {
      if (active) setText(value.length > maxChars ? value.slice(0, maxChars) + "\n…（仅展示部分内容）" : value)
    }).catch(() => { if (active) setText("无法预览此文件，请检查格式或在本地打开。") })
    return () => { active = false }
  }, [file])
  if (text === undefined) return <Spin aria-label="正在加载预览" />
  return <pre>{text || "没有可预览的文字"}</pre>
}

export function AgentAttachmentPreview({ file, close }: { file: AgentAttachmentInput; close: () => void }) {
  const [failed, setFailed] = useState(false)
  const pdf = useMemo(() => file.content_type === "application/pdf"
    ? new Blob([bytes(file.data_base64)], { type: file.content_type }) : undefined, [file])
  return <Modal open title={"附件预览 · " + file.filename} width={760} footer={null} onCancel={close}>
    <div className="agent-local-preview">
      {file.content_type.startsWith("image/") ? failed ? <p>无法预览此图片，请检查图片格式。</p> :
        // eslint-disable-next-line @next/next/no-img-element -- Local draft image, never sent to an image optimizer.
        <img src={"data:" + file.content_type + ";base64," + file.data_base64} alt={file.filename} onError={() => setFailed(true)} />
        : pdf ? <FeishuPdfPreview src={pdf} fileName={file.filename} />
          : <DocumentContent file={file} />}
    </div>
  </Modal>
}
