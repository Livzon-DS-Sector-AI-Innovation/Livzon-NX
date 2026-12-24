import assert from 'node:assert/strict'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { spawnSync } from 'node:child_process'

test('all business modules and scoped business codes resolve to the reviewed catalog', () => {
  const script = fileURLToPath(new URL('./generate-page-menu.mjs', import.meta.url))
  for (const code of [null, 'research', 'administration', 'procurement']) {
    const args = code ? ['--module', code] : []
    const result = spawnSync(process.execPath, [script, ...args, '--check'], { encoding: 'utf8' })
    assert.equal(result.status, 0, result.stderr)
  }
})

test('reviewed energy page catalog only registers the current menus', () => {
  const catalog = JSON.parse(fs.readFileSync(new URL('../../dazah-backend/app/platform/identity/page_menu_catalog.json', import.meta.url), 'utf8'))
  const children = catalog.find(item => item.key === 'energy').children
  assert.equal(children.find(item => item.path === '/energy').name, '能源仪表盘')
  assert.deepEqual(children.map(item => item.path), ['/energy', '/energy/reports', '/energy/settings'])
  assert.equal(children.find(item => item.path === '/energy/reports').key, 'reports')
  assert.equal(children.find(item => item.path === '/energy/reports').name, '能源报表')
  assert.ok(!children.some(item => item.key === 'history'), '退役的历史来源页不得回到目录中')
  assert.ok(!children.some(item => ['analysis', 'data-quality'].includes(item.key)))
})

test('scoped energy generation preserves reviewed catalog and rejects unknown modules', () => {
  const script = fileURLToPath(new URL('./generate-page-menu.mjs', import.meta.url))
  const catalog = fileURLToPath(new URL('../../dazah-backend/app/platform/identity/page_menu_catalog.json', import.meta.url))
  const before = fs.readFileSync(catalog, 'utf8')
  const checked = spawnSync(process.execPath, [script, '--module', 'energy', '--check'], { encoding: 'utf8' })
  assert.equal(checked.status, 0, checked.stderr)
  const invalid = spawnSync(process.execPath, [script, '--module', 'unknown'], { encoding: 'utf8' })
  assert.notEqual(invalid.status, 0)
  assert.equal(fs.readFileSync(catalog, 'utf8'), before)
})
