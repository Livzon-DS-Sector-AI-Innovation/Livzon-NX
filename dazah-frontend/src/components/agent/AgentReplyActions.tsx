import { CommentOutlined, CopyOutlined, DislikeOutlined, LikeOutlined, ReloadOutlined } from "@ant-design/icons"
import { Button, Tooltip } from "antd"

const feedback = [
  { label: "有帮助", icon: LikeOutlined, draft: "上一条回复对我有帮助，希望后续回答保留这样的表达方式。" },
  { label: "需要改进", icon: DislikeOutlined, draft: "上一条回复需要改进，请重新核对以下内容：" },
]

export function AgentReplyActions({ onCopy, onRegenerate, onDraft }: {
  onCopy: () => void
  onRegenerate?: () => void
  onDraft?: (text: string) => void
}) {
  return (
    <div role="group" aria-label="回复操作" className="agent-reply-actions">
      <Tooltip title="复制回复" trigger={["hover", "focus"]}>
        <Button type="text" aria-label="复制回复" icon={<CopyOutlined aria-hidden="true" />} onClick={onCopy} />
      </Tooltip>
      {onRegenerate && (
        <>
          <Tooltip title="根据已有对话重新生成，保留原回复" trigger={["hover", "focus"]}>
            <Button type="text" aria-label="重新生成" icon={<ReloadOutlined aria-hidden="true" />} onClick={onRegenerate} />
          </Tooltip>
          {feedback.map(({ label, draft, icon: Icon }) => (
            <Tooltip key={label} title={onDraft ? `${label}，填写反馈草稿` : "请先处理输入框中的内容"} trigger={["hover", "focus"]}>
              <Button type="text" aria-label={label} disabled={!onDraft}
                icon={<Icon aria-hidden="true" />} onClick={() => onDraft?.(draft)} />
            </Tooltip>
          ))}
          <Button type="text" className="agent-follow-up" aria-label="继续追问"
            icon={<CommentOutlined aria-hidden="true" />} disabled={!onDraft}
            onClick={() => onDraft?.("针对上一条回复，我想进一步了解")}>
            继续追问
          </Button>
        </>
      )}
    </div>
  )
}
