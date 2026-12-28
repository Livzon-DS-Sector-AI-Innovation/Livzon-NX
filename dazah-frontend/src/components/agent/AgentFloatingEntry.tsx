"use client"

import dynamic from "next/dynamic"
import { useState } from "react"
import { useAgentStore } from "@/stores/agent"
import type { AgentPageSource } from "./AgentFloatingAssistant"

const LazyAgentFloatingAssistant = dynamic(
  () =>
    import("@/components/agent/AgentFloatingAssistant").then(
      (mod) => mod.AgentFloatingAssistant,
    ),
  {
    ssr: false,
    loading: () => (
      <div className="agent-window-overlay">
        <div className="agent-floating-assistant items-center justify-center text-[var(--color-steel)]" role="status">
          正在加载智能助手…
        </div>
      </div>
    ),
  },
)

export function AgentFloatingEntry({ page }: { page?: AgentPageSource }) {
  const open = useAgentStore((state) => state.open)
  const [sharePage, setSharePage] = useState(true)
  return open ? <LazyAgentFloatingAssistant page={page} sharePage={sharePage} onSharePageChange={setSharePage} /> : null
}
