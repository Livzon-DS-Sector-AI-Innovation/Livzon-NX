import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from 'react'

interface SettingsSegmentedItem {
  key: string
  label: string
}

interface SettingsSegmentedNavProps {
  tab: string
  ariaLabel: string
  items: readonly SettingsSegmentedItem[]
  activeKey: string
  onChange: (key: string) => void
  panelId: string
}

type Sections = SettingsSegmentedNavProps | null
const SectionsContext = createContext<Sections>(null)
const RegisterSections = createContext<((sections: Sections) => void) | null>(null)

export function SettingsSectionsProvider({ children }: { children: ReactNode }) {
  const [sections, setSections] = useState<Sections>(null)
  return (
    <RegisterSections.Provider value={setSections}>
      <SectionsContext.Provider value={sections}>{children}</SectionsContext.Provider>
    </RegisterSections.Provider>
  )
}

// Keep the selection and live counts owned by the page when the sidebar is hidden.
export default function SettingsSegmentedNav(props: SettingsSegmentedNavProps) {
  const register = useContext(RegisterSections)
  useLayoutEffect(() => {
    register?.(props)
    return () => register?.(null)
  }, [register, props])
  return null
}

export function useSettingsSections(tab: string) {
  const sections = useContext(SectionsContext)
  return sections?.tab === tab ? sections : null
}
