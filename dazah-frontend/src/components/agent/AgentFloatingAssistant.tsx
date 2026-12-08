"use client"

import { getUserErrorMessage } from '@/lib/user-error'
import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react"
import { cancelAgentRun, steerAgentRun } from "@/actions/agent-runtime"
import { AgentRunInteraction } from "./AgentRunInteraction"
import {
  ArrowDownOutlined,
  ArrowLeftOutlined,
  CheckOutlined,
  CloseOutlined,
  CopyOutlined,
  DownOutlined,
  FileExcelOutlined,
  FileImageOutlined,
  FileMarkdownOutlined,
  FilePdfOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FileWordOutlined,
  FullscreenExitOutlined,
  FullscreenOutlined,
  HistoryOutlined,
  LoadingOutlined,
  MinusOutlined,
  PaperClipOutlined,
  PlusOutlined,
  SearchOutlined,
  SendOutlined,
  SolutionOutlined,
  StopOutlined,
  TabletOutlined,
} from "@ant-design/icons"
import { App, Button, Empty, Input, Modal, Skeleton, Tag, Tooltip } from "antd"
import type { TextAreaRef } from "antd/es/input/TextArea"
import PlatformNotice from "@/components/shared/PlatformNotice"
import { BusinessMessageContent, stripLegacyAgentDetails } from "@/components/agent/BusinessMessageContent"
import { AGENT_PANEL_ID, AgentMark } from "@/components/agent/AgentEntryButton"
import { AgentWelcome } from "./AgentWelcome"
import { AgentClarification, readAgentClarification } from "./AgentClarification"
import type { AgentArtifact } from "@/components/agent/AutomationArtifacts"
import {
  archiveAgentSession,
  fetchAgentSession,
  fetchAgentSessions,
  resumeAgentRun,
  streamAgentMessage,
  type AgentAttachmentInput,
  type AgentChatData,
  type AgentMessage,
  type AgentProgress,
  type AgentReplyHandlers,
  type AgentRunProgress,
  type AgentSessionItem,
} from "@/lib/api/agent"
import { useAgentStore } from "@/stores/agent"
import { getAgentRun, type AgentRunDetail, type AgentSteeringStatus } from "@/lib/api/agentRuntime"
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

type ConversationProgress = AgentRunProgress & { initiallyOpen: boolean }

const progressIcons = {
  plan: SolutionOutlined,
  query: SearchOutlined,
  result: FileTextOutlined,
  review: FileSearchOutlined,
} satisfies Record<AgentProgress["stage"], typeof SearchOutlined>

const progressStatusLabels = {
  started: "进行中",
  completed: "已完成",
  failed: "失败",
} satisfies Record<NonNullable<AgentProgress["status"]>, string>

function latestProgressStep(steps: AgentProgress[]) {
  return steps.reduce<AgentProgress | undefined>(
    (latest, step) => (step.sequence ?? 0) >= (latest?.sequence ?? 0) ? step : latest,
    undefined,
  )
}

function replyIdFor(messageId: string) {
  return `${messageId}-reply`
}

function AgentDisclosureContent({ children, expanded, id }: {
  children: ReactNode
  expanded: boolean
  id?: string
}) {
  return (
    <div id={id} className="agent-disclosure" data-expanded={expanded} aria-hidden={!expanded || undefined}>
      <div className="agent-disclosure-content" inert={!expanded || undefined}>{children}</div>
    </div>
  )
}

function RunProgress({ run, active, hasReply }: {
  run: ConversationProgress
  active: boolean
  hasReply: boolean
}) {
  const panelId = useId()
  const [disclosure, setDisclosure] = useState<{ hasReply: boolean; open: boolean }>()
  const open = disclosure?.hasReply === hasReply ? disclosure.open : !hasReply && run.initiallyOpen
  const currentStep = active ? latestProgressStep(run.steps.filter((step) => step.status === "started")) : undefined
  const preview = (currentStep ?? latestProgressStep(run.steps))?.text
  const title = active ? "思考中" : "已思考"

  return (
    <div className="agent-run-progress" data-active={active || undefined}>
      <button
        type="button"
        className="agent-progress-toggle"
        aria-label={title}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setDisclosure({ hasReply, open: !open })}
      >
        <DownOutlined className="agent-progress-chevron" aria-hidden="true" />
        <span className="agent-progress-title">{title}</span>
        {!open && active && preview && (
          <>
            <span className="agent-progress-preview" data-running={Boolean(currentStep) || undefined} title={preview}>{preview}</span>
            {currentStep && <span className="agent-progress-pulse" aria-hidden="true" />}
          </>
        )}
      </button>
      <AgentDisclosureContent id={panelId} expanded={open}>
        <ol className="agent-progress-steps" role="list">
          {run.steps.map((step) => {
            const status = step.status
            const running = active && status === "started"
            const current = step === currentStep
            const label = status === "started" && !active ? "已开始" : status && progressStatusLabels[status]
            const Icon = status === "completed" ? CheckOutlined
              : status === "failed" ? CloseOutlined : progressIcons[step.stage]
            return (
              <li
                key={step.step_id}
                className="agent-progress-step"
                data-status={status}
                data-running={running || undefined}
                aria-current={current ? "step" : undefined}
              >
                <span className="agent-progress-step-icon" aria-hidden="true">
                  {running ? <span className="agent-progress-pulse" /> : <Icon />}
                </span>
                <span className="agent-progress-step-text">{step.text}</span>
                {label && <span className="agent-progress-step-status">{label}</span>}
              </li>
            )
          })}
        </ol>
      </AgentDisclosureContent>
    </div>
  )
}

type SubmittedMessage = {
  text: string
  attachments: SelectedAttachment[]
}

type InterruptedMessage = { input?: SubmittedMessage; reason: "stopped" | "failed" }
type SteeringEditor = { runId: string; version: number; text: string; key: string }


const messageAuthors: Record<AgentMessage["role"], string> = {
  user: "你",
  assistant: "Livzon 助手",
  system: "系统",
  tool: "工具",
}

export function getAgentStreamTimeoutMs(
  attachments: readonly Pick<AgentAttachmentInput, "content_type">[],
) {
  return attachments.some((attachment) => attachment.content_type.startsWith("image/"))
    ? DIRECT_VISION_STREAM_TIMEOUT_MS
    : AGENT_STREAM_TIMEOUT_MS
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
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

function MessageBubble({
  message,
  streaming = false,
  onCopyReply,
  onArtifactAction,
  onContinue,
  busy = false,
}: {
  message: AgentMessage
  streaming?: boolean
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
          ) : (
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
        </div>
      </div>
    </article>
  )
}

export type AgentPageSource = { path: string; name: string }

export function AgentFloatingAssistant({ page, sharePage = true, onSharePageChange }: {
  page?: AgentPageSource
  sharePage?: boolean
  onSharePageChange?: (enabled: boolean) => void
}) {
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
    input?: SubmittedMessage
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
  const [waitingRun, setWaitingRun] = useState<{ detail: AgentRunDetail; userMessageId: string } | null>(null)
  const [steeringStatus, setSteeringStatus] = useState<AgentSteeringStatus>("unavailable")
  const [steeringEditor, setSteeringEditor] = useState<SteeringEditor | null>(null)
  const [steeringBusy, setSteeringBusy] = useState(false)
  const [steeringError, setSteeringError] = useState("")
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState<{ message: string; retryList: boolean } | null>(null)
  const [restoringSessionId, setRestoringSessionId] = useState<string | null>(null)
  const [sessions, setSessions] = useState<AgentSessionItem[]>([])
  const [attachments, setAttachments] = useState<SelectedAttachment[]>([])
  const [attachmentReading, setAttachmentReading] = useState(false)
  const [fileDragActive, setFileDragActive] = useState(false)
  const [progressLabel, setProgressLabel] = useState<string | null>(null)
  const [runProgress, setRunProgress] = useState<Record<string, ConversationProgress>>({})
  const [interruptedMessage, setInterruptedMessage] = useState<InterruptedMessage | null>(null)
  const [showLatestButton, setShowLatestButton] = useState(false)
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
    loading,
    error,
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
    loadConversation,
    startNewConversation,
  } = useAgentStore()
  const streaming = streamingMessageId !== null
  const streamingReply = streaming ? messages.find((item) => item.id === streamingMessageId) : undefined
  const streamingProgress = streamingReply ? Object.values(runProgress).find(
    (run) => replyIdFor(run.message_id) === streamingMessageId,
  ) : undefined
  const latestStep = streamingProgress && latestProgressStep(streamingProgress.steps)
  const replyStarted = Boolean(streamingReply?.content.trim())
  const streamStatus = streamingReply && !waitingRun
    ? replyStarted
      ? "正在生成回复"
      : latestStep?.text ?? progressLabel
    : null
  const canStartNew = Boolean(sessionId || messages.length || draft.trim() || attachments.length || error)
  const conversationEmpty = messages.length === 0 && !loading && !error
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

  function scrollToLatestReply() {
    const body = scrollRef.current
    if (!body) return
    body.focus({ preventScroll: true })
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      followLatestReply()
      return
    }
    body.scrollTo({ top: body.scrollHeight, behavior: "smooth" })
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
  }, [messages, progressLabel, runProgress, interruptedMessage, error, attachments, expanded])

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
    updateMessage(pending.messageId, {
      ...pending.result.message,
      id: pending.result.message.id ?? pending.messageId,
    })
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
      historyRequestRef.current += 1
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current)
      }
      activeStreamRef.current?.controller.abort()
      resetStreamBuffer(true)
    }
  }, [resetStreamBuffer])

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
    setInterruptedMessage({ input: stream.input, reason: "stopped" })
    setStreamingMessageId(null)
    setLoading(false)
    setProgressLabel(null)
    composerRef.current?.focus({ preventScroll: true })
  }

  async function refreshSteeringEditor(editor?: SteeringEditor) {
    const stream = activeStreamRef.current
    if (!stream?.runId || (editor && editor.runId !== stream.runId)) {
      setSteeringError("任务已结束，无法提交补充指令。")
      return
    }
    const runId = stream.runId
    setSteeringBusy(true)
    setSteeringError("")
    try {
      const run = await getAgentRun(runId, stream.controller.signal)
      if (activeStreamRef.current !== stream) return
      const status = run.steering_status ?? "unavailable"
      setSteeringStatus(status)
      if (status === "available") {
        setSteeringEditor({
          runId, version: run.version, text: editor?.text ?? "",
          key: editor?.version === run.version ? editor.key : crypto.randomUUID(),
        })
      } else {
        const message = status === "pending" ? "上一条补充指令仍在等待处理。" : "当前任务已无法接收补充指令。"
        if (editor) setSteeringError(message)
        else toast.info(message)
      }
    } catch (err) {
      if (activeStreamRef.current === stream) {
        const message = getUserErrorMessage(err instanceof Error ? err.message : undefined, "无法读取任务状态")
        if (editor) setSteeringError(message)
        else toast.error(message)
      }
    } finally {
      setSteeringBusy(false)
    }
  }

  async function submitSteering() {
    const editor = steeringEditor
    if (!editor || !editor.text.trim() || steeringBusy) return
    if (activeStreamRef.current?.runId !== editor.runId) {
      setSteeringError("任务已结束，无法提交补充指令。")
      return
    }
    setSteeringBusy(true)
    setSteeringError("")
    try {
      const result = await steerAgentRun(editor.runId, {
        expected_version: editor.version, text: editor.text,
      }, editor.key)
      if (!result.ok) {
        setSteeringError(result.message)
        return
      }
      setSteeringEditor(null)
      toast.success("补充指令已提交")
    } catch {
      setSteeringError("暂未确认提交结果，请用原指令重试。")
    } finally {
      setSteeringBusy(false)
    }
  }

  async function requestRunCancellation(runId: string) {
    try {
      const result = await cancelAgentRun(runId, crypto.randomUUID())
      if (!result.ok) setError(result.message)
    } catch {
      setError("暂未确认停止结果。可重新打开此对话查看进展。")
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
    const input = interruptedMessage?.input
    if (!input) return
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
    setWaitingRun(null)
    setSteeringEditor(null)
    setAttachments([])
    const previousSessionId = sessionId
    startNewConversation()
    setRunProgress({})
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

  async function submit(text?: string, source: "conversation" | "artifact" = "conversation") {
    const submittedAttachments = text === undefined ? attachments : []
    const input = { text: text ?? draft, attachments: submittedAttachments }
    const content = input.text.trim() || (submittedAttachments.length ? "请分析这些附件" : "")
    if (!content || waitingRun || useAgentStore.getState().loading || attachmentReadInProgress.current) return
    const sharingPage = sharePage && page
    const pageRoot = sharingPage && source === "conversation" && window.location.pathname === sharingPage.path
      ? document.querySelector<HTMLElement>("main[data-agent-page]") : null
    const pageContext = sharingPage ? {
      ...(pageRoot?.dataset.agentPage === sharingPage.path
        ? buildAgentPageHint(window.location, pageRoot) : {}),
      read_only: true,
    } : undefined
    if (text === undefined) {
      setDraft("")
      setAttachments([])
    }
    composerRef.current?.focus({ preventScroll: true })
    const userMessageId = `stream-${++messageSequenceRef.current}-user`
    addMessage({
      id: userMessageId,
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
    await followReply(userMessageId, (handlers, signal) => streamAgentMessage({
      session_id: sessionId,
      message: content,
      context: {
        entry: "floating-assistant",
        ...(pageContext && { page_context: pageContext }),
      },
      attachments: submittedAttachments.map((attachment) => ({
        filename: attachment.filename,
        content_type: attachment.content_type,
        size: attachment.size,
        data_base64: attachment.data_base64,
      })),
    }, handlers, { signal }), { input })
  }

  async function followReply(
    userMessageId: string,
    readReply: (handlers: AgentReplyHandlers, signal: AbortSignal) => Promise<void>,
    { input, runId, initialProgress = [] }: {
      input?: SubmittedMessage
      runId?: string
      initialProgress?: AgentProgress[]
    },
  ) {
    const abortController = new AbortController()
    const assistantMessageId = replyIdFor(userMessageId)
    const activeStream: NonNullable<typeof activeStreamRef.current> = {
      controller: abortController, input, assistantMessageId, runId, cancelRequested: false,
    }
    activeStreamRef.current = activeStream
    followLatestReply()
    setLoading(true)
    setStreamingMessageId(assistantMessageId)
    setProgressLabel(runId ? "正在接续任务" : "正在接收请求")
    setInterruptedMessage(null)
    setWaitingRun(null)
    setSteeringStatus("unavailable")
    setError(null)
    let hasReceivedContent = false
    let doneFlushPromise: Promise<void> | null = null
    let streamTimedOut = false
    const streamTimeoutMs = input ? getAgentStreamTimeoutMs(input.attachments) : DIRECT_VISION_STREAM_TIMEOUT_MS
    const expireStream = () => {
      streamTimedOut = true
      abortController.abort()
    }
    let streamTimeoutId = window.setTimeout(expireStream, streamTimeoutMs)
    const seenSteps = new Map(initialProgress.map((step) => [step.step_id, step]))
    function renewStreamTimeout() {
      window.clearTimeout(streamTimeoutId)
      streamTimeoutId = window.setTimeout(expireStream, streamTimeoutMs)
    }
    resetStreamBuffer(true)
    const pendingReply = { id: assistantMessageId, role: "assistant" as const, content: "" }
    if (useAgentStore.getState().messages.some((message) => message.id === assistantMessageId)) {
      updateMessage(assistantMessageId, pendingReply)
    } else {
      addMessage(pendingReply)
    }
    try {
      await readReply(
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
            renewStreamTimeout()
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
          onRunProgress: (steps) => {
            const runId = activeStream.runId
            if (abortController.signal.aborted || !runId || !steps.length) return
            if (steps.some((step) => {
              const seen = seenSteps.get(step.step_id)
              return !seen || seen.status !== step.status || seen.sequence !== step.sequence
            })) {
              for (const step of steps) seenSteps.set(step.step_id, step)
              renewStreamTimeout()
            }
            setRunProgress((current) => ({
              ...current, [userMessageId]: {
                run_id: runId, message_id: userMessageId, steps, initiallyOpen: true,
              },
            }))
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
          onWaiting: (detail) => {
            if (!abortController.signal.aborted) setWaitingRun({ detail, userMessageId })
          },
          onSteeringStatus: (status) => {
            if (!abortController.signal.aborted) setSteeringStatus(status)
          },
          onDone: (result) => {
            if (abortController.signal.aborted) return
            setProgressLabel(null)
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
        abortController.signal,
      )
      if (doneFlushPromise) {
        await doneFlushPromise
      }
    } catch (err) {
      if (activeStreamRef.current?.controller !== abortController) return
      keepPartialReply(assistantMessageId)
      setInterruptedMessage({ input, reason: "failed" })
      setError(streamTimedOut
        ? `超过 ${Math.round(streamTimeoutMs / 1000)} 秒没有收到 Livzon Agent 新进展，已结束本次等待。`
        : getUserErrorMessage(
          err instanceof Error ? err.message : undefined,
          runId ? "无法接续请求，请重新打开此对话。" : "中枢助手请求失败",
        ))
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

  function continueCurrentRun() {
    if (!waitingRun || activeStreamRef.current) return
    const { detail, userMessageId } = waitingRun
    if (useAgentStore.getState().sessionId !== detail.session_id) return
    const initialProgress = runProgress[userMessageId]?.steps
    void followReply(userMessageId, (handlers, signal) => resumeAgentRun(
      detail, handlers, { signal, initialProgress },
    ), { runId: detail.id, initialProgress })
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
      const restoredMessages = (detail.messages ?? []) as AgentMessage[]
      const activeRun = detail.active_run
      const replySaved = activeRun && restoredMessages.some(
        (message) => message.role === "assistant" && message.metadata?.run_id === activeRun.id,
      )
      const initialProgress = detail.run_progress?.find((run) => run.run_id === activeRun?.id)?.steps
      loadConversation({
        sessionId: detail.session.id,
        messages: restoredMessages,
      })
      setRunProgress(Object.fromEntries((detail.run_progress ?? []).map(
        (run) => [run.message_id, { ...run, initiallyOpen: run.run_id === activeRun?.id && !replySaved }],
      )))
      setInterruptedMessage(null)
      setWaitingRun(null)
      setAttachments([])
      followLatestReply()
      returnToConversation()
      if (activeRun && !replySaved) {
        void followReply(activeRun.message_id, (handlers, signal) => resumeAgentRun(
          activeRun, handlers, { signal, initialProgress },
        ), { runId: activeRun.id, initialProgress })
      }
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
    void submit(prompt, "artifact")
  }

  if (!open || minimized) return null

  return (
    <section
      id={AGENT_PANEL_ID}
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

      {steeringEditor && (
        <Modal
          open
          title="补充指令"
          okText="提交补充"
          cancelText="取消"
          confirmLoading={steeringBusy}
          okButtonProps={{ disabled: !steeringEditor.text.trim() }}
          onCancel={() => { if (!steeringBusy) setSteeringEditor(null) }}
          onOk={() => void submitSteering()}
        >
          <Input.TextArea
            aria-label="补充指令"
            autoSize={{ minRows: 3, maxRows: 6 }}
            maxLength={1000}
            placeholder="例如，只核对一号车间的数据"
            disabled={steeringBusy}
            value={steeringEditor.text}
            onChange={(event) => setSteeringEditor({
              ...steeringEditor, text: event.target.value, key: crypto.randomUUID(),
            })}
          />
          {steeringError && (
            <div className="mt-2">
              <PlatformNotice
                type="error"
                showRulesLink={false}
                title={steeringError}
                action={(
                  <Button type="link" loading={steeringBusy} onClick={() => void refreshSteeringEditor(steeringEditor)}>
                    刷新任务状态
                  </Button>
                )}
              />
            </div>
          )}
        </Modal>
      )}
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
        <span role="status" className="sr-only">{streamStatus}</span>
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
                const progress = message.id ? runProgress[message.id] : undefined
                const previous = messages[index - 1]
                const next = messages[index + 1]
                const replyFor = message.role === "assistant" && previous?.role === "user" ? previous.id : undefined
                const key = replyFor ? replyIdFor(replyFor) : message.id ?? `${message.role}-${index}`
                const preparing = isGenerating && !message.content.trim()
                const showProgressLabel = preparing && !streamingProgress && !waitingRun && progressLabel
                const bubble = !preparing && (
                  <MessageBubble
                    message={message}
                    streaming={isGenerating}
                    onCopyReply={(content) => void copyReply(content)}
                    onArtifactAction={handleArtifactAction}
                    onContinue={index === messages.length - 1 ? (text) => void submit(text) : undefined}
                    busy={loading || attachmentReading}
                  />
                )
                if (message.role === "assistant") {
                  return (
                    <AgentDisclosureContent key={key} expanded={!preparing || Boolean(showProgressLabel)}>
                      {bubble}
                      {showProgressLabel && (
                        <div className="agent-reply-progress" aria-hidden="true">
                          <span className="agent-progress-pulse" />
                          <span>{showProgressLabel}</span>
                        </div>
                      )}
                    </AgentDisclosureContent>
                  )
                }
                return (
                  <Fragment key={key}>
                    {bubble}
                    {progress && (
                      <RunProgress
                        key={progress.run_id}
                        run={progress}
                        active={progress === streamingProgress && !replyStarted && !waitingRun}
                        hasReply={next?.role === "assistant" && Boolean(next.content.trim())}
                      />
                    )}
                  </Fragment>
                )
              })}
              {waitingRun && !loading && (
                <AgentRunInteraction
                  key={waitingRun.detail.interaction?.id}
                  run={waitingRun.detail}
                  onResolved={continueCurrentRun}
                />
              )}
              {interruptedMessage?.reason === "stopped" && (
                <div className="agent-interrupted-reply">
                  <span role="status">已停止生成</span>
                  {interruptedMessage.input && (
                    <Button size="small" type="text" onClick={restoreInterruptedMessage}>恢复上次输入</Button>
                  )}
                </div>
              )}
              {error && (
                <PlatformNotice
                  type="error"
                  showRulesLink={false}
                  title={error}
                  action={interruptedMessage?.reason === "failed" && interruptedMessage.input && (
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
              onClick={scrollToLatestReply}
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
          {page && sharePage && (
            <PlatformNotice
              className="agent-page-sharing"
              role="status"
              type="info"
              surface="custom"
              showRulesLink={false}
              title={<span className="agent-page-sharing-copy">
                <span>正在共享{" "}</span>
                <strong className="agent-page-sharing-name" title={page.name}>{page.name}</strong>
                <span className="agent-page-sharing-mode">{" "}只读</span>
              </span>}
              action={<Button
                className="agent-page-sharing-dismiss"
                type="text"
                size="small"
                aria-label="停止共享当前页面"
                icon={<CloseOutlined aria-hidden="true" />}
                onClick={() => {
                  onSharePageChange?.(false)
                  composerRef.current?.focus({ preventScroll: true })
                }}
              />}
            />
          )}
          <Input.TextArea
            ref={composerRef}
            className="agent-composer-input"
            aria-label="中枢助手输入框"
            aria-keyshortcuts="Enter Shift+Enter"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            autoSize={{ minRows: 2, maxRows: 5 }}
            placeholder={page && sharePage ? "询问当前页面的数据…" : "输入问题，或描述要办理的事项…"}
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
            {page && !sharePage && (
              <Button
                className="agent-attach-button"
                type="text"
                icon={<TabletOutlined aria-hidden="true" />}
                onClick={() => {
                  onSharePageChange?.(true)
                  composerRef.current?.focus({ preventScroll: true })
                }}
              >
                共享当前页面
              </Button>
            )}
            <div className="agent-composer-actions">
              {!loading && (
                <span className="agent-composer-hint" aria-hidden="true">
                  <kbd>Enter</kbd> 发送 <span>·</span> <kbd>Shift + Enter</kbd> 换行
                </span>
              )}
              {streaming ? (
                <>
                  {steeringStatus === "available" && (
                    <Button loading={steeringBusy} onClick={() => void refreshSteeringEditor()}>补充指令</Button>
                  )}
                  <Button className="agent-stop-button" icon={<StopOutlined aria-hidden="true" />} onClick={stopStreaming}>
                    停止生成
                  </Button>
                </>
              ) : (
                <Button
                  className="agent-send-button"
                  type="primary"
                  icon={<SendOutlined aria-hidden="true" />}
                  disabled={(!draft.trim() && attachments.length === 0) || loading || attachmentReading || Boolean(waitingRun)}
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
