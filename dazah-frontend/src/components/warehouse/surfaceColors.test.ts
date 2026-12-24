/* @vitest-environment happy-dom */
import { it } from 'vitest'
import { checkThemeColors, componentStyles } from '../../../test/themeSurfaces'

it('distinguishes grouped and striped warehouse rows across themes', () => {
  checkThemeColors(
    '<table class="wh-table"><tbody class="ant-table-tbody">' +
      '<tr class="ant-table-row wh-row-striped"><td></td></tr>' +
      '<tr class="ant-table-row wh-group-row"><td></td></tr></tbody></table>',
    [
      ['.wh-row-striped td', 'backgroundColor', 'surface-soft'],
      ['.wh-group-row td', 'backgroundColor', 'info-soft'],
    ],
    componentStyles(import.meta.dirname, 'WarehouseFeishuTablePage'),
  )
})
