import { useId, useState } from "react"
import { Button, Input, Radio, theme } from "antd"
import { z } from "zod"

const MAX_MESSAGE_LENGTH = 8000

function optionText(maxLength: number) {
  return z.string().trim().min(1).refine(
    (text) => Array.from(text).length <= maxLength && !/[\r\n]/.test(text),
  )
}

const optionSchema = z.object({
  title: optionText(60),
  description: optionText(240),
})

const clarificationSchema = z.object({
  summary: z.string().trim().min(1),
  options: z.array(optionSchema).length(3).refine((options) =>
    new Set(options.map(({ title }) => title.toLowerCase())).size === 3
    && new Set(options.map(({ description }) => description.toLowerCase())).size === 3,
  ),
})

export function readAgentClarification(value: unknown) {
  const result = clarificationSchema.safeParse(value)
  return result.success ? result.data : undefined
}

export function AgentClarification({
  options,
  busy,
  onContinue,
}: {
  options: z.infer<typeof optionSchema>[]
  busy: boolean
  onContinue?: (message: string) => void
}) {
  const { token: { controlHeight } } = theme.useToken()
  const lengthErrorId = useId()
  const [selectedTitle, setSelectedTitle] = useState<string>()
  const [draft, setDraft] = useState("")
  const selected = options.find((option) => option.title === selectedTitle)
  const blocked = busy || !onContinue
  const supplement = draft.trim()
  const selection = selected
    ? `我选择「${selected.title}」（${selected.description}），请按这个方向给出下一步方案。`
    : ""
  const confirmation = selection && supplement ? `${selection}\n补充要求：${supplement}` : selection
  const exceedsLimit = Array.from(confirmation).length > MAX_MESSAGE_LENGTH

  function submitDraft() {
    if (!busy && supplement) onContinue?.(supplement)
  }

  return (
    <section aria-label="推荐方案" className="mt-3 flex min-w-0 flex-col gap-3">
      <Radio.Group
        aria-label="选择推荐方案"
        style={{ display: "flex", flexDirection: "column", gap: 8 }}
        disabled={blocked}
        value={selectedTitle}
        onChange={(event) => setSelectedTitle(event.target.value)}
      >
        {options.map(({ title, description }) => (
          <Radio
            key={title}
            value={title}
            className="w-full min-w-0 rounded-lg border border-solid px-3 py-2 [overflow-wrap:anywhere]"
            style={{
              marginInlineEnd: 0,
              alignItems: "flex-start",
              borderColor: selectedTitle === title ? "var(--color-primary)" : "var(--color-border)",
              background: selectedTitle === title ? "var(--color-primary-soft)" : "var(--color-canvas)",
            }}
          >
            <span className="block font-medium text-[var(--color-text-primary)]">{title}</span>
            <span className="block text-sm text-[var(--color-text-secondary)]">{description}</span>
          </Radio>
        ))}
      </Radio.Group>
      {onContinue && (
        <>
          <div className="flex w-full min-w-0 gap-2">
            <Input
              aria-label="补充或重新描述需求"
              aria-describedby={exceedsLimit ? lengthErrorId : undefined}
              placeholder="补充或重新描述需求…"
              className="min-w-0 flex-1"
              style={{ height: controlHeight }}
              count={{ max: MAX_MESSAGE_LENGTH, strategy: (text) => Array.from(text).length,
                exceedFormatter: (text) => Array.from(text).slice(0, MAX_MESSAGE_LENGTH).join("") }}
              value={draft}
              disabled={blocked}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return
                event.preventDefault()
                submitDraft()
              }}
            />
            <Button
              className="shrink-0"
              style={{ height: controlHeight }}
              disabled={blocked || !supplement}
              onClick={submitDraft}
            >
              发送补充
            </Button>
          </div>
          {exceedsLimit && (
            <p id={lengthErrorId} className="text-xs text-[var(--color-error)]">
              方案和补充内容合计最多 {MAX_MESSAGE_LENGTH} 字。请缩短补充内容，或单独发送补充。
            </p>
          )}
          <Button
            block
            type="primary"
            disabled={!selected || blocked || exceedsLimit}
            onClick={() => onContinue(confirmation)}
          >
            选择此方案，查看下一步
          </Button>
        </>
      )}
    </section>
  )
}
