import {
  AuditOutlined,
  ClockCircleOutlined,
  FileTextOutlined,
  MessageOutlined,
  SafetyCertificateOutlined,
  ToolOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { IMPERSONATION_SETTINGS_PATH } from '@/lib/impersonation'

export const permissionSections = [
  { key: 'roles', label: '角色与授权', views: ['/system/roles', '/system/user-roles', '/system/dept-roles'] },
  { key: 'checks', label: '权限检查', views: [IMPERSONATION_SETTINGS_PATH, '/system/permission-verification'] },
] as const

export const agentSections = [
  { key: 'runtime', label: '运行与接入', views: ['overview', 'module-coverage'] },
  { key: 'identity', label: '身份与授权', views: ['authorizations'] },
  { key: 'capabilities', label: '能力与诊断', views: ['tools', 'trace'] },
] as const

export const taskSections = [
  { key: 'tasks', label: '任务管理', views: ['automation', 'scheduled'] },
  { key: 'requests', label: '填写请求', views: ['interactions'] },
] as const

export const auditGroups = [
  {
    key: 'operations', label: '用户操作', description: '查看平台用户的操作记录与处理结果。', icon: UserOutlined,
    views: [{ key: 'operations', label: '用户操作', icon: UserOutlined }],
  },
  {
    key: 'permissions', label: '权限与授权', description: '追踪权限变更及授权操作。', icon: SafetyCertificateOutlined,
    views: [{ key: 'permissions', label: '权限与授权', icon: SafetyCertificateOutlined }],
  },
  {
    key: 'livzon', label: 'Livzon助手', description: '查看助手对话、工具调用与自动化运行记录。', icon: MessageOutlined,
    views: [
      { key: 'conversations', label: '对话', icon: MessageOutlined },
      { key: 'tools', label: '工具执行', icon: ToolOutlined },
      { key: 'automations', label: '自动化版本与运行', icon: ClockCircleOutlined },
      { key: 'automation-access', label: '自动化访问记录', icon: FileTextOutlined },
    ],
  },
  {
    key: 'business', label: '业务与外部交互', description: '核查业务操作和外部平台交互记录。', icon: AuditOutlined,
    views: [
      { key: 'changes', label: '业务与平台记录', icon: FileTextOutlined },
      { key: 'feishu', label: '飞书交互', icon: MessageOutlined },
    ],
  },
] as const
