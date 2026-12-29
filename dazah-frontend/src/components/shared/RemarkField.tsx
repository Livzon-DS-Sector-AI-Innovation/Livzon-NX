import { Form, Input } from 'antd'

export function RemarkField({ rows = 2, placeholder }: { rows?: number; placeholder?: string }) {
  return (
    <Form.Item name="remark" label="备注">
      <Input.TextArea rows={rows} placeholder={placeholder} />
    </Form.Item>
  )
}
