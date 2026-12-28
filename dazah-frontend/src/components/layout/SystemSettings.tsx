"use client"

import { useContext, useState } from "react"
import { SettingOutlined } from "@ant-design/icons"
import { FeedbackTrigger } from "./feedbackTrigger"
import { AppearanceMenu } from "./AppearanceMenu"
import { Instructions, NavigationDialog, Row } from "./NavigationDialog"
import { useWorkFolders } from "./workFolderContext"
import styles from "./SystemSettings.module.css"

const palette = [
  ["导航选中", "柔紫", "#7450A3", "#C8ADF4"],
  ["工作夹收藏", "琥珀", "#8B540D", "#F2C27E"],
  ["待处理提醒", "珊瑚", "#A34856", "#F0A5A2"],
  ["页面底色", "中性灰", "#F4F3F1", "#1B1A1E"],
]

export function SystemSettings({ openAdmin, closeDrawer }: { openAdmin?: () => void; closeDrawer?: () => void }) {
  const [panel, setPanel] = useState<"settings" | "help" | null>(null)
  const feedback = useContext(FeedbackTrigger)
  const work = useWorkFolders()
  const close = () => setPanel(null)
  function openFolder(target: "manage" | "reset") {
    close()
    work?.panel(target, () => setPanel("settings"))
  }
  const help = panel === "help"
  return <>
    <button type="button" data-system-settings aria-label="系统设置" title="系统设置" aria-haspopup="dialog"
      aria-expanded={!!panel} className={styles.gear} onClick={() => setPanel("settings")}>
      <SettingOutlined aria-hidden style={{ fontSize: 16 }} />
    </button>
    {panel && <NavigationDialog title={help ? "操作说明" : "系统设置"} icon={help ? "help" : "settingsGear"}
      back={help ? () => setPanel("settings") : undefined} close={close}>
      {help ? <Instructions /> : <>
        <section className={styles.appearance}>
          <h3>外观模式</h3>
          <AppearanceMenu labelled />
        </section>
        <hr />
        {openAdmin && <button type="button" onClick={() => {
          close()
          closeDrawer?.()
          openAdmin()
        }}>
          <Row icon="people" title="系统管理" />
        </button>}
        {work && <>
          <button type="button" onClick={() => openFolder("manage")}>
            <Row icon="folderOpen" title="整理当前工作夹" />
          </button>
          <button type="button" onClick={() => openFolder("reset")}>
            <Row icon="reset" title="恢复初始工作夹" />
          </button>
        </>}
        <button type="button" onClick={() => setPanel("help")}>
          <Row icon="help" title="操作说明" />
        </button>
        <button type="button" onClick={() => {
          close()
          closeDrawer?.()
          feedback?.current?.()
        }}>
          <Row icon="feedback" title="反馈" />
        </button>
        <hr />
        <section className={styles.palette}>
          <h3>主题配色</h3>
          <table aria-label="浅色与深色模式配色参考">
            <thead><tr><th scope="col">用途</th><th scope="col">浅色</th><th scope="col">深色</th></tr></thead>
            <tbody>{palette.map(([label, tone, light, dark]) => <tr key={label}>
              <th scope="row">{label}<small>{tone}</small></th>
              {[light, dark].map(color => <td key={color}>
                <span aria-hidden="true" style={{ backgroundColor: color }} /><code>{color}</code>
              </td>)}
            </tr>)}</tbody>
          </table>
        </section>
      </>}
    </NavigationDialog>}
  </>
}
