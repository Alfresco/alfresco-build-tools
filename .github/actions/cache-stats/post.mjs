import { appendFileSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { compareSnapshots, escapeCommand, readInputs, renderSummary, takeSnapshot } from './stats.mjs'

try {
  const file = process.env.STATE_snapshot
  if (!file) {
    console.log('No snapshot was recorded, skipping cache stats.')
  } else {
    const { roots, include, exclude, label } = readInputs(process.env, homedir())
    const before = JSON.parse(readFileSync(file, 'utf8'))
    const stats = compareSnapshots(before, takeSnapshot(roots, include, exclude))
    const title = escapeCommand(`Cache stats: ${label}`, true)
    const message = `${stats.reusedPercent.toFixed(1)}% served from cache, ${stats.newFiles} new file(s) added during the job`
    console.log(`::notice title=${title}::${escapeCommand(message)}`)
    appendFileSync(process.env.GITHUB_STEP_SUMMARY, renderSummary(label, stats))
  }
} catch (error) {
  console.log(`::warning::${escapeCommand(`cache-stats could not compute the cache stats: ${error.message}`)}`)
}
