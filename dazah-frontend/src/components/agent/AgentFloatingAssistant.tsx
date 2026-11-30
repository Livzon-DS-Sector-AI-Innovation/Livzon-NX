"use client"

import { getUserErrorMessage } from '@/lib/user-error'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react"
import { cancelAgentRun } from "@/actions/agent-runtime"
import { AgentRunCenter } from "./AgentRunCenter"
import {
  ArrowDownOutlined,
  ArrowLeftOutlined,
  CheckOutlined,
  CloseOutlined,
  CopyOutlined,
  FileExcelOutlined,
  FileImageOutlined,
  FileMarkdownOutlined,
  FilePdfOutlined,
  FileTextOutlined,
  FileWordOutlined,
  FullscreenExitOutlined,
  FullscreenOutlined,
  HistoryOutlined,
  LoadingOutlined,
  MinusOutlined,
  PaperClipOutlined,
  PlusOutlined,
  SendOutlined,
  StopOutlined,
} from "@ant-design/icons"
import { App, Button, Empty, Input, Skeleton, Tag, Tooltip } from "antd"
import type { TextAreaRef } from "antd/es/input/TextArea"
import Alert from "@/components/shared/PlatformNotice"
import { BusinessMessageContent, stripLegacyAgentDetails } from "@/components/agent/BusinessMessageContent"
import { AgentEntryButton, AgentMark } from "@/components/agent/AgentEntryButton"
import { AgentWelcome } from "./AgentWelcome"
import { AgentClarification, readAgentClarification } from "./AgentClarification"
import type { AgentArtifact } from "@/components/agent/AutomationArtifacts"
import {
  archiveAgentSession,
  cancelAgentConfirmation,
  executeAgentConfirmation,
  fetchAgentSession,
  fetchAgentSessions,
  streamAgentMessage,
  type AgentAttachmentInput,
  type AgentChatData,
  type AgentConfirmation,
  type AgentConfirmationExecuteData,
  type AgentMessage,
  type AgentSessionItem,
} from "@/lib/api/agent"
import { useAgentStore } from "@/stores/agent"
import { buildAgentPageHint } from "./pageContext"

const ASSISTANT_EXIT_ANIMATION_MS = 180
const AGENT_STREAM_TIMEOUT_MS = 90_000
const DIRECT_VISION_STREAM_TIMEOUT_MS = 300_000
const MAX_ATTACHMENT_COUNT = 5
const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
const MAX_ATTACHMENTS_TOTAL_BYTES = 20 * 1024 * 1024
const ATTACHMENT_ACCEPT =
  ".pdf,.docx,.xlsx,.txt,.md,.csv,.png,.jpg,.jpeg,.webp,.gif"

const attachmentContentTypes: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".txt": "text/plain",
  ".md": "text/markdown",
  ".csv": "text/csv",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
}

const documentAttachmentIcons: Partial<Record<string, typeof FileTextOutlined>> = {
  ".pdf": FilePdfOutlined,
  ".docx": FileWordOutlined,
  ".xlsx": FileExcelOutlined,
  ".csv": FileExcelOutlined,
  ".md": FileMarkdownOutlined,
}

type SelectedAttachment = AgentAttachmentInput & {
  kind: "image" | "document"
}

type AttachmentDescriptor = Omit<SelectedAttachment, "data_base64">

type SubmittedMessage = {
  text: string
  attachments: SelectedAttachment[]
}

type InterruptedMessage = SubmittedMessage & { reason: "stopped" | "failed" }

type ConfirmationAction = { id: string; kind: "execute" | "cancel" }

const messageAuthors: Record<AgentMessage["role"], string> = {
  user: "你",
  assistant: "Livzon 助手",
  system: "系统",
  tool: "工具",
}

type AgentFileArtifact = {
  kind: "file"
  filename: string
  content_type: string
  base64: string
}

export function getAgentStreamTimeoutMs(
  attachments: readonly Pick<AgentAttachmentInput, "content_type">[],
) {
  return attachments.some((attachment) => attachment.content_type.startsWith("image/"))
    ? DIRECT_VISION_STREAM_TIMEOUT_MS
    : AGENT_STREAM_TIMEOUT_MS
}

function riskColor(risk: string) {
  if (risk === "high") return "red"
  if (risk === "low") return "green"
  return "orange"
}

function humanizeConfirmationError(error: unknown) {
  const message = error instanceof Error ? error.message : String(error || "")
  if (/Internal Server Error/i.test(message)) {
    return "操作执行后返回结果失败，请刷新确认状态；如果仍未完成，请稍后重试。"
  }
  if (/confirmation has expired/i.test(message)) return "该确认已过期，请重新发起操作。"
  if (/confirmation is not pending/i.test(message)) return "该操作已处理，无需重复确认。"
  return message || "确认执行失败，请稍后重试。"
}

function confirmationExpiryLabel(expiresAt: string) {
  const expiry = new Date(expiresAt)
  if (Number.isNaN(expiry.getTime())) return "待确认"
  return `有效至 ${expiry.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  })}`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

function fileArtifactFromResult(data: unknown): AgentFileArtifact | null {
  if (!isRecord(data) || !isRecord(data.artifact)) return null
  const artifact = data.artifact
  if (
    artifact.kind !== "file" ||
    typeof artifact.filename !== "string" ||
    typeof artifact.content_type !== "string" ||
    typeof artifact.base64 !== "string"
  ) {
    return null
  }
  return {
    kind: "file",
    filename: artifact.filename,
    content_type: artifact.content_type,
    base64: artifact.base64,
  }
}

function confirmationFromRecord(confirmation: Record<string, unknown>): AgentConfirmation | null {
  if (
    typeof confirmation.id !== "string" ||
    typeof confirmation.operation !== "string" ||
    typeof confirmation.summary !== "string" ||
    typeof confirmation.risk_level !== "string" ||
    typeof confirmation.status !== "string" ||
    typeof confirmation.expires_at !== "string"
  ) {
    return null
  }
  return {
    id: confirmation.id,
    operation: confirmation.operation,
    summary: confirmation.summary,
    risk_level: confirmation.risk_level,
    status: confirmation.status,
    expires_at: confirmation.expires_at,
    request_payload: isRecord(confirmation.request_payload)
      ? confirmation.request_payload
      : undefined,
  }
}

function formatFileSize(size: number) {
  if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  return `${Math.max(1, Math.round(size / 1024))} KB`
}

function attachmentExtension(filename: string) {
  const index = filename.lastIndexOf(".")
  return index >= 0 ? filename.slice(index).toLowerCase() : ""
}

function attachmentDescriptors(metadata?: Record<string, unknown>): AttachmentDescriptor[] {
  const value = metadata?.attachments
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (
      !isRecord(item) ||
      typeof item.filename !== "string" ||
      typeof item.content_type !== "string" ||
      typeof item.size !== "number" ||
      (item.kind !== "image" && item.kind !== "document")
    ) {
      return []
    }
    return [{
      filename: item.filename,
      content_type: item.content_type,
      size: item.size,
      kind: item.kind,
    }]
  })
}

async function fileToBase64(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  const chunkSize = 32_768
  let binary = ""
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize))
  }
  return window.btoa(binary)
}

function collectConfirmations(value: unknown): AgentConfirmation[] {
  const confirmations: AgentConfirmation[] = []
  const seen = new Set<string>()

  function add(confirmation: AgentConfirmation) {
    if (seen.has(confirmation.id)) return
    seen.add(confirmation.id)
    confirmations.push(confirmation)
  }

  function visit(item: unknown) {
    if (typeof item === "string") {
      try {
        visit(JSON.parse(item) as unknown)
      } catch {
        return
      }
      return
    }
    if (Array.isArray(item)) {
      for (const child of item) visit(child)
      return
    }
    if (!isRecord(item)) return

    const direct = confirmationFromRecord(item)
    if (direct) add(direct)

    for (const key of [
      "confirmation",
      "confirmations",
      "pending_confirmation",
      "pending_confirmations",
      "data",
      "result",
      "meta",
    ]) {
      visit(item[key])
    }
  }

  visit(value)
  return confirmations
}

function downloadBase64File(artifact: AgentFileArtifact) {
  const binary = window.atob(artifact.base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  const blob = new Blob([bytes], { type: artifact.content_type })
  const url = URL.createObjectURL(blob)
  const link = document.createElement("a")
  link.href = url
  link.download = artifact.filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function MessageBubble({
  message,
  streaming = false,
  progressLabel,
  onCopyReply,
  onArtifactAction,
  onContinue,
  busy = false,
}: {
  message: AgentMessage
  streaming?: boolean
  progressLabel?: string | null
  onCopyReply: (content: string) => void
  onArtifactAction?: (artifact: AgentArtifact) => void
  onContinue?: (message: string) => void
  busy?: boolean
}) {
  const isUser = message.role === "user"
  const clarification = message.role === "assistant" && !streaming
    ? readAgentClarification(message.metadata?.clarification)
    : undefined
  const attachments = attachmentDescriptors(message.metadata)
  const createdAt = message.created_at ? new Date(message.created_at) : null
  const time = createdAt && Number.isFinite(createdAt.getTime()) ? createdAt : null

  return (
    <article className={`agent-message-row ${isUser ? "agent-message-row-user" : ""}`}>
      {!isUser && <span className="agent-message-avatar" aria-hidden="true"><AgentMark /></span>}
      <div className="agent-message">
        <div className="agent-message-meta">
          <span className="agent-message-author">{messageAuthors[message.role]}</span>
          {time && (
            <time dateTime={time.toISOString()} title={time.toLocaleString()}>
              {time.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </time>
          )}
          {message.role === "assistant" && !streaming && message.content.trim() && (
            <Button
              type="text"
              size="small"
              className="agent-copy-reply"
              aria-label="复制回复"
              icon={<CopyOutlined aria-hidden="true" />}
              onClick={() => onCopyReply(message.content)}
            >
              复制
            </Button>
          )}
        </div>
        <div className={`agent-message-content ${isUser ? "agent-user-bubble" : "agent-assistant-bubble"}`}>
          {isUser ? (
            <div>
              {attachments.length > 0 && (
                <div className="mb-2 space-y-1.5">
                  {attachments.map((attachment) => (
                    <div
                      key={`${attachment.filename}-${attachment.size}`}
                      className="flex items-center gap-2 rounded-lg bg-[var(--color-canvas)] px-2 py-1.5"
                    >
                      {attachment.kind === "image" ? <FileImageOutlined /> : <FileTextOutlined />}
                      <span className="min-w-0 flex-1 truncate text-xs" title={attachment.filename}>{attachment.filename}</span>
                      <span className="shrink-0 text-[11px] text-[var(--color-slate)]">
                        {formatFileSize(attachment.size)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              <div className="whitespace-pre-wrap break-words">{message.content}</div>
            </div>
          ) : (!streaming || message.content) && (
            <>
              <BusinessMessageContent
                content={clarification?.summary ?? message.content}
                metadata={message.metadata}
                streaming={streaming}
                onArtifactAction={onArtifactAction}
              />
              {clarification && (
                <AgentClarification options={clarification.options} busy={busy} onContinue={onContinue} />
              )}
            </>
          )}
          {streaming && progressLabel && (
            <div role="status" className="agent-reply-progress">
              <LoadingOutlined aria-hidden="true" />
              <span>{progressLabel}</span>
            </div>
          )}
        </div>
      </div>
    </article>
  )
}

function ConfirmationCard({
  confirmation,
  busy,
  action,
  onExecute,
  onCancel,
}: {
  confirmation: AgentConfirmation
  busy: boolean
  action?: ConfirmationAction["kind"]
  onExecute: (confirmation: AgentConfirmation) => void
  onCancel: (confirmation: AgentConfirmation) => void
}) {
  return (
    <section aria-label="待确认操作" className="rounded-xl border border-[var(--color-border)] bg-[var(--color-canvas)] p-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-medium text-[var(--color-text-primary)]">
            {confirmation.summary}
          </div>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Tag color={riskColor(confirmation.risk_level)}>
            {confirmation.risk_level === "high" ? "高风险" : confirmation.risk_level === "low" ? "低风险" : "中风险"}
          </Tag>
          <Tag color="warning">{confirmationExpiryLabel(confirmation.expires_at)}</Tag>
        </div>
      </div>
      <div className="mt-3 rounded-lg bg-[var(--color-bg-secondary)] px-3 py-2.5 text-sm leading-6 text-[var(--color-text-secondary)]">
        {confirmationNarrative(confirmation)}
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button
          size="small"
          icon={<StopOutlined aria-hidden="true" />}
          disabled={busy && action !== "cancel"}
          loading={action === "cancel"}
          onClick={() => onCancel(confirmation)}
        >
          取消操作
        </Button>
        <Button
          size="small"
          type="primary"
          icon={<CheckOutlined aria-hidden="true" />}
          disabled={busy && action !== "execute"}
          loading={action === "execute"}
          onClick={() => onExecute(confirmation)}
        >
          确认执行
        </Button>
      </div>
    </section>
  )
}

function businessPayloadOf(confirmation: AgentConfirmation) {
  const payload = confirmation.request_payload
  if (!payload) return {}
  if (isRecord(payload.body)) return payload.body
  if (isRecord(payload.params)) return payload.params
  return payload
}

function shortenedText(value: unknown, limit = 140) {
  if (typeof value !== "string") return ""
  const text = value.replace(/\s+/g, " ").trim()
  return text.length > limit ? `${text.slice(0, limit)}…` : text
}

export function confirmationNarrative(confirmation: AgentConfirmation) {
  const payload = businessPayloadOf(confirmation)
  const recipientCount = Array.isArray(payload.recipient_user_ids)
    ? payload.recipient_user_ids.length
    : 0
  const title = shortenedText(payload.title, 60)
  const content = shortenedText(payload.markdown || payload.text)

  if (payload.resource_domain === "feishu_native") {
    const resource = shortenedText(payload.resource, 80) || "飞书资源"
    const reason = shortenedText(payload.reason, 120)
    const impactCount = typeof payload.impact_count === "number" ? payload.impact_count : 1
    return `确认后将对${resource}执行“${confirmation.operation}”，预计影响 ${impactCount} 项${reason ? `；风险说明：${reason}` : ""}。操作使用应用 Bot 身份并保留审计记录。`
  }

  if (confirmation.operation === "identity.deliver_feishu_message") {
    return `将向 ${recipientCount || 1} 位已同步飞书用户发送通知${title ? `《${title}》` : ""}${content ? `，内容：${content}` : ""}。`
  }
  if (confirmation.operation === "agent.run_automation") return "确认后将立即运行该自动化流程，并记录本次运行结果。"
  if (confirmation.operation === "agent.create_automation") return "确认后将创建并启用不含时间触发的自动化流程。"
  if (confirmation.operation === "agent.create_scheduled_task") return "确认后将按指定时间创建并启用定时任务。"
  if (confirmation.operation === "agent.set_automation_enabled") {
    return `确认后将${payload.enabled ? "启用" : "禁用"}该自动化流程。`
  }
  if (confirmation.operation === "agent.update_automation") return "确认后将保存该自动化流程的修改，并记录新版本。"
  return "确认后系统将执行上述操作，并保留完整审计记录。"
}

export function confirmationExecutionFeedback(
  confirmation: AgentConfirmation,
  result: AgentConfirmationExecuteData["result"],
) {
  const resultData = isRecord(result.data) ? result.data : {}
  const verification = isRecord(resultData.verification)
    ? resultData.verification
    : isRecord(result.meta?.verification)
      ? result.meta.verification
      : null
  if (
    resultData.status === "completed_unverified"
    || resultData.status === "verification_failed"
    || verification?.verified === false
  ) {
    return `回读验证未通过，系统未确认“${confirmation.summary}”已经落地。请先核对目标当前状态，避免重复写入。`
  }
  if (result.ok === false) {
    return `执行失败：${confirmation.summary}。请检查权限、目标状态或稍后重试。`
  }
  return null
}

export function AgentFloatingAssistant() {
  const { message: toast, modal } = App.useApp()
  const scrollRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLElement>(null)
  const composerRef = useRef<TextAreaRef>(null)
  const historyHeadingRef = useRef<HTMLHeadingElement>(null)
  const historyRequestRef = useRef(0)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const attachmentReadInProgress = useRef(false)
  const fileDragDepthRef = useRef(0)
  const activeStreamRef = useRef<{
    controller: AbortController
    input: SubmittedMessage
    assistantMessageId: string
    runId?: string
    cancelRequested: boolean
  } | null>(null)
  const scrollPositionRef = useRef({ followsLatest: true, top: 0 })
  const messageSequenceRef = useRef(0)
  const streamBufferRef = useRef("")
  const streamTimerRef = useRef<number | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null)
  const [closing, setClosing] = useState(false)
  const [runCenterOpen, setRunCenterOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState<{ message: string; retryList: boolean } | null>(null)
  const [restoringSessionId, setRestoringSessionId] = useState<string | null>(null)
  const [sessions, setSessions] = useState<AgentSessionItem[]>([])
  const [attachments, setAttachments] = useState<SelectedAttachment[]>([])
  const [attachmentReading, setAttachmentReading] = useState(false)
  const [fileDragActive, setFileDragActive] = useState(false)
  const [progressLabel, setProgressLabel] = useState<string | null>(null)
  const [interruptedMessage, setInterruptedMessage] = useState<InterruptedMessage | null>(null)
  const [showLatestButton, setShowLatestButton] = useState(false)
  const [confirmationAction, setConfirmationAction] = useState<ConfirmationAction | null>(null)
  const pendingStreamDoneRef = useRef<{
    messageId: string
    result: AgentChatData
    resolve: () => void
  } | null>(null)
  const {
    open,
    minimized,
    expanded,
    sessionId,
    messages,
    draft,
    pendingConfirmations,
    loading,
    error,
    setOpen,
    setMinimized,
    setExpanded,
    setSessionId,
    setDraft,
    setLoading,
    setError,
    addMessage,
    appendMessageContent,
    updateMessage,
    removeMessage,
    upsertConfirmation,
    removeConfirmation,
    setPendingConfirmations,
    loadConversation,
    startNewConversation,
  } = useAgentStore()
  const streaming = streamingMessageId !== null
  const canStartNew = Boolean(sessionId || messages.length || draft.trim() || attachments.length || error)
  const conversationEmpty = messages.length === 0 && pendingConfirmations.length === 0 && !loading && !error
  const attachmentInputDisabled = loading || attachmentReading || attachments.length >= MAX_ATTACHMENT_COUNT
  const canDropAttachments = !historyOpen && !closing && !attachmentInputDisabled

  useEffect(() => {
    if (historyOpen) historyHeadingRef.current?.focus()
  }, [historyOpen])

  useEffect(() => {
    if (open && !minimized) panelRef.current?.focus()
  }, [open, minimized])

  function trackConversationScroll(element: HTMLDivElement) {
    if (element.clientHeight === 0) return
    const followsLatest = element.scrollHeight - element.scrollTop - element.clientHeight <= 40
    scrollPositionRef.current = { followsLatest, top: element.scrollTop }
    setShowLatestButton(!followsLatest)
  }

  function followLatestReply() {
    scrollPositionRef.current = { followsLatest: true, top: 0 }
    setShowLatestButton(false)
    const body = scrollRef.current
    if (body) body.scrollTop = body.scrollHeight
  }

  useLayoutEffect(() => {
    const body = scrollRef.current
    if (!open || minimized || historyOpen || !body) return
    const position = scrollPositionRef.current
    body.scrollTop = position.followsLatest ? body.scrollHeight : position.top
  }, [open, minimized, historyOpen])

  useLayoutEffect(() => {
    const body = scrollRef.current
    if (body && scrollPositionRef.current.followsLatest) body.scrollTop = body.scrollHeight
  }, [messages, pendingConfirmations, progressLabel, interruptedMessage, error, attachments, expanded])

  useEffect(() => {
    const body = scrollRef.current
    if (!body || !open || minimized || historyOpen || conversationEmpty || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(() => {
      if (scrollPositionRef.current.followsLatest) body.scrollTop = body.scrollHeight
    })
    observer.observe(body)
    const transcript = body.querySelector(".agent-transcript")
    if (transcript) observer.observe(transcript)
    return () => observer.disconnect()
  }, [open, minimized, historyOpen, conversationEmpty])

  const clearStreamTimer = useCallback(() => {
    if (streamTimerRef.current !== null) {
      window.clearTimeout(streamTimerRef.current)
      streamTimerRef.current = null
    }
  }, [])

  function completePendingStreamDone() {
    const pending = pendingStreamDoneRef.current
    if (!pending || streamBufferRef.current) return
    setSessionId(pending.result.session_id)
    updateMessage(pending.messageId, pending.result.message)
    pending.resolve()
    pendingStreamDoneRef.current = null
  }

  function scheduleStreamFlush(messageId: string) {
    if (streamTimerRef.current !== null) return

    const flush = () => {
      const queued = streamBufferRef.current
      if (!queued) {
        streamTimerRef.current = null
        completePendingStreamDone()
        return
      }

      streamBufferRef.current = ""
      streamTimerRef.current = null
      appendMessageContent(messageId, queued)
      completePendingStreamDone()
    }

    streamTimerRef.current = window.setTimeout(flush, 24)
  }

  const resetStreamBuffer = useCallback((resolvePending = false) => {
    clearStreamTimer()
    streamBufferRef.current = ""
    if (resolvePending && pendingStreamDoneRef.current) {
      pendingStreamDoneRef.current.resolve()
      pendingStreamDoneRef.current = null
    }
  }, [clearStreamTimer])

  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current)
      }
      activeStreamRef.current?.controller.abort()
      resetStreamBuffer(true)
    }
  }, [resetStreamBuffer])

  useEffect(() => {
    if (!open || !sessionId || loading) return
    let cancelled = false
    const refresh = async () => {
      try {
        const detail = await fetchAgentSession(sessionId)
        if (!cancelled) setPendingConfirmations((detail.confirmations ?? []) as AgentConfirmation[])
      } catch {
        // Keep the current conversation usable during a transient refresh failure.
      }
    }
    const intervalId = window.setInterval(() => void refresh(), 15000)
    return () => {
      cancelled = true
      window.clearInterval(intervalId)
    }
  }, [loading, open, sessionId, setPendingConfirmations])

  useEffect(() => {
    const timeoutIds = pendingConfirmations.map((confirmation) => window.setTimeout(
      () => removeConfirmation(confirmation.id),
      Math.max(0, new Date(confirmation.expires_at).getTime() - Date.now()),
    ))
    return () => timeoutIds.forEach((timeoutId) => window.clearTimeout(timeoutId))
  }, [pendingConfirmations, removeConfirmation])

  function hideAssistant() {
    if (closing) return
    closeHistory()
    resetFileDrag()

    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setMinimized(true)
      return
    }

    setClosing(true)
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null
      setClosing(false)
      setMinimized(true)
    }, ASSISTANT_EXIT_ANIMATION_MS)
  }

  function stopStreaming() {
    const stream = activeStreamRef.current
    if (!stream) return
    stream.cancelRequested = true
    stream.controller.abort()
    if (stream.runId) void requestRunCancellation(stream.runId)
    activeStreamRef.current = null
    keepPartialReply(stream.assistantMessageId)
    setInterruptedMessage({ ...stream.input, reason: "stopped" })
    setStreamingMessageId(null)
    setLoading(false)
    setProgressLabel(null)
    composerRef.current?.focus({ preventScroll: true })
  }

  async function requestRunCancellation(runId: string) {
    try {
      const result = await cancelAgentRun(runId, crypto.randomUUID())
      if (!result.ok) setError(result.message)
    } catch {
      setError("无法确认任务是否取消，请在任务列表核对。")
    }
  }

  function keepPartialReply(messageId: string) {
    if (streamBufferRef.current) {
      appendMessageContent(messageId, streamBufferRef.current)
    } else if (!useAgentStore.getState().messages.find((message) => message.id === messageId)?.content) {
      removeMessage(messageId)
    }
    resetStreamBuffer(true)
  }

  function restoreInterruptedMessage() {
    if (!interruptedMessage) return
    const input = interruptedMessage
    const restore = () => {
      setDraft(input.text)
      setAttachments(input.attachments)
      setInterruptedMessage(null)
      setError(null)
      composerRef.current?.focus({ preventScroll: true })
    }
    if (draft.trim() || attachments.length > 0) {
      modal.confirm({
        title: "替换当前草稿？",
        content: "恢复上次输入会替换当前草稿和未发送的附件。",
        okText: "恢复上次输入",
        cancelText: "保留当前草稿",
        onOk: restore,
      })
    } else {
      restore()
    }
  }

  async function copyReply(content: string) {
    try {
      await navigator.clipboard.writeText(stripLegacyAgentDetails(content))
      toast.success("已复制回复")
    } catch {
      toast.error("复制失败，请选中回复后手动复制")
    }
  }

  function resetFileDrag() {
    fileDragDepthRef.current = 0
    setFileDragActive(false)
  }

  async function handleAttachmentSelection(files: FileList | null) {
    if (!files?.length || loading || historyOpen || attachmentReadInProgress.current) return
    attachmentReadInProgress.current = true
    setAttachmentReading(true)
    try {
      const next = [...attachments]
      let totalBytes = next.reduce((sum, attachment) => sum + attachment.size, 0)
      for (const file of Array.from(files)) {
        if (next.length >= MAX_ATTACHMENT_COUNT) {
          toast.warning(`每次最多添加 ${MAX_ATTACHMENT_COUNT} 个附件`)
          break
        }
        const extension = attachmentExtension(file.name)
        const contentType = attachmentContentTypes[extension]
        if (!contentType) {
          toast.error(`不支持 ${file.name}，请选择文档或 PNG、JPG、WebP 图片`)
          continue
        }
        const isImage = contentType.startsWith("image/")
        if (isImage && file.type && file.type !== "application/octet-stream" && file.type !== contentType) {
          toast.error(`图片 ${file.name} 的类型与扩展名不一致`)
          continue
        }
        if (file.size > MAX_ATTACHMENT_BYTES) {
          toast.error(`${file.name} 超过单个文件 10 MB 限制`)
          continue
        }
        if (totalBytes + file.size > MAX_ATTACHMENTS_TOTAL_BYTES) {
          toast.error("附件总大小不能超过 20 MB")
          break
        }
        if (next.some((item) => item.filename === file.name && item.size === file.size)) {
          toast.info(`${file.name} 已添加`)
          continue
        }
        try {
          next.push({
            filename: file.name,
            content_type: contentType,
            size: file.size,
            data_base64: await fileToBase64(file),
            kind: isImage ? "image" : "document",
          })
          totalBytes += file.size
        } catch {
          toast.error(`无法读取 ${file.name}，请重新选择`)
        }
      }
      setAttachments(next)
    } finally {
      attachmentReadInProgress.current = false
      setAttachmentReading(false)
      if (fileInputRef.current) fileInputRef.current.value = ""
    }
  }

  async function handleNewConversation() {
    if ((loading && !streaming) || attachmentReading) return
    activeStreamRef.current?.controller.abort()
    activeStreamRef.current = null
    resetStreamBuffer(true)
    setStreamingMessageId(null)
    setInterruptedMessage(null)
    setAttachments([])
    const previousSessionId = sessionId
    startNewConversation()
    followLatestReply()
    closeHistory()
    window.requestAnimationFrame(() => {
      composerRef.current?.focus()
    })
    if (previousSessionId) {
      try {
        await archiveAgentSession(previousSessionId)
      } catch {
        // Archiving is best effort; starting a fresh session must remain available.
      }
    }
  }

  function confirmDiscardDraft(action: () => void | Promise<void>) {
    if (!draft.trim() && !attachments.length) {
      void action()
      return
    }
    modal.confirm({
      title: "放弃未发送的内容？",
      content: "切换对话会清除当前草稿和未发送的附件。",
      okText: "放弃并切换",
      cancelText: "保留草稿",
      onOk: action,
    })
  }

  async function submit(text?: string) {
    const submittedAttachments = text === undefined ? attachments : []
    const input = { text: text ?? draft, attachments: submittedAttachments }
    const content = input.text.trim() || (submittedAttachments.length ? "请分析这些附件" : "")
    if (!content || useAgentStore.getState().loading || attachmentReadInProgress.current) return
    const abortController = new AbortController()
    messageSequenceRef.current += 1
    const assistantMessageId = `stream-${messageSequenceRef.current}`
    const activeStream: NonNullable<typeof activeStreamRef.current> = {
      controller: abortController, input, assistantMessageId, cancelRequested: false,
    }
    activeStreamRef.current = activeStream
    followLatestReply()
    setLoading(true)
    setStreamingMessageId(assistantMessageId)
    setProgressLabel("正在接收请求")
    setInterruptedMessage(null)
    setError(null)
    if (text === undefined) {
      setDraft("")
      setAttachments([])
    }
    composerRef.current?.focus({ preventScroll: true })
    addMessage({
      role: "user",
      content,
      created_at: new Date().toISOString(),
      metadata: {
        attachments: submittedAttachments.map((attachment) => ({
          filename: attachment.filename,
          content_type: attachment.content_type,
          size: attachment.size,
          kind: attachment.kind,
        })),
      },
    })
    let hasReceivedContent = false
    let doneFlushPromise: Promise<void> | null = null
    let streamTimedOut = false
    const streamTimeoutMs = getAgentStreamTimeoutMs(submittedAttachments)
    const streamTimeoutId = window.setTimeout(() => {
      streamTimedOut = true
      abortController.abort()
    }, streamTimeoutMs)
    resetStreamBuffer(true)
    addMessage({ id: assistantMessageId, role: "assistant", content: "" })
    try {
      await streamAgentMessage(
        {
          session_id: sessionId,
          message: content,
          context: {
            entry: "floating-assistant",
            page_context: buildAgentPageHint(window.location),
          },
          attachments: submittedAttachments.map((attachment) => ({
            filename: attachment.filename,
            content_type: attachment.content_type,
            size: attachment.size,
            data_base64: attachment.data_base64,
          })),
        },
        {
          onStart: (data) => {
            if (data.run_id) {
              activeStream.runId = data.run_id
              if (activeStream.cancelRequested) void requestRunCancellation(data.run_id)
            }
            if (!abortController.signal.aborted && data.session_id) setSessionId(data.session_id)
          },
          onDelta: (text) => {
            if (abortController.signal.aborted || !text) return
            if (!hasReceivedContent) setProgressLabel("正在生成回复")
            hasReceivedContent = true
            streamBufferRef.current += text
            scheduleStreamFlush(assistantMessageId)
          },
          onReset: () => {
            if (abortController.signal.aborted) return
            resetStreamBuffer()
            hasReceivedContent = false
            updateMessage(assistantMessageId, { id: assistantMessageId, role: "assistant", content: "" })
          },
          onProgress: ({ type, data }) => {
            if (abortController.signal.aborted) return
            if (type === "capability_search") {
              setProgressLabel("正在匹配可用能力")
            } else if (type === "thinking") {
              setProgressLabel("正在分析请求")
            } else if (type === "tool_call") {
              setProgressLabel("正在处理业务数据")
            } else if (type === "tool_result") {
              setProgressLabel(data.ok === false ? "工具执行未成功，正在整理结果" : "工具执行完成，正在整理结果")
            } else if (type === "confirmation") {
              setProgressLabel("操作需要确认")
            } else if (type === "delivery") {
              setProgressLabel("正在投递结果")
            }
          },
          onDone: (result) => {
            if (abortController.signal.aborted) return
            setProgressLabel(null)
            for (const confirmation of collectConfirmations(result)) {
              upsertConfirmation(confirmation)
            }
            doneFlushPromise = new Promise((resolve) => {
              pendingStreamDoneRef.current = {
                messageId: assistantMessageId,
                result,
                resolve,
              }
              scheduleStreamFlush(assistantMessageId)
              completePendingStreamDone()
            })
          },
        },
        { signal: abortController.signal },
      )
      if (doneFlushPromise) {
        await doneFlushPromise
      }
    } catch (err) {
      if (activeStreamRef.current?.controller !== abortController) return
      keepPartialReply(assistantMessageId)
      setInterruptedMessage({ ...input, reason: "failed" })
      setError(streamTimedOut
        ? `Livzon Agent 回复超过 ${Math.round(streamTimeoutMs / 1000)} 秒，已结束本次等待。`
        : getUserErrorMessage(err instanceof Error ? err.message : "中枢助手请求失败", "中枢助手请求失败"))
    } finally {
      window.clearTimeout(streamTimeoutId)
      if (activeStreamRef.current?.controller === abortController) {
        activeStreamRef.current = null
        setStreamingMessageId(null)
        setLoading(false)
        setProgressLabel(null)
      }
    }
  }

  function canActOnConfirmation(id: string) {
    const state = useAgentStore.getState()
    return !state.loading && state.pendingConfirmations.some(
      (item) => item.id === id && new Date(item.expires_at).getTime() > Date.now(),
    )
  }

  async function executeConfirmation(confirmation: AgentConfirmation) {
    if (!canActOnConfirmation(confirmation.id)) return
    setLoading(true)
    setConfirmationAction({ id: confirmation.id, kind: "execute" })
    setInterruptedMessage(null)
    setError(null)
    try {
      const result = await executeAgentConfirmation(confirmation.id)
      upsertConfirmation(result.confirmation)
      const artifact = fileArtifactFromResult(result.result.data)
      const nextConfirmations = collectConfirmations(result.result)
      const nextPendingConfirmation = nextConfirmations.find(
        (item) => item.status === "pending",
      )
      if (artifact) {
        downloadBase64File(artifact)
      }
      for (const nextConfirmation of nextConfirmations) {
        upsertConfirmation(nextConfirmation)
      }
      const executionFeedback = confirmationExecutionFeedback(
        result.confirmation,
        result.result,
      )
      addMessage({
        role: "assistant",
        content: executionFeedback
          ?? (artifact
          ? `已生成合同：${artifact.filename}，已开始下载。`
          : nextPendingConfirmation
            ? `已执行：${result.confirmation.summary}。自动化流程已暂停，等待确认：${nextPendingConfirmation.summary}`
            : `已执行：${result.confirmation.summary}`),
        metadata: { result: result.result },
      })
    } catch (err) {
      setError(humanizeConfirmationError(err))
    } finally {
      setConfirmationAction(null)
      setLoading(false)
    }
  }

  async function cancelConfirmation(confirmation: AgentConfirmation) {
    if (!canActOnConfirmation(confirmation.id)) return
    setLoading(true)
    setConfirmationAction({ id: confirmation.id, kind: "cancel" })
    setInterruptedMessage(null)
    setError(null)
    try {
      const result = await cancelAgentConfirmation(confirmation.id)
      upsertConfirmation(result)
      addMessage({ role: "assistant", content: `已取消：${result.summary}` })
    } catch (err) {
      setError(getUserErrorMessage(err instanceof Error ? err.message : "取消确认失败", "取消确认失败"))
    } finally {
      setConfirmationAction(null)
      setLoading(false)
    }
  }

  if (!open) {
    return (
      <AgentEntryButton
        onClick={() => setOpen(true)}
      />
    )
  }

  function closeHistory() {
    historyRequestRef.current += 1
    setHistoryOpen(false)
    setHistoryLoading(false)
    setRestoringSessionId(null)
  }

  function returnToConversation() {
    closeHistory()
    window.requestAnimationFrame(() => composerRef.current?.focus({ preventScroll: true }))
  }

  async function openHistory() {
    const request = ++historyRequestRef.current
    setHistoryOpen(true)
    setHistoryLoading(true)
    setHistoryError(null)
    try {
      const result = await fetchAgentSessions()
      if (historyRequestRef.current === request) setSessions(result.items ?? [])
    } catch (err) {
      if (historyRequestRef.current === request) {
        setHistoryError({
          message: getUserErrorMessage(err instanceof Error ? err.message : "加载历史会话失败", "加载历史会话失败"),
          retryList: true,
        })
      }
    } finally {
      if (historyRequestRef.current === request) setHistoryLoading(false)
    }
  }

  async function restoreSession(id: string) {
    const request = ++historyRequestRef.current
    setRestoringSessionId(id)
    setHistoryError(null)
    try {
      const detail = await fetchAgentSession(id)
      if (historyRequestRef.current !== request) return
      loadConversation({
        sessionId: detail.session.id,
        messages: (detail.messages ?? []) as AgentMessage[],
        confirmations: (detail.confirmations ?? []) as AgentConfirmation[],
      })
      setInterruptedMessage(null)
      setAttachments([])
      followLatestReply()
      returnToConversation()
    } catch (err) {
      if (historyRequestRef.current === request) {
        setHistoryError({
          message: getUserErrorMessage(err instanceof Error ? err.message : "恢复历史会话失败", "恢复历史会话失败"),
          retryList: false,
        })
      }
    } finally {
      if (historyRequestRef.current === request) setRestoringSessionId(null)
    }
  }

  function handleArtifactAction(artifact: AgentArtifact) {
    const prompt = artifact.type === "automation_list"
      ? "刷新并展示我的自动化列表"
      : artifact.type === "automation_detail"
        ? `查看自动化 ${artifact.automationId} 的详情`
        : artifact.type === "run_timeline"
          ? `查看运行 ${artifact.runId ?? "最近一次"} 的进度和失败原因`
          : artifact.type === "push_delivery_list"
            ? "查看这组自动化的投递记录"
            : artifact.type === "audit_diff"
              ? `查看自动化 ${artifact.auditId} 的修改记录`
              : `查看确认项 ${artifact.confirmationId} 的参数和状态`
    void submit(prompt)
  }

  if (minimized) {
    return (
      <AgentEntryButton
        minimized
        onClick={() => setMinimized(false)}
      />
    )
  }

  return (
    <section
      ref={panelRef}
      aria-label="Livzon助手"
      tabIndex={-1}
      className={[
        "agent-floating-assistant",
        expanded ? "agent-floating-assistant-expanded" : "",
        closing ? "agent-floating-assistant-closing" : "",
      ].join(" ")}
      onDragEnter={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return
        event.preventDefault()
        if (!canDropAttachments) return
        fileDragDepthRef.current += 1
        setFileDragActive(true)
      }}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return
        event.preventDefault()
        event.dataTransfer.dropEffect = canDropAttachments ? "copy" : "none"
      }}
      onDragLeave={() => {
        if (fileDragDepthRef.current === 0) return
        fileDragDepthRef.current -= 1
        if (fileDragDepthRef.current === 0) setFileDragActive(false)
      }}
      onDrop={(event) => {
        const { files, types } = event.dataTransfer
        if (!files.length && !types.includes("Files")) return
        event.preventDefault()
        resetFileDrag()
        if (canDropAttachments) void handleAttachmentSelection(files)
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.nativeEvent.isComposing || event.defaultPrevented) return
        event.stopPropagation()
        if (historyOpen) returnToConversation()
        else hideAssistant()
      }}
    >
      <header className="agent-assistant-header">
        <div className="agent-conversation-actions">
          <Button
            className="agent-new-action"
            icon={<PlusOutlined aria-hidden="true" />}
            disabled={(!canStartNew && !historyOpen) || (loading && !streaming) || attachmentReading}
            onClick={() => confirmDiscardDraft(handleNewConversation)}
          >
            新对话
          </Button>
          <Button
            className="agent-history-action"
            type="text"
            icon={historyOpen ? <ArrowLeftOutlined aria-hidden="true" /> : <HistoryOutlined aria-hidden="true" />}
            disabled={!historyOpen && (loading || attachmentReading)}
            onClick={() => historyOpen ? returnToConversation() : void openHistory()}
          >
            {historyOpen ? "返回对话" : "历史会话"}
          </Button>
        </div>
        <div className="agent-window-actions">
          <Button type="text" onClick={() => setRunCenterOpen(true)}>任务</Button>
          <Tooltip title={expanded ? "还原窗口" : "放大窗口"} trigger={["hover", "focus"]}>
            <Button
              className="agent-window-action agent-expand-action"
              aria-label={expanded ? "还原窗口" : "放大窗口"}
              type="text"
              icon={expanded ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
              onClick={() => setExpanded(!expanded)}
            />
          </Tooltip>
          <Tooltip title="收起助手" trigger={["hover", "focus"]}>
            <Button className="agent-window-action" aria-label="收起助手" type="text" icon={<MinusOutlined />} onClick={hideAssistant} />
          </Tooltip>
        </div>
      </header>

      {runCenterOpen && <AgentRunCenter open onClose={() => setRunCenterOpen(false)} />}
      {historyOpen ? (
        <div className="agent-conversation-body">
          <div className="agent-history">
            <h3 ref={historyHeadingRef} tabIndex={-1}>历史会话</h3>
            {historyError && (
              <div className="agent-history-error" role="status">
                <span>{historyError.message}</span>
                {historyError.retryList && <Button onClick={() => void openHistory()}>重新加载</Button>}
              </div>
            )}
            {historyLoading ? (
              <Skeleton active paragraph={{ rows: 3 }} title={false} />
            ) : historyError?.retryList ? null : sessions.length > 0 ? (
              <ul aria-label="历史会话列表" className="agent-history-list">
                {sessions.map((item) => {
                  const current = item.id === sessionId
                  return (
                    <li key={item.id} className={current ? "agent-history-current" : undefined}>
                      <div className="agent-history-summary">
                        <div className="agent-history-title">{item.title || "未命名对话"}</div>
                        <div className="line-clamp-2">{item.last_message_preview || "暂无消息摘要"}</div>
                        <div className="agent-history-meta">
                          {item.channel === "feishu" ? "飞书" : "网页"} · {item.message_count} 条消息 · {new Date(item.updated_at).toLocaleString()}
                        </div>
                        {item.pending_confirmation_count > 0 && (
                          <Tag color="warning">{item.pending_confirmation_count} 项待确认</Tag>
                        )}
                      </div>
                      <Button
                        type="link"
                        aria-current={current ? "true" : undefined}
                        aria-label={current ? "返回当前对话" : `继续对话 ${item.title || "未命名对话"}`}
                        loading={restoringSessionId === item.id}
                        disabled={restoringSessionId !== null && restoringSessionId !== item.id}
                        onClick={() => current ? returnToConversation() : confirmDiscardDraft(() => restoreSession(item.id))}
                      >
                        {current ? "当前对话" : "继续对话"}
                      </Button>
                    </li>
                  )
                })}
              </ul>
            ) : (
              <Empty description="还没有历史会话" />
            )}
          </div>
        </div>
      ) : null}
      <div className="agent-conversation-workspace" hidden={historyOpen}>
        <div
          ref={scrollRef}
          role="region"
          aria-label="对话记录"
          tabIndex={conversationEmpty ? -1 : 0}
          onScroll={(event) => trackConversationScroll(event.currentTarget)}
          className={conversationEmpty
            ? "agent-conversation-body agent-conversation-empty"
            : "agent-conversation-body"}
        >
          {conversationEmpty ? (
            <AgentWelcome />
          ) : (
            <div className="agent-transcript">
              {messages.map((message, index) => {
                const isGenerating = streaming && message.id === streamingMessageId
                return (
                  <MessageBubble
                    key={message.id ?? `${message.role}-${index}`}
                    message={message}
                    streaming={isGenerating}
                    progressLabel={isGenerating ? progressLabel : null}
                    onCopyReply={(content) => void copyReply(content)}
                    onArtifactAction={handleArtifactAction}
                    onContinue={index === messages.length - 1 ? (text) => void submit(text) : undefined}
                    busy={loading || attachmentReading}
                  />
                )
              })}
              {pendingConfirmations.map((confirmation) => (
                <ConfirmationCard
                  key={confirmation.id}
                  confirmation={confirmation}
                  busy={loading}
                  action={confirmationAction?.id === confirmation.id ? confirmationAction.kind : undefined}
                  onExecute={executeConfirmation}
                  onCancel={cancelConfirmation}
                />
              ))}
              {interruptedMessage?.reason === "stopped" && (
                <div className="agent-interrupted-reply">
                  <span role="status">已停止生成</span>
                  <Button size="small" type="text" onClick={restoreInterruptedMessage}>恢复上次输入</Button>
                </div>
              )}
              {error && (
                <Alert
                  type="error"
                  showRulesLink={false}
                  title={error}
                  action={interruptedMessage?.reason === "failed" && (
                    <Button size="small" onClick={restoreInterruptedMessage}>恢复上次输入</Button>
                  )}
                />
              )}
            </div>
          )}
        </div>
        {showLatestButton && !conversationEmpty && (
          <div className="agent-latest-reply">
            <Button
              icon={<ArrowDownOutlined aria-hidden="true" />}
              onClick={() => {
                followLatestReply()
                scrollRef.current?.focus({ preventScroll: true })
              }}
            >
              回到最新
            </Button>
          </div>
        )}
      </div>

      <footer className="agent-composer-footer" hidden={historyOpen}>
        <input
          ref={fileInputRef}
          className="hidden"
          type="file"
          multiple
          accept={ATTACHMENT_ACCEPT}
          onChange={(event) => void handleAttachmentSelection(event.target.files)}
        />
        {attachments.length > 0 && (
          <ul className="agent-attachment-list" aria-label="待发送附件">
            {attachments.map((attachment) => {
              const AttachmentIcon = attachment.kind === "image"
                ? FileImageOutlined
                : documentAttachmentIcons[attachmentExtension(attachment.filename)] ?? FileTextOutlined

              return (
                <li className="agent-attachment-card" key={`${attachment.filename}-${attachment.size}`}>
                  <div className="agent-attachment-icon">
                    <AttachmentIcon aria-hidden="true" />
                    <Button
                      className="agent-attachment-remove"
                      aria-label={`移除附件 ${attachment.filename}`}
                      type="text"
                      size="small"
                      icon={<CloseOutlined aria-hidden="true" />}
                      disabled={loading || attachmentReading}
                      onClick={() => setAttachments((items) => items.filter((item) => item !== attachment))}
                    />
                  </div>
                  <div className="agent-attachment-details">
                    <span className="agent-attachment-name" title={attachment.filename}>{attachment.filename}</span>
                    <span className="agent-attachment-size">{formatFileSize(attachment.size)}</span>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        <div className="agent-composer">
          <Input.TextArea
            ref={composerRef}
            className="agent-composer-input"
            aria-label="中枢助手输入框"
            aria-keyshortcuts="Enter Shift+Enter"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            autoSize={{ minRows: 2, maxRows: 5 }}
            placeholder="输入问题，或描述要办理的事项…"
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault()
                submit()
              }
            }}
          />
          <div className="agent-composer-toolbar">
            <Tooltip title="也可将文件拖入对话框。支持 PDF、DOCX、XLSX、TXT、Markdown、CSV 和图片，单个 10 MB，合计 20 MB" trigger={["hover", "focus"]}>
              <Button
                className="agent-attach-button"
                type="text"
                icon={attachmentReading ? <LoadingOutlined aria-hidden="true" /> : <PaperClipOutlined aria-hidden="true" />}
                disabled={attachmentInputDisabled}
                onClick={() => fileInputRef.current?.click()}
              >
                添加附件
              </Button>
            </Tooltip>
            <div className="agent-composer-actions">
              {!loading && (
                <span className="agent-composer-hint" aria-hidden="true">
                  <kbd>Enter</kbd> 发送 <span>·</span> <kbd>Shift + Enter</kbd> 换行
                </span>
              )}
              {streaming ? (
                <Button className="agent-stop-button" icon={<StopOutlined aria-hidden="true" />} onClick={stopStreaming}>
                  停止生成
                </Button>
              ) : (
                <Button
                  className="agent-send-button"
                  type="primary"
                  icon={<SendOutlined aria-hidden="true" />}
                  disabled={(!draft.trim() && attachments.length === 0) || loading || attachmentReading}
                  onClick={() => submit()}
                >
                  发送
                </Button>
              )}
            </div>
          </div>
        </div>
      </footer>
      {fileDragActive && canDropAttachments && (
        <div className="agent-file-drop-target" aria-hidden="true">
          <PaperClipOutlined />
          <span>松开以添加附件</span>
        </div>
      )}
    </section>
  )
}
