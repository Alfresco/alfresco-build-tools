import { lstatSync, readdirSync } from 'node:fs'
import { join, matchesGlob, relative, sep } from 'node:path'

export function parseList(input) {
  // Commas inside {...} belong to a brace glob such as **/*.{jar,pom}.
  return (input ?? '').split(/\n|,(?![^{]*\})/).map(s => s.trim()).filter(s => s.length > 0)
}

export function expandHome(p, home) {
  if (p === '~') return home
  return p.startsWith('~/') ? join(home, p.slice(2)) : p
}

function* walk(dir) {
  let entries
  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch (error) {
    if (error.code === 'ENOENT') return
    throw error
  }
  // Manual walk: readdirSync's own recursive mode follows symlinked directories.
  for (const entry of entries) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(full)
    else if (entry.isFile()) yield full
  }
}

/** Maps each matching file under the roots to [size in bytes, mtime in ms]. */
export function takeSnapshot(roots, include, exclude) {
  const snapshot = {}
  for (const root of roots) {
    for (const full of walk(root)) {
      const rel = relative(root, full).split(sep).join('/')
      if (include.length > 0 && !include.some(g => matchesGlob(rel, g))) continue
      if (exclude.some(g => matchesGlob(rel, g))) continue
      const { size, mtimeMs } = lstatSync(full)
      snapshot[full] = [size, mtimeMs]
    }
  }
  return snapshot
}

/**
 * Restored files rewritten during the job (for example a refreshed SNAPSHOT) count as downloaded.
 * Restored files deleted during the job still count as reused: the cache did serve them.
 */
export function compareSnapshots(before, after) {
  let restoredBytes = 0
  let reusedBytes = 0
  const added = []
  let newBytes = 0
  let updatedBytes = 0
  for (const [file, [size, mtime]] of Object.entries(before)) {
    restoredBytes += size
    const now = after[file]
    if (!now || (now[0] === size && now[1] === mtime)) reusedBytes += size
  }
  for (const [file, [size, mtime]] of Object.entries(after)) {
    const then = before[file]
    if (!then) {
      added.push({ file, size, updated: false })
      newBytes += size
    } else if (then[0] !== size || then[1] !== mtime) {
      added.push({ file, size, updated: true })
      updatedBytes += size
    }
  }
  added.sort((a, b) => b.size - a.size)
  const total = reusedBytes + newBytes + updatedBytes
  const updatedFiles = added.filter(a => a.updated).length
  return {
    restoredFiles: Object.keys(before).length,
    restoredBytes,
    newFiles: added.length - updatedFiles,
    newBytes,
    updatedFiles,
    updatedBytes,
    reusedPercent: total === 0 ? 100 : (reusedBytes / total) * 100,
    added,
  }
}

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`
  let value = bytes
  let unit = ''
  for (const u of ['KiB', 'MiB', 'GiB', 'TiB']) {
    if (value < 1024) break
    value /= 1024
    unit = u
  }
  return `${value.toFixed(1)} ${unit}`
}

function displayPath(file, roots) {
  const root = roots.find(r => file.startsWith(r + sep))
  return (root ? relative(root, file) : file).split(sep).join('/')
}

export function renderSummary(label, stats, roots, top = 10) {
  const lines = [
    `### Cache stats: ${label}`,
    '',
    '| | Files | Size |',
    '| --- | ---: | ---: |',
    `| Restored from cache | ${stats.restoredFiles} | ${formatBytes(stats.restoredBytes)} |`,
    `| Added during the job | ${stats.newFiles} | ${formatBytes(stats.newBytes)} |`,
    ...(stats.updatedFiles > 0
      ? [`| Updated during the job | ${stats.updatedFiles} | ${formatBytes(stats.updatedBytes)} |`]
      : []),
    '',
    `Served from cache: **${stats.reusedPercent.toFixed(1)}%** of the bytes.`,
    '',
  ]
  if (stats.added.length > 0) {
    lines.push('#### Largest files added or updated', '', '| File | Size |', '| --- | ---: |')
    for (const { file, size, updated } of stats.added.slice(0, top)) {
      const name = `\`${displayPath(file, roots).replace(/\|/g, '\\|')}\`${updated ? ' (updated)' : ''}`
      lines.push(`| ${name} | ${formatBytes(size)} |`)
    }
    lines.push('')
    const hidden = stats.added.length - top
    if (hidden > 0) lines.push(`${hidden} smaller file(s) not shown.`, '')
  }
  return lines.join('\n')
}

export function shouldReport(stats, reportBelow) {
  return stats.reusedPercent < reportBelow
}

function parseReportBelow(input) {
  const raw = (input ?? '').trim()
  if (raw === '') return 95
  const value = Number(raw)
  if (!Number.isFinite(value) || value < 0 || value > 100) {
    throw new Error(`report-below must be a percentage between 0 and 100, got '${raw}'`)
  }
  return value
}

export function escapeCommand(value, property = false) {
  const escaped = String(value).replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A')
  return property ? escaped.replace(/:/g, '%3A').replace(/,/g, '%2C') : escaped
}

export function readInputs(env, home) {
  return {
    roots: parseList(env.INPUT_PATH).map(p => expandHome(p, home)),
    include: parseList(env.INPUT_INCLUDE),
    exclude: parseList(env.INPUT_EXCLUDE),
    label: (env.INPUT_LABEL ?? '').trim() || 'cache',
    // The runner keeps the hyphen when it maps the input name to INPUT_*.
    reportBelow: parseReportBelow(env['INPUT_REPORT-BELOW']),
  }
}
