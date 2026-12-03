import { appendFileSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { compareSnapshots, escapeCommand, readInputs, renderSummary, shouldReport, takeSnapshot } from './stats.mjs'

try {
  const file = process.env.STATE_snapshot
  if (!file) {
    console.log('No snapshot was recorded, skipping cache stats.')
  } else {
    const { roots, include, exclude, label, reportBelow } = readInputs(process.env, homedir())
    const before = JSON.parse(readFileSync(file, 'utf8'))
    const stats = compareSnapshots(before, takeSnapshot(roots, include, exclude))
    const message = `${stats.reusedPercent.toFixed(1)}% served from cache, ${stats.newFiles} new and ${stats.updatedFiles} updated file(s) during the job`
    if (shouldReport(stats, reportBelow)) {
      const title = escapeCommand(`Cache stats: ${label}`, true)
      console.log(`::notice title=${title}::${escapeCommand(message)}`)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, renderSummary(label, stats, roots))
    } else {
      console.log(`${label}: ${message}, not reported (threshold ${reportBelow}%)`)
    }
  }
} catch (error) {
  console.log(`::warning::${escapeCommand(`cache-stats could not compute the cache stats: ${error.message}`)}`)
}
