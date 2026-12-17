import { useEffect, useState } from "react"
import {
  ArrowUpOutlined, AuditOutlined, BarChartOutlined, CompassOutlined,
  FileSearchOutlined, FileTextOutlined, PartitionOutlined, ReadOutlined,
} from "@ant-design/icons"
import { AgentMark } from "./AgentEntryButton"

const MINUTE_MS = 60_000

function getGreeting(hour: number) {
  if (hour < 5 || hour >= 18) return "晚上好"
  if (hour < 12) return "早上好"
  if (hour < 14) return "中午好"
  return "下午好"
}

export function suggestionList(sharing: boolean, withFiles: boolean) {
  const overview = {
    icon: ReadOutlined, title: "概括当前页面", detail: "关键数据与筛选条件",
    text: "请概括当前页面的关键数据，列出可见的筛选条件和需要进一步核实的内容。",
  }
  const explore = {
    icon: CompassOutlined, title: "查看可用能力", detail: "可查询和办理的事项",
    text: "根据我当前的权限，可以查询哪些数据、办理哪些事项？请按业务模块举例。",
  }
  if (withFiles) return [
    { icon: FileSearchOutlined, title: "提取附件要点", detail: "关键数据、日期与出处",
      text: "请按附件整理关键数据、日期和待办事项，并标明各项出处。" },
    { icon: AuditOutlined, title: "核对缺失与冲突", detail: "定位差异和缺失项",
      text: "请核对附件中的缺失项和前后不一致的数据，标明位置与核对依据。" },
    sharing ? { icon: PartitionOutlined, title: "对照当前页面", detail: "比对页面与附件记录",
      text: "请把附件与当前页面的同类记录逐项对照，列出差异与无法比对的项目。" }
      : { icon: PartitionOutlined, title: "整理跟进清单", detail: "负责人、期限与待确认项",
        text: "根据附件整理跟进清单，分开列出已明确的负责人、期限和待确认项。" },
    { icon: FileTextOutlined, title: "起草附件摘要", detail: "整理成简短汇报",
      text: "请依据这些附件起草一份简报，分列结论、依据和待核实事项，标注附件来源。" },
  ]
  return [
    sharing ? overview : explore,
    sharing ? {
      icon: AuditOutlined, title: "查找异常与遗漏", detail: "重复记录与缺失字段",
      text: "请核对当前页面中异常、重复或缺失的记录，标明依据。",
    } : {
      icon: BarChartOutlined, title: "查询业务数据", detail: "按范围汇总业务记录",
      text: "请先询问我要查询的业务模块和时间范围，再按我的权限汇总记录并说明来源。",
    },
    { icon: PartitionOutlined, title: "整理核对清单", detail: "按优先级安排下一步",
      text: sharing ? "请根据当前页面整理核对清单，按优先级列出核对对象、依据和下一步。"
        : "请帮我整理一份业务核对清单，先向我确认核对对象和范围。" },
    { icon: FileTextOutlined, title: "起草工作报告", detail: "进展、问题与后续计划",
      text: sharing ? "请根据当前页面起草一份工作报告，分列进展、问题和后续计划，标注待核实项。"
        : "请先向我确认报告主题、汇报对象与时间范围，再帮我起草一份工作报告。" },
  ]
}

export function AgentWelcome({ sharing = false, withFiles = false, onDraft }: {
  sharing?: boolean
  withFiles?: boolean
  onDraft?: (text: string) => void
}) {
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
      <div className="agent-welcome-signal" aria-hidden="true">
        <svg viewBox="0 0 360 84" fill="none">
          {Array.from({ length: 15 }, (_, i) => (
            <path
              key={i}
              d={`M0 ${48 + i} C65 ${-36 + 6 * i} 105 ${126 - 6 * i} 180 42 S295 ${120 - 6 * i} 360 ${36 - i}`}
              stroke={i < 8 ? "var(--color-primary)" : "var(--color-info)"}
              opacity={0.25 + i * 0.018}
              strokeWidth=".9"
            />
          ))}
        </svg>
        <span className="agent-welcome-mark"><AgentMark /></span>
      </div>
      <h3><span>{greeting}，</span>今天想处理什么？</h3>
      {onDraft && (
        <div className="agent-suggestions" role="group" aria-label="快捷提问">
          {suggestionList(sharing, withFiles).map(({ title, detail, text, icon: Icon }) => (
            <button key={title} type="button" aria-label={title} onClick={() => onDraft(text)}>
              <Icon aria-hidden="true" />
              <strong>{title}</strong>
              <span>{detail}</span>
              <ArrowUpOutlined aria-hidden="true" />
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
