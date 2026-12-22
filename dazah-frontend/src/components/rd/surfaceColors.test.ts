/* @vitest-environment happy-dom */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { it } from 'vitest'
import { checkThemeColors } from '../../../test/themeSurfaces'

it.each([
  ['进行中', 'success'],
  ['已暂停', 'warning'],
  ['已终止', 'error'],
])('keeps the %s project label readable on theme changes', (status, token) => {
  const source = readFileSync(resolve(import.meta.dirname, 'ProjectTable.tsx'), 'utf8')
  const line = source.split('\n').find((line) => line.includes("'" + status + "':"))
  const colors = line?.match(/color: '([^']+)', bgColor: '([^']+)'/)
  if (!colors) throw new Error('Missing project status colors for ' + status)
  checkThemeColors(
    '<span>' + status + '</span>',
    [['span', 'color', token], ['span', 'backgroundColor', token + '-soft']],
    'span { color: ' + colors[1] + '; background: ' + colors[2] + ' }',
  )
})
