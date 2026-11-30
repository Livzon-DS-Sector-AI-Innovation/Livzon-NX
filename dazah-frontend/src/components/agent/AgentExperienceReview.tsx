"use client"

import { useQuery } from "@tanstack/react-query"
import { App, Button, Empty, Space, Spin, Typography } from "antd"
import { useState } from "react"
import { decideAgentExperience } from "@/actions/agent-runtime"
import { listAgentExperiences, type AgentExperience } from "@/lib/api/agentRuntime"
import { unwrapServerActionResult } from "@/lib/server-action-result"
import { getUserErrorMessage } from "@/lib/user-error"
import type { components } from "@/types/generated/schema"

const labels = { pending: "待审核", approved: "已通过", withdrawn: "已撤回" }
type Choice = components["schemas"]["ExperienceDecision"]["choice"]

export function AgentExperienceReview() {
  const { modal } = App.useApp()
  const [page, setPage] = useState(0)
  const [busy, setBusy] = useState<string>()
  const [error, setError] = useState("")
  const list = useQuery({
    queryKey: ["agent-run-center", "experiences", page],
    queryFn: ({ signal }) => listAgentExperiences(page, signal),
  })

  async function decide(item: AgentExperience, choice: Choice) {
    setBusy(item.source_run_id)
    setError("")
    try {
      unwrapServerActionResult(await decideAgentExperience(item.source_run_id, {
        choice, revision: item.revision,
      }))
      await list.refetch()
    } catch (failure) {
      setError(getUserErrorMessage(
        failure instanceof Error ? failure.message : undefined, "经验操作未完成",
      ))
    } finally {
      setBusy(undefined)
    }
  }

  function confirm(item: AgentExperience, choice: Choice) {
    const approval = choice === "approve"
    const steps = item.steps.map(({ label }) => label).join("、")
    modal.confirm({
      title: approval ? "通过这条经验审核" : "撤回这条经验",
      content: approval
        ? `${item.owner_name}提交的“${steps}”将用于其后续匹配的查询任务。`
        : `${item.owner_name}提交的“${steps}”将停止复用，本条经验进入撤回状态。`,
      okText: approval ? "通过审核" : "确认撤回",
      cancelText: "返回",
      okButtonProps: { danger: !approval },
      onOk: () => decide(item, choice),
    })
  }

  return (
    <Space orientation="vertical" size="middle" style={{ width: "100%" }}>
      <Button loading={list.isFetching} onClick={() => { setError(""); void list.refetch() }}>
        刷新经验
      </Button>
      {(error || list.error) && (
        <Typography.Text type="danger" role="status">
          {error || getUserErrorMessage(list.error?.message, "无法读取经验")}
        </Typography.Text>
      )}
      {list.isPending ? <Spin /> : list.data?.items.length ? (
        <ul aria-label="经验列表" className="m-0 max-h-80 list-none space-y-3 overflow-y-auto p-0">
          {list.data.items.map((item) => (
            <li key={item.source_run_id}>
              <Space orientation="vertical" size={4} style={{ width: "100%" }}>
                <Space wrap>
                  <Typography.Text strong>{labels[item.status]}</Typography.Text>
                  <Typography.Text>{item.owner_name}</Typography.Text>
                  <Typography.Text type="secondary">
                    {new Date(item.updated_at).toLocaleString("zh-CN")}
                  </Typography.Text>
                </Space>
                <Typography.Text type="secondary" className="break-all">
                  来源任务 {item.source_run_id}
                </Typography.Text>
                <ol className="m-0 list-decimal pl-6">
                  {item.steps.map((step) => (
                    <li key={step.operation}><Typography.Text>{step.label}</Typography.Text></li>
                  ))}
                </ol>
                <Space wrap>
                  {item.can_approve && (
                    <Button disabled={Boolean(busy)} onClick={() => confirm(item, "approve")}>
                      通过审核
                    </Button>
                  )}
                  {item.can_withdraw && (
                    <Button danger autoInsertSpace={false} disabled={Boolean(busy)} onClick={() => confirm(item, "withdraw")}>
                      撤回
                    </Button>
                  )}
                </Space>
              </Space>
            </li>
          ))}
        </ul>
      ) : list.isError ? null : (
        <Empty description="暂无经验" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      )}
      {(page > 0 || list.data?.has_more) && (
        <Space>
          <Button disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</Button>
          <Typography.Text type="secondary">第 {page + 1} 页</Typography.Text>
          <Button disabled={!list.data?.has_more} onClick={() => setPage(page + 1)}>下一页</Button>
        </Space>
      )}
    </Space>
  )
}
