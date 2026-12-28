"use client"

import { useEffect, useRef, useState } from "react"
import { DownOutlined } from "@ant-design/icons"
import { Button, Dropdown } from "antd"
import { useAgentStore } from "@/stores/agent"

export const AGENT_PANEL_ID = "agent-assistant"

export function AgentMark() {
  return (
    <svg viewBox="0 0 32 32" fill="none" focusable="false" aria-hidden="true">
      <path d="m7 18 8-8 10 8-10 6-8-6Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="m15 10 0 14M7 18h18" stroke="currentColor" strokeWidth="1.2" opacity=".65" />
      <circle cx="7" cy="18" r="2" fill="currentColor" />
      <circle cx="15" cy="10" r="2" fill="currentColor" />
      <circle cx="25" cy="18" r="2" fill="currentColor" />
      <circle cx="15" cy="24" r="2" fill="currentColor" />
      <path d="M24 5v5m-2.5-2.5h5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  )
}

export function AgentEntryButton() {
  const visible = useAgentStore((state) => state.open && !state.minimized)
  const setOpen = useAgentStore((state) => state.setOpen)
  const desktopEntry = useRef<HTMLSpanElement>(null)
  const mobileEntry = useRef<HTMLSpanElement>(null)
  const wasVisible = useRef(false)
  const [moreOpen, setMoreOpen] = useState(false)
  const assistantIcon = <span className="agent-toolbar-mark" aria-hidden="true"><AgentMark /></span>

  useEffect(() => {
    if (wasVisible.current && !visible) {
      const entry = mobileEntry.current?.getClientRects().length ? mobileEntry : desktopEntry
      entry.current?.querySelector("button")?.focus()
    }
    wasVisible.current = visible
  }, [visible])

  function openAssistant() {
    if (visible) document.getElementById(AGENT_PANEL_ID)?.focus()
    else setOpen(true)
  }

  return (
    <>
      <span ref={desktopEntry} className="hidden min-[701px]:inline-flex">
        <Button
          type="text"
          className="agent-toolbar-entry"
          icon={assistantIcon}
          aria-label="智能助手"
          aria-haspopup="dialog"
          aria-expanded={visible}
          aria-controls={visible ? AGENT_PANEL_ID : undefined}
          onClick={openAssistant}
        >
          智能助手
        </Button>
      </span>
      <span ref={mobileEntry} className="inline-flex min-[701px]:hidden">
        <Dropdown
          trigger={["click"]}
          placement="bottomRight"
          open={moreOpen}
          onOpenChange={setMoreOpen}
          autoFocus
          menu={{
            items: [{ key: "assistant", label: "智能助手", icon: assistantIcon }],
            onClick: () => {
              setMoreOpen(false)
              openAssistant()
            },
          }}
        >
          <Button
            type="text"
            className="agent-toolbar-more"
            aria-label="更多工具"
            aria-haspopup="menu"
            aria-expanded={moreOpen}
            icon={<DownOutlined aria-hidden="true" />}
            iconPlacement="end"
          >
            更多工具
          </Button>
        </Dropdown>
      </span>
    </>
  )
}
