'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { App, DatePicker, Form, Input, Modal, Select } from 'antd'
import type { Dayjs } from 'dayjs'
import dayjs from 'dayjs'
import { createScheduleAnomaly, updateScheduleAnomaly } from '@/actions/production'
import type {
  ScheduleAnomalyRecord,
  ScheduleAnomalyStage,
  ScheduleAnomalyType,
} from '@/types/production'

const { TextArea } = Input

export const ANOMALY_TYPE_OPTIONS: { value: ScheduleAnomalyType; label: string }[] = [
  { value: 'delayed', label: '延后' },
  { value: 'reduced', label: '减批' },
  { value: 'reseeded', label: '补种' },
  { value: 'contamination', label: '染菌' },
  // 种子阶段登记「弃种」后，看板「批次实时状态」会把该批标红、批号划掉
  { value: 'abandoned', label: '弃种' },
  { value: 'other', label: '其他' },
]

export const ANOMALY_STAGE_OPTIONS: { value: ScheduleAnomalyStage; label: string }[] = [
  { value: 'seed', label: '种子' },
  { value: 'ferment', label: '发酵' },
  { value: 'turn', label: '倒罐' },
  { value: 'dump', label: '放罐' },
]

export interface AnomalyFormValues {
  /** 发生日期：登记的主键信息，必填 */
  event_date: Dayjs
  anomaly_type: ScheduleAnomalyType
  /** 批号、罐号、阶段选填 */
  batch_no?: string
  tank_no?: string
  stage?: ScheduleAnomalyStage
  reason: string
  remark?: string
}

interface FormModalProps {
  /** 当前产品代码（新登记时带上） */
  productCode: string
  /** 要修改的记录；为空表示新登记 */
  record?: ScheduleAnomalyRecord | null
  /** 新登记时的预填值（如从按日期汇总的"补录原因"、待确认的减批备注带入） */
  initialDate?: string | null
  initialBatchNo?: string | null
  initialStage?: ScheduleAnomalyStage | null
  initialTankNo?: string | null
  initialType?: ScheduleAnomalyType | null
  initialReason?: string | null
  /** 来源备注标识：从待确认的减批备注登记时带上，登记后该备注不再提示 */
  noteKey?: string | null
  /** 保存成功后回调（关闭弹窗并刷新列表由父组件负责） */
  onSaved: () => void | Promise<void>
}

/**
 * 排产异常登记 / 修改弹窗。
 * 以发生日期为主：日期、类型、原因必填，批号、罐号、阶段选填；
 * record 有值为修改（产品不可改），否则为新登记。
 * 弹窗关闭即销毁表单，每次打开都按 record 或预填值重新初始化，不残留上次输入。
 */
export default function ScheduleAnomalyFormModal({
  open,
  onCancel,
  ...formProps
}: FormModalProps & {
  open: boolean
  onCancel: () => void
}) {
  const [submitting, setSubmitting] = useState(false)
  const submitRef = useRef<() => void>(() => {})
  const registerSubmit = useCallback((submit: () => void) => {
    submitRef.current = submit
  }, [])
  const editing = formProps.record != null

  return (
    <Modal
      title={editing ? '修改异常' : '登记异常'}
      open={open}
      onCancel={onCancel}
      onOk={() => submitRef.current()}
      confirmLoading={submitting}
      okText={editing ? '保存' : '登记'}
      destroyOnHidden
    >
      <AnomalyForm
        {...formProps}
        registerSubmit={registerSubmit}
        onSubmittingChange={setSubmitting}
      />
    </Modal>
  )
}

function AnomalyForm({
  productCode,
  record = null,
  initialDate,
  initialBatchNo,
  initialStage,
  initialTankNo,
  initialType,
  initialReason,
  noteKey = null,
  registerSubmit,
  onSubmittingChange,
  onSaved,
}: FormModalProps & {
  registerSubmit: (submit: () => void) => void
  onSubmittingChange: (submitting: boolean) => void
}) {
  const { message } = App.useApp()
  const [form] = Form.useForm<AnomalyFormValues>()
  const editing = record !== null

  useEffect(() => {
    registerSubmit(() => form.submit())
  }, [form, registerSubmit])

  // 异常类型不设默认值，登记时必须明确选择（从待确认的备注带入时例外）
  const initialValues: Partial<AnomalyFormValues> = record
    ? {
        event_date: dayjs(record.event_date),
        anomaly_type: record.anomaly_type,
        batch_no: record.batch_no ?? undefined,
        tank_no: record.tank_no ?? undefined,
        stage: record.stage ?? undefined,
        reason: record.reason,
        remark: record.remark ?? undefined,
      }
    : {
        event_date: initialDate ? dayjs(initialDate) : dayjs(),
        batch_no: initialBatchNo ?? undefined,
        tank_no: initialTankNo ?? undefined,
        stage: initialStage ?? undefined,
        anomaly_type: initialType ?? undefined,
        reason: initialReason ?? undefined,
      }

  const handleSubmit = async (values: AnomalyFormValues) => {
    onSubmittingChange(true)
    try {
      const fields = {
        batch_no: values.batch_no?.trim() || null,
        tank_no: values.tank_no?.trim() || null,
        stage: values.stage ?? null,
        anomaly_type: values.anomaly_type,
        event_date: values.event_date.format('YYYY-MM-DD'),
        reason: values.reason.trim(),
        remark: values.remark?.trim() || null,
      }
      const response = editing
        ? await updateScheduleAnomaly(record.id, fields)
        : await createScheduleAnomaly({
            product_code: productCode,
            ...fields,
            note_key: noteKey,
          })
      if (response.code !== 200) {
        message.error(response.message || '保存失败，请重试')
        return
      }
      message.success(editing ? '异常已更新' : '异常已登记')
      await onSaved()
    } finally {
      onSubmittingChange(false)
    }
  }

  return (
    <Form
      form={form}
      layout="vertical"
      onFinish={handleSubmit}
      initialValues={initialValues}
    >
      <Form.Item
        name="event_date"
        label="发生日期"
        rules={[{ required: true, message: '请选择发生日期' }]}
      >
        <DatePicker style={{ width: '100%' }} />
      </Form.Item>
      <Form.Item
        name="anomaly_type"
        label="异常类型"
        rules={[{ required: true, message: '请选择异常类型' }]}
      >
        <Select options={ANOMALY_TYPE_OPTIONS} placeholder="请选择" />
      </Form.Item>
      <Form.Item name="stage" label="阶段（选填）">
        <Select
          allowClear
          options={ANOMALY_STAGE_OPTIONS}
          placeholder="如种子、发酵、放罐"
        />
      </Form.Item>
      <Form.Item
        name="batch_no"
        label="批号（选填）"
        rules={[{ max: 64, message: '批号不能超过 64 个字符' }]}
      >
        <Input placeholder="可写复合批号或只写编号，如 FA26314 / 26314" />
      </Form.Item>
      <Form.Item
        name="tank_no"
        label="罐号（选填）"
        rules={[{ max: 64, message: '罐号不能超过 64 个字符' }]}
      >
        <Input placeholder="如 302A" />
      </Form.Item>
      <Form.Item
        name="reason"
        label="原因"
        rules={[
          { required: true, message: '请填写原因' },
          { max: 255, message: '原因不能超过 255 个字符' },
        ]}
      >
        <TextArea rows={2} placeholder="为什么出现这个异常" />
      </Form.Item>
      <Form.Item
        name="remark"
        label="备注（选填）"
        rules={[{ max: 255, message: '备注不能超过 255 个字符' }]}
      >
        <TextArea rows={2} placeholder="补充说明" />
      </Form.Item>
    </Form>
  )
}
