/* @vitest-environment happy-dom */
import { it } from 'vitest'
import { checkThemeColors } from '../../../test/themeSurfaces'
import { pillError, pillSuccess, tableCard } from './shared-styles'

it('updates cards and status labels when switching appearance', () => {
  checkThemeColors(
    '<div class="card"><span class="success"></span><span class="error"></span></div>',
    [
      ['.card', 'backgroundColor', 'canvas'],
      ['.success', 'backgroundColor', 'success-soft'],
      ['.success', 'color', 'success'],
      ['.error', 'backgroundColor', 'error-soft'],
      ['.error', 'color', 'error'],
    ],
    '.card { background: ' + tableCard.background + ' }' +
      '.success { background: ' + pillSuccess.background + '; color: ' + pillSuccess.color + ' }' +
      '.error { background: ' + pillError.background + '; color: ' + pillError.color + ' }',
  )
})
