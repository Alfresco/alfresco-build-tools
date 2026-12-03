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

/** Maps each matching file under the roots to its size in bytes. */
export function takeSnapshot(roots, include, exclude) {
  const snapshot = {}
  for (const root of roots) {
    for (const full of walk(root)) {
      const rel = relative(root, full).split(sep).join('/')
      if (include.length > 0 && !include.some(g => matchesGlob(rel, g))) continue
      if (exclude.some(g => matchesGlob(rel, g))) continue
      snapshot[full] = lstatSync(full).size
    }
  }
  return snapshot
}

/**
 * Compares paths only: a restored file rewritten during the job counts as reused, since size and
 * mtime can't tell a re-download from a local `mvn install` of the same path.
 */
export function compareSnapshots(before, after) {
  let restoredBytes = 0
  for (const size of Object.values(before)) restoredBytes += size
  const added = []
  let newBytes = 0
  for (const [file, size] of Object.entries(after)) {
    if (!(file in before)) {
      added.push({ file, size })
      newBytes += size
    }
  }
  added.sort((a, b) => b.size - a.size)
  const total = restoredBytes + newBytes
  return {
    restoredFiles: Object.keys(before).length,
    restoredBytes,
    newFiles: added.length,
    newBytes,
    reusedPercent: total === 0 ? 100 : (restoredBytes / total) * 100,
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
    '',
    `Served from cache: **${stats.reusedPercent.toFixed(1)}%** of the bytes.`,
    '',
  ]
  if (stats.added.length > 0) {
    lines.push('#### Largest files added', '', '| File | Size |', '| --- | ---: |')
    for (const { file, size } of stats.added.slice(0, top)) {
      lines.push(`| \`${displayPath(file, roots).replace(/\|/g, '\\|')}\` | ${formatBytes(size)} |`)
    }
    lines.push('')
    const hidden = stats.added.length - top
    if (hidden > 0) lines.push(`${hidden} smaller file(s) not shown.`, '')
  }
  return lines.join('\n')
}

export function shouldReport(stats, reportAbove) {
  return stats.newBytes > reportAbove
}

const UNITS = { '': 1, b: 1, kib: 1024, mib: 1024 ** 2, gib: 1024 ** 3 }

function parseReportAbove(input) {
  const raw = (input ?? '').trim()
  if (raw === '') return 50 * UNITS.mib
  const match = /^(\d+(?:\.\d+)?)\s*([a-z]*)$/i.exec(raw)
  const unit = match?.[2].toLowerCase()
  if (!match || !(unit in UNITS)) {
    throw new Error(`report-above must be a size such as 50MiB (units B, KiB, MiB, GiB), got '${raw}'`)
  }
  return Math.round(Number(match[1]) * UNITS[unit])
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
    reportAbove: parseReportAbove(env['INPUT_REPORT-ABOVE']),
  }
}
