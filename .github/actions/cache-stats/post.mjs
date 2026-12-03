import { appendFileSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import {
  compareSnapshots, escapeCommand, formatBytes, mavenOrigin, readInputs, renderSummary, shouldReport, takeSnapshot,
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
    let message = `${formatBytes(stats.newBytes + stats.updatedBytes)} added in ${stats.newFiles} new`
    if (stats.updatedFiles > 0) message += ` and ${stats.updatedFiles} downloaded again`
    message += ` file(s) during the job, ${stats.reusedPercent.toFixed(1)}% served from cache`
    if (stats.installedFiles > 0) {
      message += `, ${formatBytes(stats.installedBytes)} installed by the job not counted`
    }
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
