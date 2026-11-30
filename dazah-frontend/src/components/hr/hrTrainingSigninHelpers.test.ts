import { describe, expect, it } from 'vitest'

import {
  cnToInt,
  extractAnnexRefs,
  formatTopicForSignin,
  matchDrugCategory,
  matchTrainingType,
  resolveLedgerArchiveDept,
} from './TrainingSignInTabsClient'
import { formatTextbookTitle } from './trainingTextbookTitle'

describe('TrainingSignInTabsClient helpers', () => {
  describe('matchTrainingType', () => {
    it('returns 管理类 when file code present in topic or content', () => {
      expect(matchTrainingType('岗位培训', 'SOP-QA-001/02 文件')).toBe('管理类')
    })
    it('matches topic keywords first, then full text', () => {
      expect(matchTrainingType('消防安全与应急疏散', '')).toBe('EHS培训')
      expect(matchTrainingType('', 'GMP质量体系培训内容')).toBe('质量培训')
    })
    it('returns undefined when no keyword matches', () => {
      expect(matchTrainingType('', '没有匹配关键词的内容')).toBeUndefined()
    })
  })

  describe('matchDrugCategory', () => {
    it('prefers veterinary keywords then human drug', () => {
      expect(matchDrugCategory('', '兽药多拉菌素')).toBe('兽药')
      expect(matchDrugCategory('GMP培训', '')).toBe('人药')
    })
    it('returns undefined when no category matches', () => {
      expect(matchDrugCategory('', '普通行政培训')).toBeUndefined()
    })
  })

  describe('formatTopicForSignin', () => {
    it('formats up to 2 entries with codes', () => {
      const out = formatTopicForSignin([
        { name: '指南', code: 'SOP-1' },
        { name: '手册', resolvedCode: 'TR-2' },
      ])
      expect(out).toBe('《指南》（SOP-1）、《手册》（TR-2）')
    })
    it('truncates beyond 2 entries and appends remainder note', () => {
      const out = formatTopicForSignin([
        { name: 'A', code: 'C1' },
        { name: 'B', code: 'C2' },
        { name: 'C', code: 'C3' },
        { name: 'D' },
      ])
      expect(out).toBe('《A》（C1）、《B》（C2）等4份文件详见附件')
    })
    it('strips book-title marks the textbook name already carries (≤2 entries)', () => {
      // 岗位培训清单"培训教材名称"原文自带《》，不得再包一层
      const out = formatTopicForSignin([
        { name: '《文件分类与编码管理程序》', code: 'SMP-QA-001/12' },
        { name: '《文件控制管理程序》', resolvedCode: 'SMP-QA-002/11' },
      ])
      expect(out).toBe(
        '《文件分类与编码管理程序》（SMP-QA-001/12）、《文件控制管理程序》（SMP-QA-002/11）',
      )
      expect(out).not.toContain('《《')
      expect(out).not.toContain('》》')
    })
    it('strips book-title marks for names without codes and for >2 entries', () => {
      expect(formatTopicForSignin([{ name: '《GMP指南》' }])).toBe('《GMP指南》')
      const out = formatTopicForSignin([
        { name: '《文件分类与编码管理程序》', code: 'SMP-QA-001/12' },
        { name: '《文件控制管理程序》', code: 'SMP-QA-002/11' },
        { name: '《记录管理程序》', code: 'SMP-QA-003/12' },
        { name: '《状态标识管理程序》', code: 'SMP-QA-005/12' },
        { name: '《电子文档管理程序》', code: 'SMP-QA-006/11' },
      ])
      expect(out).toBe(
        '《文件分类与编码管理程序》（SMP-QA-001/12）、《文件控制管理程序》（SMP-QA-002/11）等5份文件详见附件',
      )
    })
  })

  describe('formatTextbookTitle', () => {
    it('strips leading and trailing book-title marks, trims whitespace, keeps inner ones', () => {
      expect(formatTextbookTitle('《文件分类与编码管理程序》', 'SMP-QA-001/12')).toBe(
        '《文件分类与编码管理程序》（SMP-QA-001/12）',
      )
      expect(formatTextbookTitle('  《  设备操作规程 》  ')).toBe('《设备操作规程》')
      expect(formatTextbookTitle('《《双层》》')).toBe('《双层》')
      expect(formatTextbookTitle('关于《变更》的说明')).toBe('《关于《变更》的说明》')
      expect(formatTextbookTitle('')).toBe('《》')
    })
  })

  describe('cnToInt', () => {
    it('handles arabic and full-width digits', () => {
      expect(cnToInt('3')).toBe(3)
      expect(cnToInt('１２')).toBe(12)
    })
    it('handles Chinese numerals with tens', () => {
      expect(cnToInt('十')).toBe(10)
      expect(cnToInt('十二')).toBe(12)
      expect(cnToInt('二十三')).toBe(23)
      expect(cnToInt('一')).toBe(1)
    })
    it('returns null for non-numeric input', () => {
      expect(cnToInt('abc')).toBeNull()
    })
  })

  describe('extractAnnexRefs', () => {
    it('extracts and dedupes annex references in order', () => {
      expect(extractAnnexRefs('见附件1和附件二，另见附件１')).toEqual([
        '附件1',
        '附件2',
      ])
    })
    it('returns empty array when no references', () => {
      expect(extractAnnexRefs('无附件引用')).toEqual([])
    })
  })

  describe('resolveLedgerArchiveDept', () => {
    it('prefers the live training-notice form value over the session', () => {
      expect(resolveLedgerArchiveDept('质量部', '人事行政部', '人事行政部')).toBe('质量部')
    })
    it('falls back to session issuer then organizer department', () => {
      expect(resolveLedgerArchiveDept('', '生产部', '人事行政部')).toBe('生产部')
      expect(resolveLedgerArchiveDept(undefined, undefined, '201二车间（DR）')).toBe('201二车间（DR）')
    })
    it('maps 总经办 and empty department to 人事行政部', () => {
      expect(resolveLedgerArchiveDept(null, null, '总经办')).toBe('人事行政部')
      expect(resolveLedgerArchiveDept('', '', '')).toBe('人事行政部')
      expect(resolveLedgerArchiveDept(undefined, undefined, undefined)).toBe('人事行政部')
    })
  })
})
