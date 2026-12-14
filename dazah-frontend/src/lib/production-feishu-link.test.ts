import { describe, expect, it } from 'vitest'
import { parseProductionLink } from './production-feishu-link'

describe('生产管理飞书来源', () => {
  it.each([
    ['wiki/abc?from=from_copylink', '知识库', '', ''],
    ['wiki/abc?table=tbl2', '知识库', '', 'tbl2'],
    ['sheets/abc?sheet=tab', '电子表格', 'abc', 'tab'],
    ['base/abc?table=tbl1&view=view', '多维表格', 'abc', 'tbl1'],
  ])('识别 %s，保留子表，知识库节点不当作表格标识', (path, label, token, sheetId) => {
    expect(parseProductionLink(' https://demo.feishu.cn/' + path + ' ')).toMatchObject({ label, token, sheetId })
  })
  it.each([
    'http://demo.feishu.cn/wiki/abc',
    'https://demo.feishu.cn.example.org/base/abc',
    'https://demo.feishu.cn/wiki/abc?table=a&sheet=b',
    'https://demo.feishu.cn/sheets/abc?table=b',
    'https://demo.feishu.cn/base/abc?table=b&table=c',
    'https://demo.feishu.cn/docx/abc',
  ])('拒绝不安全或有歧义的来源 %s', link => {
    expect(parseProductionLink(link)).toBeNull()
  })
})
