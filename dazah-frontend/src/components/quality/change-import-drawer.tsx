"use client"

import { getUserErrorMessage } from '@/lib/user-error'
import PlatformNotice from '@/components/shared/PlatformNotice'

import { useEffect, useRef, useState } from "react"
import { Checkbox } from "antd"
import { confirmLegacyChangeImport as confirmChangeImport, previewLegacyChangeImport as previewChangeImport } from "@/actions/quality-import"
import { unwrapServerActionResult } from "@/lib/server-action-result"

interface ChangeImportDrawerProps {
  isOpen: boolean
  onClose: () => void
  onSuccess: () => void
}

const changeHeaders = [
  "序号",
  "变更控制号",
  "变更申请部门",
  "变更对象",
  "变更内容",
  "变更等级",
  "变更申请日期",
  "变更计划批准日期",
  "变更正式执行日期",
  "变更关闭日期",
]

export function ChangeImportDrawer({ isOpen, onClose, onSuccess }: ChangeImportDrawerProps) {
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<any>(null)
  const [previewing, setPreviewing] = useState(false)
  const [importing, setImporting] = useState(false)
  const [errorMsg, setErrorMsg] = useState("")
  const [successMsg, setSuccessMsg] = useState("")
  const [skipDuplicates, setSkipDuplicates] = useState(true)
  const [updateExisting, setUpdateExisting] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  function resetState() {
    setFile(null)
    setPreview(null)
    setPreviewing(false)
    setImporting(false)
    setErrorMsg("")
    setSuccessMsg("")
    setSkipDuplicates(true)
    setUpdateExisting(false)
    if (fileInputRef.current) fileInputRef.current.value = ""
  }

  function handleClose() {
    resetState()
    onClose()
  }

  useEffect(() => {
    if (!isOpen) {
      resetState()
    }
  }, [isOpen])

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const selected = e.target.files?.[0]
    if (!selected) return
    if (!selected.name.endsWith(".docx")) {
      setErrorMsg("请上传 Word 文件（.docx）")
      return
    }
    setErrorMsg("")
    setFile(selected)
    setPreview(null)
  }

  async function handlePreview() {
    if (!file) {
      setErrorMsg("请先选择文件")
      return
    }
    setPreviewing(true)
    setErrorMsg("")
    try {
      const formData = new FormData()
      formData.append("file", file)
      setPreview(unwrapServerActionResult(await previewChangeImport(formData)))
    } catch (err) {
      setErrorMsg(getUserErrorMessage((err instanceof Error ? err.message : '') || "预览失败", "预览失败"))
    } finally {
      setPreviewing(false)
    }
  }

  async function handleConfirm() {
    if (!file) {
      setErrorMsg("请先选择文件")
      return
    }
    setImporting(true)
    setErrorMsg("")
    try {
      const formData = new FormData()
      formData.append("file", file)
      const d = unwrapServerActionResult(await confirmChangeImport(formData, {
        skipDuplicates,
        updateExisting,
      }))
      let msg = `导入完成：${d.success_count} 条成功`
      if (d.update_count > 0) msg += `，${d.update_count} 条已更新`
      if (d.skip_count > 0) msg += `，${d.skip_count} 条跳过`
      if (d.error_count > 0) msg += `，${d.error_count} 条失败`
      setSuccessMsg(msg)
      setTimeout(() => {
        handleClose()
        onSuccess()
      }, 1500)
    } catch (err) {
      setErrorMsg(getUserErrorMessage((err instanceof Error ? err.message : '') || "导入失败", "导入失败"))
    } finally {
      setImporting(false)
    }
  }

  async function handleDownloadTemplate() {
    setErrorMsg("")
    try {
      const res = await fetch("/api/v1/quality/changes/export")
      if (!res.ok) throw new Error("下载模板失败")
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = "变更管理台账_模板.docx"
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setErrorMsg(getUserErrorMessage((err instanceof Error ? err.message : '') || "下载模板失败", "下载模板失败"))
    }
  }

  if (!isOpen) {
    return null
  }

  return (
    <>
      <div className="fixed inset-0 bg-black/30 z-40" onClick={handleClose} />
      <div className="fixed top-0 right-0 h-full w-[480px] bg-white shadow-2xl z-50 transform transition-transform duration-300 translate-x-0">
        <div className="flex flex-col h-full">
          <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200">
            <h2 className="text-lg font-semibold text-gray-900">导入变更数据</h2>
            <button onClick={handleClose} className="text-gray-400 hover:text-gray-600 text-xl leading-none">&times;</button>
          </div>

          <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
            <PlatformNotice type="info" title="导入前请核对文档表头与模板" description={<><div className="text-sm font-medium text-[var(--color-charcoal)] mb-2">Word 文档表头字段</div><div className="text-xs text-[var(--color-info)] mb-3">{changeHeaders.join("、")}</div></>} action={<><button onClick={handleDownloadTemplate} className="text-xs text-[var(--color-info)] underline hover:text-[var(--color-ink)]">
                下载导入模板（从系统导出）
              </button></>} />

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">选择文件</label>
              <div className="border-2 border-dashed border-gray-300 rounded-lg p-6 text-center hover:border-blue-400 transition-colors">
                <input ref={fileInputRef} type="file" accept=".docx" onChange={handleFileChange} className="hidden" id="change-file-input" />
                <label htmlFor="change-file-input" className="cursor-pointer">
                  <div className="text-3xl mb-2">📄</div>
                  <div className="text-sm text-gray-600">{file ? file.name : "点击选择 Word 文件 (.docx)"}</div>
                </label>
              </div>
            </div>

            <Checkbox checked={skipDuplicates} onChange={(e) => setSkipDuplicates(e.target.checked)}>
              跳过重复记录（按变更控制号去重）
            </Checkbox>
            <Checkbox checked={updateExisting} onChange={(e) => setUpdateExisting(e.target.checked)}>
              重复时更新已有记录
            </Checkbox>

            {errorMsg && <PlatformNotice type="error" title={<>{errorMsg}</>} />}
            {successMsg && <PlatformNotice type="success" title={<>{successMsg}</>} />}

            {preview && (
              <div className="space-y-3">
                <h3 className="text-sm font-semibold text-gray-900">导入预览</h3>
                <div className="bg-gray-50 rounded-lg p-4 space-y-2 text-sm">
                  <div className="flex justify-between"><span className="text-gray-500">总行数</span><span className="font-medium">{preview.total_rows}</span></div>
                  <div className="flex justify-between"><span className="text-gray-500">可导入</span><span className="font-bold text-[var(--color-success)]">{preview.valid_rows}</span></div>
                  {preview.error_rows?.length > 0 && (
                    <div className="flex justify-between"><span className="text-gray-500">错误/重复行</span><span className="font-bold text-red-600">{preview.error_rows.length}</span></div>
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="px-6 py-4 border-t border-gray-200 flex gap-3">
            <button onClick={handleClose} className="px-4 py-2 border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 text-sm font-medium" disabled={importing}>取消</button>
            <button onClick={handlePreview} disabled={!file || previewing || importing} className="flex-1 px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 text-sm font-medium disabled:opacity-50">
              {previewing ? "预览中..." : "预览数据"}
            </button>
            {preview && (
              <button onClick={handleConfirm} disabled={importing} className="flex-1 px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 text-sm font-medium disabled:opacity-50">
                {importing ? "导入中..." : "确认导入"}
              </button>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
