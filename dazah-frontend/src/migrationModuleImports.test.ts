import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  createSourceFile,
  forEachChild,
  isIdentifier,
  isNewExpression,
  preProcessFile,
  ScriptTarget,
  type Node,
} from 'typescript'
import { describe, expect, it } from 'vitest'

type ModuleLoader = () => Promise<unknown>
type ImportMetaWithGlob = ImportMeta & {
  glob: <T>(patterns: string[], options: { eager: false }) => Record<string, T>
}

const moduleLoaders = (import.meta as ImportMetaWithGlob).glob<ModuleLoader>(
  [
    './components/quality/**/*.{ts,tsx}',
    './components/registration/**/*.{ts,tsx}',
    './components/hr/**/*.{ts,tsx}',
    './components/warehouse/**/*.{ts,tsx}',
    './components/system/**/*.{ts,tsx}',
    '!./components/**/*.test.{ts,tsx}',
  ],
  { eager: false },
)

const components = fileURLToPath(new URL('./components/', import.meta.url))

function productionFiles(domain: string): string[] {
  return readdirSync(join(components, domain), { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile() && /(?<!\.test)\.tsx?$/.test(entry.name))
    .map((entry) => join(entry.parentPath, entry.name))
}

describe('migrated module import contract', () => {
  it('keeps safety components and shared Feishu presentation out of quality internals', () => {
    const quality = join(components, 'quality')
    const files = [
      ...productionFiles('safety'),
      join(components, 'shared', 'renderFeishuValue.tsx'),
      join(components, 'shared', 'FeishuAttachmentPreviewModal.tsx'),
      join(components, 'shared', 'FeishuPdfPreview.tsx'),
    ]
    const violations: string[] = []
    for (const file of files) {
      const imports = preProcessFile(readFileSync(file, 'utf8'), true, true).importedFiles
      for (const { fileName } of imports) {
        const target = fileName.startsWith('@/components/')
          ? resolve(components, fileName.slice('@/components/'.length))
          : resolve(dirname(file), fileName)
        if (target === quality || target.startsWith(`${quality}${sep}`)) {
          violations.push(`${relative(components, file)} -> ${fileName}`)
        }
      }
    }
    expect(violations).toEqual([])
  })

  it.each([
    ['hr', 'HrQueryProvider.tsx'],
    ['quality', 'QualityQueryProvider.tsx'],
  ])('keeps %s QueryClient creation in its domain provider', (domain, provider) => {
    const owners: string[] = []
    for (const file of productionFiles(domain)) {
      const source = createSourceFile(file, readFileSync(file, 'utf8'), ScriptTarget.Latest)
      function visit(node: Node) {
        if (isNewExpression(node) && isIdentifier(node.expression) && node.expression.text === 'QueryClient') {
          owners.push(relative(join(components, domain), file))
        }
        forEachChild(node, visit)
      }
      visit(source)
    }
    expect(owners).toEqual([provider])
  })

  it('loads every migrated component without a missing runtime dependency', async () => {
    const failures: string[] = []

    for (const [path, load] of Object.entries(moduleLoaders)) {
      try {
        await load()
      } catch (error) {
        failures.push(`${path}: ${error instanceof Error ? error.message : String(error)}`)
      }
    }

    expect(Object.keys(moduleLoaders).length).toBeGreaterThan(0)
    expect(failures).toEqual([])
  }, 180000)
})
