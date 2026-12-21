"use client"

import { getUserErrorMessage } from '@/lib/user-error'
import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react"
import { cancelAgentRun, steerAgentRun, summarizeAgentTitle } from "@/actions/agent-runtime"
import { AgentRunInteraction } from "./AgentRunInteraction"
import { AgentReplyActions } from "./AgentReplyActions"
import {
  ArrowDownOutlined,
  ArrowLeftOutlined,
  ArrowUpOutlined,
  CheckOutlined,
  CloseOutlined,
  DownOutlined,
  EditOutlined,
  FileExcelOutlined,
  FileImageOutlined,
  FileMarkdownOutlined,
  FilePdfOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FileWordOutlined,
  FullscreenExitOutlined,
  HistoryOutlined,
  BookOutlined,
  LoadingOutlined,
  MinusOutlined,
  PaperClipOutlined,
  PlusOutlined,
  SearchOutlined,
  SolutionOutlined,
  TabletOutlined,
} from "@ant-design/icons"
import { App, Button, Input, Modal, Tooltip } from "antd"
import type { TextAreaRef } from "antd/es/input/TextArea"
import PlatformNotice from "@/components/shared/PlatformNotice"
import { BusinessMessageContent, stripLegacyAgentDetails } from "@/components/agent/BusinessMessageContent"
import { AGENT_PANEL_ID, AgentMark } from "@/components/agent/AgentEntryButton"
import { AgentWelcome } from "./AgentWelcome"
import { AgentQuerySources } from "./AgentQuerySources"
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
  type AgentHistoryFilters,
} from "@/lib/api/agent"
import { useAgentStore } from "@/stores/agent"
import { getAgentRun, type AgentRunDetail, type AgentSteeringStatus } from "@/lib/api/agentRuntime"
import { useAuthStore } from "@/stores/auth"
import { currentPageHint } from "./pageContext"
import { AgentHistory } from "./AgentHistory"
import { AgentMemory, type SelectedReference } from "./AgentMemory"
import { AgentConversationFind } from "./AgentConversationFind"
import { AgentSharingScope, useAgentShortcuts } from "./AgentShortcuts"
import { AgentAttachmentPreview } from "./AgentAttachmentPreview"
import { useAgentWindow, useAssistantViewport } from "./AgentWindow"

const ASSISTANT_EXIT_ANIMATION_MS = 180
const AGENT_STREAM_TIMEOUT_MS = 90_000
const DIRECT_VISION_STREAM_TIMEOUT_MS = 300_000
const MAX_ATTACHMENT_COUNT = 5
const MAX_MESSAGE_LENGTH = 8000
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

function ExpandWindowIcon() {
  return (
    <svg
      width="20" height="20" viewBox="0 0 20 20" fill="none"
      stroke="var(--color-ink)" strokeWidth="2" strokeLinecap="round"
      aria-hidden="true" focusable="false"
    >
      <path d="M7 3H6a3 3 0 0 0-3 3v1 M13 3h1a3 3 0 0 1 3 3v1 M3 13v1a3 3 0 0 0 3 3h1 M17 13v1a3 3 0 0 1-3 3h-1" />
    </svg>
  )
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

const waitingWords = {
  plan: ["分析中…", "梳理中…", "推敲中…"],
  query: ["等待查询结果…", "查询进行中…"],
  review: ["核对中…", "梳理结果中…"],
  result: ["构思中…", "组织语言中…", "斟酌表述中…"],
  pending: ["处理中…", "思考中…", "仍在运行…"],
}

// Local animation only. A new event remounts the caption, never the stream.
function ProgressCaption({ text, phase, className }: {
  text: string
  phase?: keyof typeof waitingWords
  className: string
}) {
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    if (!phase) return
    const timer = window.setInterval(() => setTurn((value) => value + 1), 3000)
    return () => window.clearInterval(timer)
  }, [phase])
  const words = phase && waitingWords[phase]
  const label = words ? [text, ...words][turn % (words.length + 1)] : text
  return (
    <span className={className} data-running={phase ? true : undefined} title={text}>
      <span key={label} className="agent-progress-caption">{label}</span>
    </span>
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
  const latest = latestProgressStep(run.steps)
  if (!latest) return null
  const steps = active ? [latest] : [...run.steps].sort((a, b) => (a.sequence ?? 0) - (b.sequence ?? 0))
  const revision = [latest.step_id, latest.sequence, latest.status].join(":")
  const running = active && latest.status === "started"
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
        {active && open && !running && latest.status !== "failed"
          ? <ProgressCaption key={revision} className="agent-progress-title" text={title}
              phase={run.steps.some((item) => item.status === "started" && item.stage === "plan") ? "plan" : "pending"} />
          : <span className="agent-progress-title">{title}</span>}
        {!open && active && (
          <>
            <ProgressCaption key={revision} className="agent-progress-preview" text={latest.text}
              phase={running ? latest.stage : latest.status === "failed" ? undefined : "pending"} />
            {latest.status !== "failed" && <span className="agent-progress-pulse" aria-hidden="true" />}
          </>
        )}
      </button>
      <AgentDisclosureContent id={panelId} expanded={open}>
        <ol className="agent-progress-steps" role="list">
          {steps.map((step) => {
            const status = step.status
            const label = status === "started" && !active ? "已开始" : status && progressStatusLabels[status]
            const Icon = status === "completed" ? CheckOutlined
              : status === "failed" ? CloseOutlined : progressIcons[step.stage]
            return (
              <li
                key={step.step_id}
                className="agent-progress-step"
                data-status={status}
                data-running={running || undefined}
                aria-current={running ? "step" : undefined}
              >
                <span className="agent-progress-step-icon" aria-hidden="true">
                  {running ? <span className="agent-progress-pulse" /> : <Icon />}
                </span>
                {active
                  ? <ProgressCaption key={revision} className="agent-progress-step-text" text={step.text}
                      phase={open && running ? step.stage : undefined} />
                  : <span className="agent-progress-step-text">
                      {step.occurred_at && Number.isFinite(Date.parse(step.occurred_at)) && (
                        <time dateTime={step.occurred_at} title={new Date(step.occurred_at).toLocaleString()}>
                          {new Date(step.occurred_at).toLocaleTimeString("zh-CN", { hour12: false })}
                        </time>
                      )}
                      {step.text}
                    </span>}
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
  readOnly: boolean
  reference?: SelectedReference
}

type InterruptedMessage = {
  editText?: string
  input?: SubmittedMessage
  userMessageId: string
  runId?: string
  reason: "stopping" | "stopped" | "unknown" | "finished" | "failed"
}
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

type StoppedMessageEdit = {
  text?: string
  change: (text?: string) => void
  resend: (text: string) => void
}

function StoppedMessageEditor({ text, change, resend }: StoppedMessageEdit & { text: string }) {
  const lengthId = useId()
  const length = Array.from(text.trim()).length
  const tooLong = length > MAX_MESSAGE_LENGTH
  const disabled = !length || tooLong
  return (
    <div className="agent-message-editor">
      <Input.TextArea
        autoFocus
        autoSize={{ minRows: 2, maxRows: 8 }}
        aria-label="编辑已发送的消息"
        aria-keyshortcuts="Enter Shift+Enter Escape"
        aria-invalid={tooLong}
        aria-describedby={tooLong ? lengthId : undefined}
        value={text}
        onChange={event => change(event.target.value)}
        onKeyDown={event => {
          if (event.nativeEvent.isComposing || event.keyCode === 229) return
          if (event.key === "Escape") {
            event.preventDefault()
            change()
          } else if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault()
            if (!disabled) resend(text)
          }
        }}
      />
      {tooLong && (
        <div id={lengthId} role="status" className="text-xs text-[var(--color-error)]">
          已超出 {length - MAX_MESSAGE_LENGTH} 个字符
        </div>
      )}
      <div className="mt-2 flex flex-wrap justify-end gap-2">
        <Button size="small" onClick={() => change()}>取消编辑</Button>
        <Button size="small" type="primary" disabled={disabled} onClick={() => resend(text)}>重新发送</Button>
      </div>
    </div>
  )
}

function MessageBubble({
  message,
  edit,
  streaming = false,
  onCopyReply,
  onRegenerate,
  onArtifactAction,
  onContinue,
  onDraft,
  busy = false,
}: {
  message: AgentMessage
  edit?: StoppedMessageEdit
  streaming?: boolean
  onCopyReply: (content: string) => void
  onRegenerate?: () => void
  onArtifactAction?: (artifact: AgentArtifact) => void
  onContinue?: (message: string) => void
  onDraft?: (message: string) => void
  busy?: boolean
}) {
  const isUser = message.role === "user"
  const editButton = useRef<HTMLButtonElement>(null)
  const wasEditing = useRef(false)
  const editing = edit?.text !== undefined
  useLayoutEffect(() => {
    if (wasEditing.current && !editing) editButton.current?.focus()
    wasEditing.current = editing
  }, [editing])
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
              {edit?.text !== undefined
                ? <StoppedMessageEditor {...edit} text={edit.text} />
                : <div className="whitespace-pre-wrap break-words">{message.content}</div>}
            </div>
          ) : (
            <>
              <BusinessMessageContent
                content={clarification?.summary ?? message.content}
                metadata={message.metadata}
                streaming={streaming}
                onArtifactAction={onArtifactAction}
              />
              {message.role === "assistant" && !streaming && (
                <AgentQuerySources value={message.metadata?.query_sources} onDraft={clarification ? undefined : onDraft} />
              )}
              {clarification && (
                <AgentClarification options={clarification.options} busy={busy} onContinue={onContinue} />
              )}
            </>
          )}
        </div>
        {isUser && edit && !editing && (
          <div className="mt-1 flex justify-end">
            <Button ref={editButton} type="text" size="small" icon={<EditOutlined aria-hidden="true" />}
              onClick={() => edit.change(message.content)}>编辑消息</Button>
          </div>
        )}
        {message.role === "assistant" && !streaming && message.content.trim() && (
          <AgentReplyActions
            onCopy={() => onCopyReply(clarification?.summary ?? message.content)}
            onRegenerate={clarification ? undefined : onRegenerate}
            onDraft={onDraft}
          />
        )}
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
  const readingRef = useRef<HTMLDivElement>(null)
  const findOrigin = useRef<HTMLElement | null>(null)
  const [finding, setFinding] = useState(false)
  const [unreadReply, setUnreadReply] = useState(false)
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
    userMessageId: string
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
  const [memoryEditor, setMemoryEditor] = useState<string>()
  const [reference, setReference] = useState<SelectedReference>()
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState<{ message: string; retryList: boolean } | null>(null)
  const [restoringSessionId, setRestoringSessionId] = useState<string | null>(null)
  const [sessions, setSessions] = useState<AgentSessionItem[]>([])
  const [historyTotal, setHistoryTotal] = useState(0)
  const titleRequests = useRef(new Set<string>())
  const [summarizing, setSummarizing] = useState<Set<string>>(new Set())
  const generatedTitles = useRef(new Map<string, string>())
  const [nextHistory, setNextHistory] = useState<{ page: number; size: number }>()
  const [attachments, setAttachments] = useState<SelectedAttachment[]>([])
  const [preview, setPreview] = useState<SelectedAttachment>()
  const userId = useAuthStore(state => state.user?.id)
  const panel = useAgentWindow(userId)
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
  useAssistantViewport(panelRef, open && !minimized)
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
  const draftLength = Array.from(draft.trim()).length
  const exceedsLimit = draftLength > MAX_MESSAGE_LENGTH
  const stopping = interruptedMessage?.reason === "stopping"
  const editingMessage = interruptedMessage?.editText !== undefined
  const lengthId = useId()
  const latestStateId = useId()
  const prepareDraft = draft || loading || waitingRun || attachmentReading ? undefined : (text: string) => {
    setDraft(text)
    composerRef.current?.focus({ preventScroll: true })
  }
  const attachmentInputDisabled = loading || attachmentReading || attachments.length >= MAX_ATTACHMENT_COUNT
  const canDropAttachments = !historyOpen && !closing && !attachmentInputDisabled
  const shortcuts = useAgentShortcuts({
    composer: composerRef, draft, setDraft, page: sharePage ? page : undefined, attachments,
    disabled: historyOpen || minimized || loading || editingMessage || !!waitingRun || attachmentReading,
  })

  useEffect(() => {
    if (historyOpen) historyHeadingRef.current?.focus()
  }, [historyOpen])

  useEffect(() => {
    if (open && !minimized) panelRef.current?.focus()
  }, [open, minimized])

  function openFind(origin: HTMLElement) {
    if (finding) {
      const field = panelRef.current?.querySelector<HTMLInputElement>(".agent-find input")
      field?.focus({ preventScroll: true })
      field?.select()
      return
    }
    findOrigin.current = origin
    setFinding(true)
  }

  useLayoutEffect(() => {
    if (finding) return
    const origin = findOrigin.current
    findOrigin.current = null
    if (!origin || historyOpen || !open || minimized || closing || conversationEmpty) return
    const target = origin.isConnected && !origin.matches(":disabled") ? origin : scrollRef.current
    target?.focus({ preventScroll: true })
  }, [finding, historyOpen, open, minimized, closing, conversationEmpty])

  const trackConversationScroll = useCallback((element: HTMLDivElement) => {
    if (element.clientHeight === 0) return
    const distance = element.scrollHeight - element.clientHeight
    const followsLatest = distance - element.scrollTop <= 40
    const bar = readingRef.current
    if (bar) {
      bar.hidden = distance <= 40
      const read = (element.scrollTop + element.clientHeight) / element.scrollHeight
      bar.style.transform = "scaleX(" + Math.min(1, Math.max(0, read)) + ")"
    }
    scrollPositionRef.current = { followsLatest, top: element.scrollTop }
    setShowLatestButton(!followsLatest)
    if (followsLatest) setUnreadReply(false)
  }, [])

  function followLatestReply() {
    findOrigin.current = null
    setFinding(false)
    setUnreadReply(false)
    scrollPositionRef.current = { followsLatest: true, top: 0 }
    setShowLatestButton(false)
    const body = scrollRef.current
    if (body) body.scrollTop = body.scrollHeight
  }

  function scrollToLatestReply() {
    const body = scrollRef.current
    if (!body) return
    findOrigin.current = null
    setFinding(false)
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
    if (conversationEmpty) {
      body.scrollTop = 0
      return
    }
    const position = scrollPositionRef.current
    body.scrollTop = position.followsLatest ? body.scrollHeight : position.top
  }, [open, minimized, historyOpen, conversationEmpty])

  useLayoutEffect(() => {
    const body = scrollRef.current
    if (!body || conversationEmpty) return
    if (scrollPositionRef.current.followsLatest) body.scrollTop = body.scrollHeight
  }, [messages, progressLabel, runProgress, interruptedMessage, error, attachments, expanded, conversationEmpty])

  useEffect(() => {
    const body = scrollRef.current
    if (!body || !open || minimized || historyOpen || conversationEmpty || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(() => {
      if (scrollPositionRef.current.followsLatest) body.scrollTop = body.scrollHeight
      trackConversationScroll(body)
    })
    observer.observe(body)
    const transcript = body.querySelector(".agent-transcript")
    if (transcript) observer.observe(transcript)
    return () => observer.disconnect()
  }, [open, minimized, historyOpen, conversationEmpty, trackConversationScroll])

  const clearStreamTimer = useCallback(() => {
    if (streamTimerRef.current !== null) {
      window.clearTimeout(streamTimerRef.current)
      streamTimerRef.current = null
    }
  }, [])

  async function summarizeTitle(id: string, manual = false) {
    if (titleRequests.current.has(id) || generatedTitles.current.has(id)) return
    titleRequests.current.add(id)
    setSummarizing(new Set(titleRequests.current))
    try {
      const response = await summarizeAgentTitle(id)
      if (!response.ok) {
        if (manual) toast.error(response.message)
        return
      }
      generatedTitles.current.set(id, response.data)
      setSessions(items => items.map(item => item.id === id && !item.title_customized
        ? { ...item, title: response.data, title_generated: true } : item))
    } catch {
      if (manual) toast.error("标题生成失败，已保留原标题")
    } finally {
      titleRequests.current.delete(id)
      setSummarizing(new Set(titleRequests.current))
    }
  }

  function completePendingStreamDone() {
    const pending = pendingStreamDoneRef.current
    if (!pending || streamBufferRef.current) return
    if (!scrollPositionRef.current.followsLatest && pending.result.message.content.trim()) setUnreadReply(true)
    setSessionId(pending.result.session_id)
    if (pending.result.message.id && pending.result.message.content.trim()
      && useAgentStore.getState().messages.filter(item => item.role === "user").length === 1) {
      void summarizeTitle(pending.result.session_id)
    }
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
    setFinding(false)
    panel.setFullscreen(false)
    shortcuts.close()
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
    activeStreamRef.current = null
    keepPartialReply(stream.assistantMessageId)
    setInterruptedMessage({
      input: stream.input, userMessageId: stream.userMessageId, runId: stream.runId, reason: "stopping",
    })
    if (stream.runId) void requestRunCancellation(stream.runId, stream.userMessageId)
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

  async function requestRunCancellation(runId: string, userMessageId: string) {
    let reason: InterruptedMessage["reason"] = "unknown"
    try {
      const result = await cancelAgentRun(runId, crypto.randomUUID())
      if (result.ok && result.data.id === runId) {
        if (result.data.status === "cancelled") reason = "stopped"
        else if (["completed", "failed"].includes(result.data.status)) reason = "finished"
      }
    } catch {
      // A lost response cannot establish whether the server cancelled this run.
    }
    setInterruptedMessage((current) => current?.userMessageId === userMessageId && current.reason === "stopping"
      ? { ...current, runId, reason } : current)
  }

  function reconnectReply({ runId, userMessageId }: InterruptedMessage) {
    if (!runId || activeStreamRef.current) return
    const initialProgress = runProgress[userMessageId]?.steps
    void followReply(userMessageId, (handlers, signal) => resumeAgentRun(
      { id: runId }, handlers, { signal, initialProgress },
    ), { runId, initialProgress })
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
      setReference(input.reference)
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
    setReference(undefined)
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

  function handleHistoryDeleted(ids: string[]) {
    if (reference && ids.includes(reference.sessionId)) setReference(undefined)
    for (const id of ids) generatedTitles.current.delete(id)
    const current = useAgentStore.getState()
    if (!current.sessionId || !ids.includes(current.sessionId)) return
    // Detach the deleted thread without discarding unsent text or attachments.
    startNewConversation()
    setDraft(current.draft)
    setRunProgress({})
    setInterruptedMessage(null)
    setWaitingRun(null)
    setSteeringEditor(null)
    followLatestReply()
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

  async function submit(text?: string, source: "conversation" | "artifact" | "regenerate" | "edit" = "conversation") {
    if (editingMessage !== (source === "edit")) return
    const original = source === "edit" ? interruptedMessage?.input : undefined
    const submittedAttachments = text === undefined ? attachments : original?.attachments ?? []
    const content = (text ?? draft).trim() || (submittedAttachments.length ? "请分析这些附件" : "")
    if (!content || Array.from(content).length > MAX_MESSAGE_LENGTH || waitingRun || stopping ||
      useAgentStore.getState().loading || attachmentReadInProgress.current) return
    if (source === "conversation" && text === undefined && !submittedAttachments.length) {
      const remember = content.match(/^(?:请)?记住[：:]\s*(.+)$/u)
      if (remember || /^\/memory(?:\s|$)/iu.test(content) ||
        /^(?:查看我的记忆|查看记忆状态|你记得什么|你记住了什么)[？?。]?$/u.test(content)) {
        if (!remember) setDraft("")
        setMemoryEditor(remember?.[1] ?? "")
        return
      }
    }
    const sharingPage = sharePage && page
    // A rewrite uses history only. Do not replay the original command, files or live page.
    const pageContext = source === "regenerate" ? { read_only: true } : sharingPage ? {
      ...((source === "conversation" || source === "edit") && currentPageHint(sharingPage.path)),
      read_only: true,
    } : original?.readOnly ? { read_only: true } : undefined
    const quote = text === undefined ? reference : original?.reference
    const input = {
      text: text ?? draft, attachments: submittedAttachments, readOnly: Boolean(pageContext),
      reference: quote,
    }
    if (text === undefined) {
      setReference(undefined)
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
      ...(quote && { personal_context: { skip_memory: false, reference_message_id: quote.message_id } }),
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
      controller: abortController, input, assistantMessageId, userMessageId, runId, cancelRequested: false,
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
              if (activeStream.cancelRequested) void requestRunCancellation(data.run_id, userMessageId)
            }
            const stoppedHere = activeStream.cancelRequested && useAgentStore.getState().messages.some(
              item => item.id === userMessageId,
            )
            if ((!abortController.signal.aborted || stoppedHere) && data.session_id) setSessionId(data.session_id)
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
      setInterruptedMessage({ input, userMessageId, runId: activeStream.runId, reason: "failed" })
      setError(streamTimedOut
        ? `超过 ${Math.round(streamTimeoutMs / 1000)} 秒没有收到 Livzon Agent 新进展，已结束本次等待。`
        : getUserErrorMessage(
          err instanceof Error ? err.message : undefined,
          runId ? "无法接续请求，请重新打开此对话。" : "中枢助手请求失败",
        ))
    } finally {
      if (activeStream.cancelRequested && !activeStream.runId) {
        setInterruptedMessage((current) => current?.userMessageId === userMessageId && current.reason === "stopping"
          ? { ...current, reason: "unknown" } : current)
      }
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
    setHistoryError(null)
    setRestoringSessionId(null)
  }

  function returnToConversation() {
    closeHistory()
    window.requestAnimationFrame(() => composerRef.current?.focus({ preventScroll: true }))
  }

  async function openHistory(more?: { page: number; size: number }, filters: AgentHistoryFilters = {}) {
    setFinding(false)
    const request = ++historyRequestRef.current
    if (!more) {
      setSessions([])
      setNextHistory(undefined)
    }
    setHistoryOpen(true)
    setHistoryLoading(true)
    setHistoryError(null)
    try {
      const result = Object.keys(filters).length
        ? await fetchAgentSessions(more?.page ?? 1, more?.size ?? 20, filters)
        : more ? await fetchAgentSessions(more.page, more.size) : await fetchAgentSessions()
      if (historyRequestRef.current !== request) return
      setHistoryTotal(result.total)
      const items = (result.items ?? []).map(item => {
        const title = generatedTitles.current.get(item.id)
        return title && !item.title_generated && !item.title_customized ? { ...item, title, title_generated: true } : item
      })
      setSessions((previous) => {
        const combined = more ? [...previous, ...items] : items
        return [...new Map(combined.map((item) => [item.id, item])).values()]
      })
      setNextHistory(items.length && result.page_size > 0 && result.page >= (more?.page ?? 1) && result.page * result.page_size < result.total
        ? { page: result.page + 1, size: result.page_size } : undefined)
    } catch (err) {
      if (historyRequestRef.current === request) {
        setHistoryError({
          message: getUserErrorMessage(err instanceof Error ? err.message : "加载历史会话失败", "加载历史会话失败"),
          retryList: !more,
        })
      }
    } finally {
      if (historyRequestRef.current === request) setHistoryLoading(false)
    }
  }

  async function restoreSession(id: string) {
    const request = ++historyRequestRef.current
    setHistoryLoading(false)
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
      const refreshing = id === useAgentStore.getState().sessionId
      const previousDraft = useAgentStore.getState().draft
      loadConversation({
        sessionId: detail.session.id,
        messages: restoredMessages,
      })
      setRunProgress(Object.fromEntries((detail.run_progress ?? []).map(
        (run) => [run.message_id, { ...run, initiallyOpen: run.run_id === activeRun?.id && !replySaved }],
      )))
      setInterruptedMessage(null)
      setWaitingRun(null)
      if (refreshing) setDraft(previousDraft)
      else {
        setAttachments([])
        setReference(undefined)
      }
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
      style={panel.style}
      aria-label="Livzon助手"
      tabIndex={-1}
      className={[
        "agent-floating-assistant",
        panel.className,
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
        if (event.nativeEvent.isComposing || event.keyCode === 229 || event.defaultPrevented ||
          !(event.target instanceof HTMLElement) || !event.currentTarget.contains(event.target)) return
        if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase() === "f") {
          const historySearch = panelRef.current?.querySelector<HTMLInputElement>(".agent-history input")
          if (historyOpen && historySearch) {
            historySearch.focus()
            historySearch.select()
          } else if (!historyOpen && messages.length) openFind(event.target)
          else return
          event.preventDefault()
          event.stopPropagation()
          return
        }
        if (event.key !== "Escape") return
        event.stopPropagation()
        if (finding) setFinding(false)
        else if (panel.fullscreen) panel.setFullscreen(false)
        else if (historyOpen) returnToConversation()
        else hideAssistant()
      }}
    >
      {!expanded && !panel.fullscreen && panel.handle}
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
          {!historyOpen && messages.length > 0 && (
            <Tooltip title="查找当前对话 (Ctrl / ⌘ + F)" trigger={["hover", "focus"]}>
              <Button type="text" className="agent-window-action agent-find-toggle"
                aria-label="查找当前对话" aria-keyshortcuts="Control+f Meta+f" aria-expanded={finding}
                icon={<SearchOutlined />} onClick={event => finding ? setFinding(false) : openFind(event.currentTarget)} />
            </Tooltip>
          )}
          {expanded ? panel.screenButton : panel.sideButton}
          {!panel.fullscreen && (
            <Tooltip title={expanded ? "还原窗口" : "放大窗口"} trigger={["hover", "focus"]}>
              <Button
                className="agent-window-action agent-expand-action"
                aria-label={expanded ? "还原窗口" : "放大窗口"}
                type="text"
                icon={expanded ? <FullscreenExitOutlined /> : <ExpandWindowIcon />}
                onClick={() => setExpanded(!expanded)}
              />
            </Tooltip>
          )}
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
            count={{ max: 1000, strategy: (text) => Array.from(text).length,
              exceedFormatter: (text) => Array.from(text).slice(0, 1000).join("") }}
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
            <AgentHistory
              key={userId} sessions={sessions} currentId={sessionId} total={historyTotal}
              summarizing={summarizing} onSummarize={id => void summarizeTitle(id, true)}
              restoring={restoringSessionId} loading={historyLoading} error={historyError}
              onDeleted={handleHistoryDeleted}
              onReference={waitingRun || editingMessage ? undefined : value => {
                setReference(value)
                returnToConversation()
              }}
              onSearch={filters => void openHistory(undefined, filters)}
              onMore={nextHistory ? filters => void openHistory(nextHistory, filters) : undefined}
              onOpen={id => id === sessionId ? void restoreSession(id) : confirmDiscardDraft(() => restoreSession(id))}
            />
          </div>
        </div>
      ) : null}
      {finding && !historyOpen && <AgentConversationFind transcript={scrollRef} onClose={() => setFinding(false)} />}
      <div className="agent-conversation-workspace" hidden={historyOpen}>
        {!conversationEmpty && <div ref={readingRef} className="agent-reading-progress" aria-hidden="true" hidden />}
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
            <AgentWelcome
              sharing={Boolean(page && sharePage)}
              withFiles={attachments.length > 0}
              onDraft={prepareDraft}
            />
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
                    edit={message.role === "user" && interruptedMessage?.reason === "stopped"
                      && interruptedMessage.userMessageId === message.id
                      && (interruptedMessage.input || !attachmentDescriptors(message.metadata).length)
                      ? {
                          text: interruptedMessage.editText,
                          change: editText => setInterruptedMessage({ ...interruptedMessage, editText }),
                          resend: text => void submit(text, "edit"),
                        } : undefined}
                    streaming={isGenerating}
                    onCopyReply={(content) => void copyReply(content)}
                    onRegenerate={index === messages.length - 1 && sessionId && !loading && !waitingRun
                      && !interruptedMessage && !attachmentReading && !error
                      ? () => void submit("请根据已有对话重新回答上一个问题，保留已核实的事实，不重复执行业务操作。", "regenerate")
                      : undefined}
                    onArtifactAction={handleArtifactAction}
                    onContinue={index === messages.length - 1 ? (text) => void submit(text) : undefined}
                    onDraft={index === messages.length - 1 && !attachments.length && sessionId ? prepareDraft : undefined}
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
                          <ProgressCaption key={showProgressLabel} className="agent-progress-preview" text={showProgressLabel} phase="pending" />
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
                  key={`${waitingRun.detail.id}:${waitingRun.detail.interaction?.id}:${waitingRun.detail.interaction?.revision}`}
                  run={waitingRun.detail}
                  onRevised={detail => setWaitingRun(previous => previous?.detail === waitingRun.detail
                    ? { ...previous, detail } : previous)}
                  onResolved={continueCurrentRun}
                />
              )}
              {interruptedMessage && interruptedMessage.reason !== "failed" && (
                <div className="agent-interrupted-reply">
                  <span role="status">{{
                    stopping: "正在停止…", stopped: "已停止生成", unknown: "停止结果待核实", finished: "任务已结束",
                  }[interruptedMessage.reason]}</span>
                  {interruptedMessage.runId && ["unknown", "finished"].includes(interruptedMessage.reason) && (
                    <Button size="small" type="text" onClick={() => reconnectReply(interruptedMessage)}>
                      {interruptedMessage.reason === "finished" ? "查看任务结果" : "刷新任务状态"}
                    </Button>
                  )}
                  {interruptedMessage.reason === "stopped" && interruptedMessage.input && !editingMessage && (
                    <Button size="small" type="text" onClick={restoreInterruptedMessage}>恢复上次输入</Button>
                  )}
                </div>
              )}
              {error && (
                <PlatformNotice
                  type="error"
                  showRulesLink={false}
                  title={error}
                  action={interruptedMessage?.reason === "failed" && (interruptedMessage.runId ? (
                    <Button size="small" onClick={() => reconnectReply(interruptedMessage)}>重新连接</Button>
                  ) : interruptedMessage.input && (
                    <Button size="small" onClick={restoreInterruptedMessage}>恢复上次输入</Button>
                  ))}
                />
              )}
            </div>
          )}
        </div>
        {showLatestButton && !conversationEmpty && (
          <div className="agent-latest-reply">
            <Button
              aria-label="回到最新"
              aria-describedby={streaming || unreadReply ? latestStateId : undefined}
              icon={<ArrowDownOutlined aria-hidden="true" />}
              onClick={scrollToLatestReply}
            >
              <span>回到最新</span>
              {(streaming || unreadReply) && <span id={latestStateId} className="agent-latest-state" key={streaming ? "active" : "done"}>
                {streaming ? "生成中" : "新回复"}
              </span>}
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
                  <button type="button" className="agent-attachment-details" aria-label={"预览附件 " + attachment.filename}
                    onClick={() => setPreview(attachment)}>
                    <span className="agent-attachment-name" title={attachment.filename}>{attachment.filename}</span>
                    <span className="agent-attachment-size">{formatFileSize(attachment.size)}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        {preview && attachments.includes(preview) && (
          <AgentAttachmentPreview file={preview} close={() => setPreview(undefined)} />
        )}
        <div className="agent-composer">
          {shortcuts.popup}
          {memoryEditor !== undefined && <AgentMemory key={userId} initial={memoryEditor}
            onClose={() => { setMemoryEditor(undefined); composerRef.current?.focus() }}
            onAdded={() => { if (memoryEditor) setDraft("") }} />}
          {reference && <div className="agent-reference-chip">
            <span title={reference.title + " · " + reference.text}>只读引用 · {reference.text}</span>
            <Button type="text" size="small" aria-label="移除历史引用" icon={<CloseOutlined />}
              onClick={() => setReference(undefined)} />
          </div>}
          {page && sharePage && (
            <PlatformNotice
              className="agent-page-sharing"
              role="status"
              type="info"
              surface="custom"
              showRulesLink={false}
              title={<AgentSharingScope key={page.path} page={page} />}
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
            aria-invalid={exceedsLimit}
            aria-describedby={exceedsLimit ? lengthId : undefined}
            aria-keyshortcuts="Enter Shift+Enter"
            {...shortcuts.inputProps}
            value={draft}
            onChange={(event) => shortcuts.change(event.target)}
            onBlur={shortcuts.close}
            onClick={shortcuts.close}
            autoSize={{ minRows: 2, maxRows: 6 }}
            onPaste={(event) => {
              const files = event.clipboardData?.files
              if (!files?.length || attachmentInputDisabled || !Array.from(files).every(file => file.type.startsWith("image/"))) return
              event.preventDefault()
              void handleAttachmentSelection(files)
            }}
            placeholder={page && sharePage ? "询问当前页面的数据…" : "输入问题，或描述要办理的事项…"}
            onKeyDown={(event) => {
              if (shortcuts.keyDown(event)) return
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault()
                submit()
              }
            }}
          />
          {exceedsLimit && (
            <div id={lengthId} role="status" className="px-3 text-xs text-[var(--color-error)]">
              已超出 {draftLength - MAX_MESSAGE_LENGTH} 个字符，单次最多 {MAX_MESSAGE_LENGTH} 个字符
            </div>
          )}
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
            {shortcuts.buttons}
            <Button type="text" className="agent-attach-button" aria-label="个人记忆" title="个人记忆"
              icon={<BookOutlined />} disabled={loading || editingMessage} onClick={() => setMemoryEditor("")}>
              {(!page || sharePage) && "记忆"}
            </Button>
            <div className="agent-composer-actions">
              {streaming ? (
                <>
                  {steeringStatus === "available" && (
                    <Button loading={steeringBusy} onClick={() => void refreshSteeringEditor()}>补充指令</Button>
                  )}
                  <Tooltip title="停止生成" trigger={["hover", "focus"]}>
                    <Button className="agent-stop-button" shape="circle" type="primary" onClick={stopStreaming}>
                      <span aria-hidden="true" className="agent-stop-square" />
                      <span className="sr-only">停止生成</span>
                    </Button>
                  </Tooltip>
                </>
              ) : (
                <Tooltip title="Enter 发送，Shift + Enter 换行" trigger={["hover", "focus"]}>
                  <Button
                    className="agent-send-button"
                    type="primary"
                    shape="circle"
                    icon={<ArrowUpOutlined aria-hidden="true" />}
                    disabled={exceedsLimit || (!draftLength && attachments.length === 0) || loading || stopping || editingMessage || attachmentReading || Boolean(waitingRun)}
                    onClick={() => submit()}
                  >
                    <span className="sr-only">发送</span>
                  </Button>
                </Tooltip>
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
