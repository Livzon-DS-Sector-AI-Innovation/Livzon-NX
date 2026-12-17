import { useEffect, useRef, useState, type CSSProperties, type RefObject } from "react"
import { BorderLeftOutlined, BorderRightOutlined, FullscreenOutlined, FullscreenExitOutlined } from "@ant-design/icons"
import { Button, Tooltip } from "antd"

const minWidth = 360
const defaults = { left: false, width: 480 }

// The on-screen keyboard can shrink the visual viewport without changing 100dvh.
export function useAssistantViewport(panel: RefObject<HTMLElement | null>, visible: boolean) {
  useEffect(() => {
    const element = panel.current
    const screen = window.visualViewport
    if (!visible || !element || !screen) return
    function reset() {
      element?.style.removeProperty("--agent-visible-height")
      element?.style.removeProperty("--agent-visible-top")
      element?.removeAttribute("data-compact")
    }
    function measure() {
      if (!element || !screen || window.innerWidth > 480 || screen.scale !== 1) return reset()
      const keyboardOpen = window.innerHeight - screen.height > 100
      element.toggleAttribute("data-compact", screen.height < 540)
      element.style.setProperty("--agent-visible-top", (screen.offsetTop + (keyboardOpen ? 0 : 64)) + "px")
      element.style.setProperty("--agent-visible-height", (screen.height - (keyboardOpen ? 0 : 64)) + "px")
    }
    measure()
    screen.addEventListener("resize", measure)
    screen.addEventListener("scroll", measure)
    window.addEventListener("resize", measure)
    return () => {
      screen.removeEventListener("resize", measure)
      screen.removeEventListener("scroll", measure)
      window.removeEventListener("resize", measure)
      reset()
    }
  }, [panel, visible])
}

function readLayout(key: string) {
  try {
    const cached = JSON.parse(localStorage.getItem(key) ?? "null")
    if (Number.isInteger(cached?.width) && cached.width >= minWidth && cached.width <= 1040) {
      return { left: cached.left === true, width: Number(cached.width) }
    }
  } catch { /* Fall back to the right edge. */ }
  return defaults
}

export function useAgentWindow(userId?: string) {
  const key = "agent-window:" + (userId ?? "default")
  const [layout, setLayout] = useState(() => ({ ...readLayout(key), key }))
  if (layout.key !== key) setLayout({ ...readLayout(key), key })
  const [fullscreen, setFullscreen] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [viewport, setViewport] = useState(() => window.innerWidth)
  const drag = useRef<{ start: number; width: number; id: number } | null>(null)
  const maximum = Math.max(minWidth, Math.min(1040, viewport - 48))
  const width = Math.min(layout.width, maximum)

  useEffect(() => {
    const resize = () => setViewport(window.innerWidth)
    window.addEventListener("resize", resize)
    return () => window.removeEventListener("resize", resize)
  }, [])
  useEffect(() => {
    if (dragging || !userId || layout.key !== key) return
    const { left, width } = layout
    try { localStorage.setItem(key, JSON.stringify({ left, width })) } catch { /* Optional preference. */ }
  }, [dragging, layout, key, userId])

  function resize(next: number) {
    setLayout({ ...layout, width: Math.round(Math.max(minWidth, Math.min(maximum, next))) })
  }

  const side = layout.left ? "靠右停放" : "靠左停放"
  const screen = fullscreen ? "退出全屏" : "全屏显示"
  const direction = layout.left ? 1 : -1
  return {
    fullscreen, setFullscreen,
    style: { "--agent-panel-width": width + "px" } as CSSProperties,
    className: [layout.left ? "agent-window-left" : "", fullscreen ? "agent-window-full" : "",
      dragging ? "agent-window-resizing" : ""].join(" "),
    sideButton: <Tooltip title={side} trigger={["hover", "focus"]}>
      <Button type="text" className="agent-window-action agent-layout-action" aria-label={side}
        icon={layout.left ? <BorderRightOutlined /> : <BorderLeftOutlined />}
        onClick={() => setLayout({ ...layout, left: !layout.left })} />
    </Tooltip>,
    screenButton: <Tooltip title={screen} trigger={["hover", "focus"]}>
      <Button type="text" className="agent-window-action agent-layout-action" aria-label={screen}
        icon={fullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
        onClick={() => setFullscreen(!fullscreen)} />
    </Tooltip>,
    handle: <div role="separator" className="agent-width-handle" tabIndex={0}
      aria-label="调节助手宽度" aria-orientation="vertical" aria-valuemin={minWidth}
      aria-valuemax={maximum} aria-valuenow={width} aria-valuetext={width + " 像素"}
      title="拖动调宽，双击恢复默认宽度"
      onDoubleClick={() => resize(defaults.width)}
      onPointerDown={event => {
        if (event.button !== 0 || !event.isPrimary) return
        event.currentTarget.setPointerCapture(event.pointerId)
        drag.current = { start: event.clientX, width, id: event.pointerId }
        setDragging(true)
      }}
      onPointerMove={event => {
        const from = drag.current
        if (from?.id === event.pointerId) resize(from.width + direction * (event.clientX - from.start))
      }}
      onLostPointerCapture={() => { drag.current = null; setDragging(false) }}
      onKeyDown={event => {
        const step = event.shiftKey ? 64 : 16
        const widths: Record<string, number> = { Home: minWidth, End: maximum,
          ArrowLeft: width - direction * step, ArrowRight: width + direction * step, Enter: defaults.width }
        if (!Object.hasOwn(widths, event.key)) return
        event.preventDefault()
        resize(widths[event.key])
      }} />,
  }
}
