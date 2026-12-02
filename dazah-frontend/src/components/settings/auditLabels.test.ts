import { describe, expect, it } from 'vitest'
import { auditActionLabel, auditRequestLabel, auditRiskLabel, auditStatusLabel, auditToolLabel } from './auditLabels'

describe('audit presentation labels', () => {
  it('names permission, automation, Feishu and business actions in Chinese', () => {
    expect(auditActionLabel('rbac_user_roles_updated')).toBe('修改用户角色')
    expect(auditActionLabel('list_agent_automation_runs')).toBe('查询自动化运行记录')
    expect(auditActionLabel('base.record.update')).toBe('修改飞书多维表格记录')
    expect(auditActionLabel('production_line_status_set')).toBe('设置生产线状态')
  })

  it('keeps unknown action and request descriptions readable in Chinese', () => {
    expect(auditActionLabel('update_quality_item', 'quality')).toBe('记录质量管理操作')
    expect(auditActionLabel('unknown_event')).toBe('其他已记录操作')
    expect(auditRequestLabel({ operation: 'unknown_agent_query', resource_type: 'agent', method: 'GET' })).toBe('查询智能助手信息')
  })

  it('distinguishes legacy attempts and the new Feishu deletion results', () => {
    expect(auditActionLabel('feishu_record_deleted')).toBe('发起飞书删除（旧记录）')
    expect(auditActionLabel('feishu_record_delete_requested')).toBe('发起飞书记录删除')
    expect(auditActionLabel('feishu_record_delete_result')).toBe('记录飞书删除结果')
    expect(auditActionLabel('change_action_plan_deleted')).toBe('删除本地变更计划')
    expect(auditActionLabel('capa_plan_track_deleted')).toBe('删除本地CAPA计划跟踪')
    expect(auditStatusLabel('requested')).toBe('已发起')
    expect(auditStatusLabel('unknown')).toBe('待核对')
  })

  it('names tool calls, statuses and risks in Chinese', () => {
    expect(auditToolLabel('quality.list_deviations')).toBe('查询偏差记录')
    expect(auditToolLabel('agent.run_automation')).toBe('立即运行自动化')
    expect(auditToolLabel('quality.unrecognized')).toBe('执行质量管理工具')
    expect(auditStatusLabel('failed')).toBe('失败')
    expect(auditRiskLabel('high')).toBe('高风险')
  })
})
