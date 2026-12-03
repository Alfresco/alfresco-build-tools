import * as core from '@actions/core'
import { readFileSync } from 'fs'
import { readInputs } from './inputs'
import { compareSnapshots, renderSummary, takeSnapshot, type Snapshot } from './stats'

async function run(): Promise<void> {
  const file = core.getState('snapshot')
  if (!file) {
    core.info('No snapshot was recorded, skipping cache stats.')
    return
  }
  const { roots, include, exclude, label } = readInputs()
  const before = JSON.parse(readFileSync(file, 'utf8')) as Snapshot
  const stats = compareSnapshots(before, takeSnapshot(roots, include, exclude))
  core.notice(
    `${stats.reusedPercent.toFixed(1)}% served from cache, ${stats.newFiles} new file(s) added during the job`,
    { title: `Cache stats: ${label}` },
  )
  await core.summary.addRaw(renderSummary(label, stats)).write()
}

run().catch(error => {
  core.warning(`cache-stats could not compute the cache stats: ${error instanceof Error ? error.message : error}`)
})
