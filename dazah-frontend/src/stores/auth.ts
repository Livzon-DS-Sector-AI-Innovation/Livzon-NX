'use client'

import { create } from 'zustand'
import type { User } from '@/types/user'

export interface AuthUser {
  id: string
  name: string
  department?: User['department']
  role?: string
  roles?: string[]
  permissions?: string[]
  page_permissions?: User['page_permissions']
  page_permission_rollouts?: User['page_permission_rollouts']
  grant_version?: User['grant_version']
}

interface AuthState {
  user: AuthUser | null
  setUser: (user: AuthUser | null) => void
  clearUser: () => void
  hasPermission: (code: string) => boolean
  hasPagePermission: (pageKey: string, level: 'access' | 'query' | 'operate', sensitiveAction?: string) => boolean
}

/** Client display state only; backend authorization remains authoritative. */
export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  setUser: (user) => set({ user }),
  clearUser: () => set({ user: null }),
  hasPermission: (code) => {
    if (get().user?.role === 'admin') return true
    const permissions = get().user?.permissions ?? []
    return permissions.includes('*') || permissions.includes(code)
  },
  hasPagePermission: (pageKey, level, sensitiveAction) => {
    const user = get().user
    if (!user) return false
    if (user.role === 'admin') return true
    const grant = user.page_permissions?.find((item) => item.page_key === pageKey)
    return Boolean(grant?.permissions?.includes(level)
      && (!sensitiveAction || (grant.permissions.includes('operate') && grant.sensitive_actions?.includes(sensitiveAction))))
  },
}))
