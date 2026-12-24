/* @vitest-environment happy-dom */
import { it } from 'vitest'
import { checkThemeColors, componentStyles } from '../../../test/themeSurfaces'

it.each([
  ['ProjectLedgerSheetPage', 'project-ledger-table'],
  ['CertificateDashboardPage', 'certificate-dashboard-table'],
])('updates the %s table header across themes', (component, name) => {
  checkThemeColors(
    '<table class="' + name + '"><thead class="ant-table-thead"><tr><th></th></tr></thead></table>',
    [['th', 'backgroundColor', 'surface-soft']],
    componentStyles(import.meta.dirname, component),
  )
})

it('preserves selected project rows across themes', () => {
  checkThemeColors(
    '<table class="project-ledger-table"><tbody class="ant-table-tbody">' +
      '<tr class="project-ledger-row-selected"><td></td></tr></tbody></table>',
    [['td', 'backgroundColor', 'primary-soft-hover']],
    componentStyles(import.meta.dirname, 'ProjectLedgerSheetPage'),
  )
})
