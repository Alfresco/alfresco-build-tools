import * as core from '@actions/core'
import { mkdtempSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { readInputs } from './inputs'
import { formatBytes, takeSnapshot } from './stats'

try {
  const { roots, include, exclude } = readInputs()
  const snapshot = takeSnapshot(roots, include, exclude)
  const dir = mkdtempSync(join(process.env.RUNNER_TEMP || tmpdir(), 'cache-stats-'))
  const file = join(dir, 'snapshot.json')
  writeFileSync(file, JSON.stringify(snapshot))
  core.saveState('snapshot', file)
  const bytes = Object.values(snapshot).reduce((a, b) => a + b, 0)
  core.info(`Recorded ${Object.keys(snapshot).length} files (${formatBytes(bytes)}) under ${roots.join(', ')}`)
} catch (error) {
  core.warning(`cache-stats could not record the cache contents: ${error instanceof Error ? error.message : error}`)
}
