/* @vitest-environment happy-dom */
import { it } from 'vitest'
import { checkThemeColors, componentStyles } from '../../../test/themeSurfaces'

it('keeps training plan headers, cells and completion states readable across themes', () => {
  checkThemeColors(
    '<table class="pt-table"><thead><tr><th class="pt-group"></th></tr></thead>' +
      '<tbody><tr><td><button class="pt-pill pt-pill-on-green"></button></td></tr></tbody></table>',
    [
      ['th', 'backgroundColor', 'info-soft'],
      ['td', 'color', 'ink'],
      ['button', 'backgroundColor', 'success-soft'],
      ['button', 'color', 'success'],
    ],
    componentStyles(import.meta.dirname, 'PlanTrackingClient'),
  )
})
