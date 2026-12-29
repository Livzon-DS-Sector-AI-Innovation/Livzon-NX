import type { ReactNode } from "react"
import { Modal } from "antd"
import { NavigationIcon } from "./NavigationIcon"
import { navigationFeedback } from "./NavigationFeedback"
import motion from "./WorkFolders.module.css"
import menu from "./NavigationProfile.module.css"

export function Row({ icon, title, hint }: { icon: string; title: string; hint?: string }) {
  return <>
    <NavigationIcon name={icon} />
    <span>{title}{hint && <small aria-hidden="true">{hint}</small>}</span>
    <NavigationIcon name="right" />
  </>
}

export function Instructions() {
  return <div className={menu.help}>
    <h3>切换业务模块</h3>
    <p>单击顶部模块可回到上次访问的页面。右键点击或在触屏上长按模块可打开快捷菜单。键盘聚焦模块后，按 ↓ 或 Shift + F10 打开，按 Esc 收起。</p>
    <h3>左侧导航</h3>
    <p>切换「模块菜单」和「工作夹」会保留当前页面。在工作夹中切换业务模块时，工作夹会保持打开。</p>
    <h3>跨模块收藏</h3>
    <p>点击书签可将页面加入或移出当前工作夹。也可将页面拖到「工作夹」上停留 0.4 秒，再拖到插入线处松开。拖到封面可放在末尾，按 Esc 可取消拖动。</p>
    <h3>整理工作夹</h3>
    <p>点击封面可切换或新建工作夹，拖动列表右侧的手柄调整工作夹顺序。在「整理当前工作夹」中也可拖动手柄调整页面顺序，或移除页面、重命名和删除工作夹。</p>
    <h3>搜索页面</h3>
    <p>按 Ctrl + K 或 ⌘ + K 搜索可访问的页面，使用上下方向键选择，按回车打开。</p>
  </div>
}

export function NavigationDialog({ title, icon, close, back, children, width = 444, bodyClass = menu.body }: {
  title: string
  icon: string
  close: () => void
  back?: () => void
  children: ReactNode
  width?: number
  bodyClass?: string
}) {
  return <Modal open centered width={width} footer={null} onCancel={close} closable={false}
    zIndex={1100} transitionName="" maskTransitionName=""
    classNames={{ container: `${motion.pop} ${menu.panel}`, mask: motion.backdrop, header: menu.header }}
    title={<div className={menu.title}>
      {back ? <button type="button" aria-label="返回上一级" title="返回上一级" className={menu.back} onClick={back}>
        <NavigationIcon name="left" />
      </button> : <NavigationIcon name={icon} />}
      <span>{title}</span>
      <button type="button" aria-label="关闭" onClick={close}><NavigationIcon name="close" /></button>
    </div>}>
    <div data-agent-private onClickCapture={navigationFeedback} className={bodyClass}>
      {children}
    </div>
  </Modal>
}
