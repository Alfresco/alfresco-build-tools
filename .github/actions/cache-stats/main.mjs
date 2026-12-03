import { appendFileSync, mkdtempSync, writeFileSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { escapeCommand, formatBytes, readInputs, takeSnapshot } from './stats.mjs'

try {
  const { roots, include, exclude } = readInputs(process.env, homedir())
  const snapshot = takeSnapshot(roots, include, exclude)
  const file = join(mkdtempSync(join(process.env.RUNNER_TEMP || tmpdir(), 'cache-stats-')), 'snapshot.json')
  writeFileSync(file, JSON.stringify(snapshot))
  appendFileSync(process.env.GITHUB_STATE, `snapshot=${file}\n`)
  const bytes = Object.values(snapshot).reduce((total, [size]) => total + size, 0)
  console.log(`Recorded ${Object.keys(snapshot).length} files (${formatBytes(bytes)}) under ${roots.join(', ')}`)
} catch (error) {
  console.log(`::warning::${escapeCommand(`cache-stats could not record the cache contents: ${error.message}`)}`)
}
