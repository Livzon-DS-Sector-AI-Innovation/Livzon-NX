import { notFound } from 'next/navigation'
import { Result } from 'antd'
import { fetchValidationAuditDetailServer } from '@/actions/validation-audit'
import { ValidationAuditDetailClient } from '@/components/registration/validation-audit'

export const dynamic = 'force-dynamic'

export default async function ValidationAuditDetailPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  const { id } = await params
  const response = await fetchValidationAuditDetailServer(id)
  if (!response.ok) return <Result status="error" title="无法加载审核详情" subTitle={response.message} />
  if (!response.data?.data) {
    notFound()
  }
  const { task, files, issues, report } = response.data.data
  return (
    <ValidationAuditDetailClient
      key={task.id}
      task={task}
      initialFiles={files}
      initialIssues={issues}
      initialReport={report}
    />
  )
}
