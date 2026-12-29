import { Menu, type MenuProps } from "antd"
import { NavigationGlass } from "./NavigationGlass"

interface NavigationMenuProps extends Pick<MenuProps, "items" | "openKeys" | "onOpenChange" | "onClick"> {
  entries: readonly { key: string; label: string }[]
  selectedKey?: string
  targetKey?: string
  bottomItems?: MenuProps["items"]
}

export function NavigationMenu({
  entries, selectedKey, targetKey, items, bottomItems, openKeys, onOpenChange, onClick,
}: NavigationMenuProps) {
  const menuProps = {
    mode: "inline",
    triggerSubMenuAction: "click",
    selectedKeys: selectedKey ? [selectedKey] : [],
    openKeys,
    onOpenChange,
    onClick,
    style: { borderInlineEnd: "none" },
  } satisfies MenuProps

  return <>
    <NavigationGlass axis="vertical" selection={targetKey} items={entries} />
    <Menu {...menuProps} items={items} className="sidebar-menu relative flex-1" />
    {bottomItems && bottomItems.length > 0 && (
      <div className="mt-auto border-t border-[var(--color-hairline-soft)] py-2">
        <Menu {...menuProps} items={bottomItems} className="sidebar-menu relative" />
      </div>
    )}
  </>
}
