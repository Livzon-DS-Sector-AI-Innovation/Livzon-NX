'use client'

import { useState } from 'react'
import { CloseOutlined, ExclamationCircleFilled } from '@ant-design/icons'
import { Button, Collapse, Flex, Popover, theme } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'

type HelpProps = { product: string; development?: boolean }

function sections({ product, development }: HelpProps) {
  return [
    {
      key: 'validity', label: '哪些操作会让原卡失效？',
      lines: [
        ['保留原卡', '重复保存相同配置、更新同一应用的密钥、调整推送时间或开关自动推送，都不会让已发的正式卡失效。'],
        ['原卡失效', '更换 App ID、更换或清空群 ID 后，原绑定发出的卡不能再提交。改回原设置也不能恢复。'],
        ['排产变动', '批次移除、计划放罐时间改变、同批多个放罐时间、停产、弃种或缺少排产时，不能用原卡填报。'],
        ['默认时刻', '修改后只影响依赖默认时刻且计划时间发生变化的批次。保存前请核对受影响批号。'],
      ],
    },
    {
      key: 'binding', label: '绑定与权限',
      lines: [
        ['按产品共用', '有权限的同事可查看和修改同一套设置。保存前核对产品、机器人和目标群，最近修改人及时间见窗口底部。'],
        ['绑定群聊', '将机器人加入目标群，填写对应应用的 App ID、App Secret 和群会话 ID。密钥不回显，同一应用留空沿用原密钥。'],
        ['检测连接', '保存后再检测。已连接表示机器人连接正常，群内收发和提交还需实际验证。'],
        ['提交权限', '填报人须用本人飞书账号绑定平台账号，并具有该产品的发酵产量录入权限。'],
      ],
    },
    {
      key: 'timing', label: '推送时间与放罐时刻',
      lines: [
        ['推送时间', '均按北京时间。留空时按计划放罐时间发卡，指定后在放罐当天定时发送，排产时间保持不变。'],
        ['默认放罐时刻', product === 'DR'
          ? '多拉菌素必须设置，用于补全排产中只有日期的批次。'
          : '仅补全排产中只有日期的批次，留空会跳过这些批次。排产已写明时刻的，按原时刻执行。'],
        ['暂停与恢复', '关闭后暂停自动发卡和自动提醒，已发有效卡仍可提交。新绑定、恢复推送或调整推送时间后，早于新起点的批次需手动补发。'],
      ],
    },
    {
      key: 'submit', label: '填写与入账',
      lines: [
        ['核对批次', '在原群核对产品、批号和罐号。按实际放罐时间填写，不能早于移种或晚于当前时间，与计划相差不得超过 7 天。'],
        ['产量与备注', '单位为 kg，最多两位小数。0 kg 也算已录入。备注选填，最多 255 字，同步到「批次产量」的备注栏。留空时台账保留原备注，群卡不显示原备注。'],
        ['提交结果', '提交成功后，群内原卡显示产量、提交人、提交时间和本次填写的备注。已录入产量的批次不能重复提交，需要更正请到「批次产量」核对。'],
      ],
    },
    {
      key: 'reminders', label: '提醒与有效期',
      lines: [
        ['自动提醒', '开启自动推送后，逾 24 小时未填报会提醒，逾 72 小时会预警。请在原卡填报，提醒不会让卡片失效或延长有效期。'],
        ['起算时间', product === 'DR'
          ? '优先按实际放罐时间计算。没有实际时间时，从计划放罐时刻起算。'
          : '优先按实际放罐时间计算。没有实际时间时，从计划放罐时间后 2 小时起算。'],
        ['正式卡截止', '自动发送的卡从计划放罐时间起算 7 天，手动补发的卡从补发时起算 7 天。具体时间见卡片上的「填报截止」。'],
      ],
    },
    {
      key: 'actions', label: '查记录、补发与撤销',
      lines: [
        ['查原因', '关闭本窗口，点旁边的「产量填报管理」。按批号查看状态和原因说明，点击批号查操作记录，悬停在灰色按钮上可查限制原因。'],
        ['单批补发', '选择「仅看可补发」，核对批号和群尾号后再确认。限最新排产中近 90 天已到放罐时间、尚未录入且符合条件的批次。超期请在平台核对补录。'],
        ['新旧卡', '发卡后 1 分钟内不能重复补发。补发成功后原卡失效，失败时原卡状态不变。发送结果不明时，先核对群消息。'],
        ['提醒与撤销', '手动提醒在原卡下回复，10 分钟内不重复提醒。撤销须填原因，原卡失效，同一计划不再自动发卡。'],
      ],
    },
    {
      key: 'troubleshooting', label: '重复卡片与测试',
      lines: [
        ['重复卡片', '先查「产量填报管理」和「批次产量」。已录入的不要再填，未录入的请核对最新有效卡，不能仅凭发送时间判断。'],
        ['无法提交', '提示未匹配到发送记录时，核对应用、原群和原消息。若卡片已失效，可按条件补发，或在平台核对后补录。'],
        ['环境隔离', '开发环境只允许专用测试应用和测试群。不要让本地与正式平台共用填报机器人，以免重复发卡或提交失败。'],
        ['模拟测试', '「发送测试卡片」会选取近 7 天已到放罐时间、符合条件且未填报的最近一批，向' + (development ? '专用测试群' : '当前绑定的正式填报群') + '发送橙色【模拟测试】卡。最长有效 24 小时，配置变更后请重新试发。'],
        ['测试回执', '群成员可见测试产量、提交人、提交时间和备注，请只填模拟数据。测试不计入产量或日报，不替换正式卡。可在「产量填报管理」的「操作记录」中查看模拟试发和模拟提交。'],
        ...(development ? [
          ['开发测试', '标有【开发测试】的普通填报卡会写入本地台账，请勿当作模拟卡提交。'],
        ] : []),
      ],
    },
  ]
}

export default function YieldGroupHelp(props: HelpProps) {
  const { token } = theme.useToken()
  const [mode, setMode] = useState<'closed' | 'hover' | 'pinned'>('closed')
  const pinned = mode === 'pinned'
  const close = () => setMode('closed')
  return (
    <span onKeyDown={event => {
      if (event.key === 'Escape' && mode !== 'closed') {
        event.stopPropagation()
        close()
      }
    }}>
      <Popover
        placement="bottomRight" trigger={pinned ? 'click' : 'hover'} open={mode !== 'closed'}
        align={{ overflow: { adjustX: true, adjustY: true, shiftX: true, shiftY: true }, htmlRegion: 'visible' }}
        onOpenChange={open => setMode(open ? 'hover' : 'closed')} mouseLeaveDelay={0.25}
        getPopupContainer={node => node.closest<HTMLElement>('[role="dialog"]') ?? node.ownerDocument.body}
        destroyOnHidden styles={{ root: { width: 'min(456px, calc(100vw - 24px))', pointerEvents: 'auto' } }}
        title={<Flex justify="space-between" align="center">
          产量填报注意事项
          <Button type="text" size="small" aria-label="关闭注意事项" icon={<CloseOutlined />} onClick={close} />
        </Flex>}
        content={<section aria-label="产量填报说明分类" style={{ maxHeight: 'min(62dvh, 560px)', overflowY: 'auto', overscrollBehavior: 'contain' }}>
          <PlatformNotice type="warning" showRulesLink={false} title="临时停发请关闭「自动推送」。清空群 ID 会让原卡失效。" />
          <Collapse ghost accordion size="small" expandIconPlacement="end" defaultActiveKey="validity"
            styles={{ header: { fontWeight: 600 }, body: { paddingBlock: 0 } }}
            items={sections(props).map(({ key, label, lines }) => ({
              key, label,
              children: lines.map(([heading, detail]) => (
                <p key={heading} style={{ color: token.colorTextSecondary, lineHeight: 1.65, marginBlock: '0 8px' }}>
                  <strong style={{ color: token.colorText, marginInlineEnd: 8 }}>{heading}</strong>{detail}
                </p>
              )),
            }))} />
        </section>}
      >
        <Button type="text" shape="circle" size="small" htmlType="button"
          aria-label="产量填报注意事项" aria-expanded={mode !== 'closed'}
          icon={<ExclamationCircleFilled style={{ color: token.gold, fontSize: 18 }} />}
          onClick={() => setMode(pinned ? 'closed' : 'pinned')} />
      </Popover>
    </span>
  )
}
