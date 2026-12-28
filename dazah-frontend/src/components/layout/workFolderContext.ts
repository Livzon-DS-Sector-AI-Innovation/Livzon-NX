import { createContext, useContext } from "react"
import type { Folder, Preferences, WorkPage } from "./workFolders"

export type Panel = "folders" | "manage" | "new" | "rename" | "delete" | "recent" | "add" | "search" | "reset"

export interface WorkFolders {
  pages: Map<string, WorkPage>
  current?: WorkPage
  folder: Folder
  prefs: Preferences
  visible: boolean
  show: (visible: boolean) => void
  panel: (panel: Panel | null, returnTo?: () => void) => void
  select: (index: number) => void
  moveFolder: (index: number, to: number) => void
  removeFolder: () => void
  edit: (patch: Partial<Folder>) => void
  create: (title: string) => void
  reset: () => void
  mark: (id: string) => void
  open: (id: string) => void
  back?: () => void
  forward?: () => void
  pending?: string
  moduleHref: (key: string) => string | undefined
  quick: (module: string, anchor: HTMLElement) => void
  dragging?: string
  waiting?: boolean
  slot?: number
}

export const FolderContext = createContext<WorkFolders | null>(null)
export const useWorkFolders = () => useContext(FolderContext)
