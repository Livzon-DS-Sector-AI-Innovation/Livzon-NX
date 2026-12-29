import { readFileSync } from 'node:fs'

import { describe, expect, it } from 'vitest'

const css = readFileSync(new URL('./globals.css', import.meta.url), 'utf8').replace(
  /\/\*[\s\S]*?\*\//g,
  '',
)

type CssRule = { selector: string; body: string }

function parseRules(source: string): CssRule[] {
  return [...source.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((match) => ({
    selector: match[1].trim(),
    body: match[2],
  }))
}

it('整页使用透明轨道、主题色滑块和原生细滚动条', () => {
  const page = ':where(html, body)'
  const rules = parseRules(css)
  const style = (suffix: string) =>
    rules.find(({ selector }) => selector.split(/,\s*(?=:where)/).includes(page + suffix))?.body

  expect(style('::-webkit-scrollbar')).toContain('width: 8px')
  expect(style('::-webkit-scrollbar-button')).toContain('display: none')
  expect(style('::-webkit-scrollbar-track')).toContain('background: transparent')
  const thumb = style('::-webkit-scrollbar-thumb')
  expect(thumb).toContain('border: 2px solid transparent')
  expect(thumb).toContain('border-radius: 8px')
  expect(thumb).toContain('var(--page-scroll-thumb) padding-box')
  expect(rules.some(({ selector, body }) =>
    selector === page && body.includes('scrollbar-width: thin') &&
    body.includes('scrollbar-color: var(--page-scroll-thumb) transparent'),
  )).toBe(true)
})

it('历史会话的吸顶筛选栏和卡片保留助手的半透明背景', () => {
  const rules = parseRules(css)
  const toolbar = rules.find(rule => rule.selector === '.agent-history-toolbar')?.body
  const card = rules.find(rule => rule.selector === '.agent-history-record' && rule.body.includes('background:'))?.body
  expect(toolbar).toContain('position: sticky')
  expect(toolbar).toContain('backdrop-filter: blur(')
  for (const surface of [toolbar, card]) {
    expect(surface).toMatch(/background: color-mix\(in srgb, var\(--color-canvas\) \d+%, transparent\)/)
  }
})

describe('globals.css 主按钮样式', () => {
  it('给 .ant-btn-primary 设背景的规则都排除 ghost 变体', () => {
    // ghost 主按钮文字用主色，实心背景会把文字盖成同色（按钮看起来"没字"）。
    // 回归：曾把 .ant-btn-primary 统一刷成实心紫，导致「做二级培训」等 ghost 按钮空白。
    const offenders = parseRules(css)
      .filter((rule) => rule.selector.includes('.ant-btn-primary'))
      .filter((rule) => /background\s*:/.test(rule.body))
      .filter((rule) => !rule.selector.includes('ant-btn-background-ghost'))
      .map((rule) => rule.selector)

    expect(offenders).toEqual([])
  })

  it('浅色覆盖和 ghost 排除均使用 :where 保持原优先级', () => {
    const selectors = parseRules(css)
      .filter((rule) => rule.selector.includes('.ant-btn-primary'))
      .map((rule) => rule.selector)

    expect(selectors.length).toBeGreaterThan(0)
    expect(
      selectors.every((selector) =>
        /^:where\(:root:not\(\[data-theme="dark"\]\)\) \.ant-btn-primary:where\(:not\(\.ant-btn-background-ghost\)\)(:hover|:active)?$/.test(
          selector,
        ),
      ),
    ).toBe(true)
  })
})
