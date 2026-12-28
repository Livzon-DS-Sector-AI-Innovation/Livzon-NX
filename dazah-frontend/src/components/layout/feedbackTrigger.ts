import { createContext, type RefObject } from "react"

// Desktop and mobile settings menus share a single feedback dialog.
export const FeedbackTrigger = createContext<RefObject<(() => void) | null> | null>(null)
