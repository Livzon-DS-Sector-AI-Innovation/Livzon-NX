import assert from 'node:assert/strict'
import { mkdtemp, mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { createSync } from '../dev-frontend.mjs'

test('mirror handles stale image files, atomic saves, moves, deletion and a missing mount', async t => {
  const root = await mkdtemp(join(tmpdir(), 'frontend-sync-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const source = join(root, 'host')
  const target = join(root, 'linux')
  await mkdir(source)
  await mkdir(target)
  await writeFile(join(target, 'stale.ts'), 'deleted')
  await writeFile(join(target, 'page.ts'), 'old')
  await writeFile(join(source, 'page.ts'), 'one')
  const sync = createSync(source, target)
  await sync()
  await assert.rejects(readFile(join(target, 'stale.ts')), { code: 'ENOENT' })
  assert.equal(await readFile(join(target, 'page.ts'), 'utf8'), 'one')
  await writeFile(join(source, 'temp'), 'two')
  await rename(join(source, 'temp'), join(source, 'page.ts'))
  await sync()
  assert.equal(await readFile(join(target, 'page.ts'), 'utf8'), 'two')
  await mkdir(join(source, 'new'))
  await rename(join(source, 'page.ts'), join(source, 'new/page.ts'))
  await sync()
  await assert.rejects(readFile(join(target, 'page.ts')), { code: 'ENOENT' })
  await rename(source, join(root, 'offline'))
  await assert.rejects(sync(), { code: 'ENOENT' })
  assert.equal(await readFile(join(target, 'new/page.ts'), 'utf8'), 'two')
  await mkdir(source)
  await sync()
  await assert.rejects(readFile(join(target, 'new/page.ts')), { code: 'ENOENT' })
})
