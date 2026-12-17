import { ESLint } from 'eslint'
import { expect, it } from 'vitest'

const lint = new ESLint()

it.each([
  ["import { Alert as Banner } from 'antd'", 'no-restricted-imports'],
  ["import OpenAI from 'openai'", 'no-restricted-imports'],
  ['void process.env.LLM_EXAMPLE', 'no-restricted-syntax'],
  ["void process.env['HERMES_EXAMPLE']", 'no-restricted-syntax'],
  ["fetch('/api/v1/agent/llm/chat')", 'no-restricted-syntax'],
  ['fetch(`${host}/chat/completions`)', 'no-restricted-syntax'],
])('rejects %s', async (source, rule) => {
  const [result] = await lint.lintText(source, { filePath: 'src/components/hr/Example.tsx' })
  expect(result.messages.map(message => message.ruleId)).toContain(rule)
})

it('keeps the platform component and module requests usable', async () => {
  const [result] = await lint.lintText("import { Alert } from 'antd'\nfetch('/api/v1/hr/info')", {
    filePath: 'src/components/shared/PlatformNotice.tsx',
  })
  expect(result.errorCount).toBe(0)
})
