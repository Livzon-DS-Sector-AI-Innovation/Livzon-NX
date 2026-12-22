// Development container only. Keep Turbopack on Linux storage and scan just
// the read-only Windows source mount, never node_modules or the build cache.
import { spawn } from 'node:child_process'
import { mkdir, readdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

async function snapshot(root) {
  const files = new Map()
  async function visit(dir) {
    const entries = await readdir(join(root, dir), { withFileTypes: true })
    await Promise.all(entries.map(async entry => {
      const name = join(dir, entry.name)
      if (entry.isDirectory()) {
        files.set(name, 'dir')
        await visit(name)
      } else if (entry.isFile()) {
        const info = await stat(join(root, name), { bigint: true })
        files.set(name, `${info.ino}:${info.size}:${info.mtimeNs}`)
      } else {
        throw new Error('Unsupported source entry')
      }
    }))
  }
  await visit('')
  return files
}

export function createSync(source, target) {
  let previous
  return async function sync() {
    const current = await snapshot(source)
    const old = previous ?? await snapshot(target)
    // A partial write must force a fresh comparison against the actual tree.
    const initial = !previous
    previous = undefined
    // Remove only entries under the container's private src directory.
    for (const [name, stamp] of [...old].reverse()) {
      if (!current.has(name) || (current.get(name) === 'dir') !== (stamp === 'dir')) {
        await rm(join(target, name), { recursive: stamp === 'dir', force: true })
      }
    }
    const updates = []
    for (const [name, stamp] of current) {
      if (!initial && old.get(name) === stamp) continue
      if (stamp === 'dir') {
        if (old.get(name) !== 'dir') await mkdir(join(target, name), { recursive: true })
      } else updates.push(name)
    }
    // Limit open files during initial reconciliation and large branch changes.
    for (let i = 0; i < updates.length; i += 32) {
      const results = await Promise.allSettled(updates.slice(i, i + 32).map(async name => {
        const data = await readFile(join(source, name))
        const dest = join(target, name)
        if (initial && old.has(name) && old.get(name) !== 'dir' &&
            data.equals(await readFile(dest))) return
        const temp = dest + '.' + crypto.randomUUID() + '.tmp'
        await writeFile(temp, data, { flag: 'wx' })
        await rename(temp, dest)
      }))
      const failure = results.find(result => result.status === 'rejected')
      if (failure) throw failure.reason
    }
    previous = current
  }
}

if (import.meta.main) {
  const sync = createSync('/workspace/src', '/app/src')
  await sync()
  const server = spawn('pnpm', ['dev', '--hostname', '0.0.0.0', '--port', '3000'], { stdio: 'inherit' })
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => server.kill(signal))
  server.once('exit', code => process.exit(code ?? 1))
  while (true) {
    await sleep(200)
    try {
      await sync()
    } catch (error) {
      console.warn('Frontend source sync will retry:', error.code ?? error.name)
      await sleep(800)
    }
  }
}
