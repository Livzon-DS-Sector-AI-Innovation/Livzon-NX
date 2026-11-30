import { useEffect, useState } from "react"
import { AgentMark } from "./AgentEntryButton"

const MINUTE_MS = 60_000

function getGreeting(hour: number) {
  if (hour < 5 || hour >= 18) return { chinese: "晚上好", english: "Good evening" }
  if (hour < 12) return { chinese: "早上好", english: "Good morning" }
  if (hour < 14) return { chinese: "中午好", english: "Good afternoon" }
  return { chinese: "下午好", english: "Good afternoon" }
}

export function AgentWelcome() {
  const [hour, setHour] = useState(() => new Date().getHours())
  const greeting = getGreeting(hour)

  useEffect(() => {
    let timer = scheduleRefresh()

    function scheduleRefresh() {
      return window.setTimeout(refreshGreeting, MINUTE_MS - Date.now() % MINUTE_MS)
    }

    function refreshGreeting() {
      window.clearTimeout(timer)
      setHour(new Date().getHours())
      timer = scheduleRefresh()
    }

    document.addEventListener("visibilitychange", refreshGreeting)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener("visibilitychange", refreshGreeting)
    }
  }, [])

  return (
    <div className="agent-welcome">
      <span className="agent-welcome-mark" aria-hidden="true"><AgentMark /></span>
      <h3><span>{greeting.chinese}，</span>今天想处理什么？</h3>
      <p lang="en">{greeting.english}. What would you like to work on today?</p>
    </div>
  )
}
