'use client'

import { Card, Col, Input, Row, Tag, Typography } from 'antd'
import { FundOutlined, SafetyOutlined } from '@ant-design/icons'
import { canViewProductPhotos } from '@/lib/production-workbench'
import { useAuthStore } from '@/stores/auth'
import IpcPhotoLedger from '@/components/production/IpcPhotoLedger'
import {
  PRODUCTION_PAGE_KEYS, useIpcPhotoProducts, useProductionPermissions,
} from '@/components/production/useProductionPermissions'

const { Title, Text, Paragraph } = Typography

export default function QualityPage() {
  const { canOperate, canQuery, canSync, authorizationKey } = useProductionPermissions(PRODUCTION_PAGE_KEYS.shiftLogQuality)
  const products = useIpcPhotoProducts()
  const user = useAuthStore((state) => state.user)
  const operableProducts = products.filter(({ key }) => canViewProductPhotos(user, key, 'operate'))
    .map(({ key }) => key)
  return (
    <div className="p-6">
      <Title level={4}><FundOutlined className="mr-2" />中间体质控数据台账</Title>
      {canQuery && (
        <IpcPhotoLedger key={authorizationKey} canOperate={canOperate} operableProducts={operableProducts}
          canSync={canSync} products={products} />
      )}

      <Card className="mt-4" title={<span><SafetyOutlined className="mr-2" />无菌镜检</span>}>
        <Row gutter={24}>
          <Col span={12}>
            <Text strong style={{ fontSize: 14 }}>镜检情况</Text>
            <Input.TextArea
              rows={14}
              style={{ marginTop: 8, fontFamily: 'monospace', fontSize: 13 }}
              placeholder="填写镜检情况"
            />
          </Col>
          <Col span={12}>
            <Text strong style={{ fontSize: 14 }}>AI 归档总结</Text>
            <Tag color="default" className="ml-2">待开发</Tag>
            <Paragraph className="mt-3" type="secondary">AI 自动分析镜检结果，生成趋势报告和染菌预警归档</Paragraph>
            <ul style={{ color: 'var(--color-slate)', lineHeight: 2.2 }}>
              <li>批次镜检统计</li>
              <li>染菌率趋势</li>
              <li>异常批次标记</li>
              <li>放行建议</li>
            </ul>
          </Col>
        </Row>
      </Card>

    </div>
  )
}
