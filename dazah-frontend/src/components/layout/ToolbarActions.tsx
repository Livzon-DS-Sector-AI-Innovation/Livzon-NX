'use client'

import { useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { User } from '@/types/user'
import { AgentEntryButton } from '@/components/agent/AgentEntryButton'
import { FeedbackEntry } from './FeedbackEntry'

export function ToolbarActions({ user }: { user: User }) {
  const [client] = useState(() => new QueryClient())
  return <QueryClientProvider client={client}>
    <FeedbackEntry user={user} />
    <AgentEntryButton />
  </QueryClientProvider>
}
