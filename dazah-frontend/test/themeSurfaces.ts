import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect } from 'vitest'

export function componentStyles(dir: string, component: string) {
  const source = readFileSync(resolve(dir, component + '.tsx'), 'utf8')
  return Array.from(source.matchAll(/<style[^>]*>\{`([\s\S]*?)`\}<\/style>/g), (match) => match[1]).join('\n')
}

export function checkThemeColors(
  markup: string,
  checks: Array<[selector: string, property: 'backgroundColor' | 'color', token: string]>,
  css = '',
) {
  const stylesheet = document.createElement('style')
  stylesheet.textContent = readFileSync(resolve('src/app/globals.css'), 'utf8').replace(/^@import.*$/gm, '') + '\n' + css
  const host = document.createElement('div')
  host.innerHTML = markup
  const html = document.documentElement
  const previous = html.dataset.theme
  document.head.append(stylesheet)
  document.body.append(host)
  try {
    for (const mode of ['light', 'dark', 'light']) {
      html.dataset.theme = mode
      for (const [selector, property, token] of checks) {
        const element = host.querySelector(selector)
        if (!element) throw new Error('Missing element ' + selector)
        const expected = getComputedStyle(html).getPropertyValue('--color-' + token)
        expect(expected).not.toBe('')
        expect(getComputedStyle(element)[property], mode + ' ' + selector).toBe(expected)
      }
    }
  } finally {
    host.remove()
    stylesheet.remove()
    if (previous === undefined) delete html.dataset.theme
    else html.dataset.theme = previous
  }
}
