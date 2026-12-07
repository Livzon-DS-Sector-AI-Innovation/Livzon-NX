import { expect, it } from 'vitest'
import { previewColumns } from './energy-import'

it('previews zero, negatives and same-name columns as separate source fields', () => {
  expect(previewColumns({ id: 'batch', status: 'preview', payload: { sheets: [{
    name: '工作表', headers: ['日期', '数据', '数据'],
    cells: [
      { column: 3, cell: 'C2', value: '-2.75' },
      { column: 2, cell: 'B2', value: '0' },
      { column: 3, cell: 'C3', value: '4' },
      { column: 4, cell: 'D3', value: '6' },
    ],
  }] } })).toEqual([
    { key: '工作表:2', sheet: '工作表', label: '数据', column: 'B', count: 1, sample: '0' },
    { key: '工作表:3', sheet: '工作表', label: '数据', column: 'C', count: 2, sample: '-2.75' },
    { key: '工作表:4', sheet: '工作表', label: 'D列', column: 'D', count: 1, sample: '6' },
  ])
  expect(previewColumns()).toEqual([])
})
