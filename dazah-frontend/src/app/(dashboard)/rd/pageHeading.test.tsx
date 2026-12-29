import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import ProcessValidationPage from './process-validation/page'
import ProjectInitiationPage from './project-initiation/page'
import RegistrationFilingPage from './registration-filing/page'

it.each([
  [ProcessValidationPage, '工艺验证'],
  [ProjectInitiationPage, '立项'],
  [RegistrationFilingPage, '申报资料'],
] as const)('preserves the development status and description for %s', (Page, name) => {
  const html = renderToStaticMarkup(<Page />)
  expect(html).toContain('>' + name + '（开发中）</h1>')
  expect(html).toContain('>' + name + '模块内容待开发</p>')
})
