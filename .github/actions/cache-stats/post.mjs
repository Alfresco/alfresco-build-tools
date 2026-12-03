import { appendFileSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import {
  compareSnapshots, escapeCommand, formatBytes, mavenOrigin, readInputs, renderNotice, renderSummary, shouldReport,
  takeSnapshot,
} from './stats.mjs'

try {
  const file = process.env.STATE_snapshot
  if (!file) {
    console.log('No snapshot was recorded, skipping cache stats.')
  } else {
    const { roots, include, exclude, label, reportAbove, mavenRepository } = readInputs(process.env, homedir())
    const before = JSON.parse(readFileSync(file, 'utf8'))
    const after = takeSnapshot(roots, include, exclude)
    const stats = compareSnapshots(before, after, mavenRepository ? mavenOrigin : undefined)
    const message = renderNotice(stats)
    if (shouldReport(stats, reportAbove)) {
      const title = escapeCommand(`Cache stats: ${label}`, true)
      console.log(`::notice title=${title}::${escapeCommand(message)}`)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, renderSummary(label, stats, roots))
    } else {
      console.log(`${label}: ${message}, not reported (threshold ${formatBytes(reportAbove)})`)
    }
  }
} catch (error) {
  console.log(`::warning::${escapeCommand(`cache-stats could not compute the cache stats: ${error.message}`)}`)
}
