'use client'

import { useState, useSyncExternalStore } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { User } from '@/types/user'
import { AgentEntryButton } from '@/components/agent/AgentEntryButton'
import { FeedbackEntry } from './FeedbackEntry'

const subscribe = () => () => {}
const clientReady = () => true
const serverReady = () => false

export function ToolbarActions({ user }: { user: User }) {
  const [client] = useState(() => new QueryClient())
  const ready = useSyncExternalStore(subscribe, clientReady, serverReady)
  return <QueryClientProvider client={client}>
    <FeedbackEntry user={user} ready={ready} />
    <AgentEntryButton />
  </QueryClientProvider>
}
