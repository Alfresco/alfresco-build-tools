import { lstatSync, readdirSync, readFileSync } from 'node:fs'
import { basename, dirname, join, matchesGlob, relative, sep } from 'node:path'

// Maven Resolver rewrites these on every resolution; they are not downloaded artifacts.
const MAVEN_BOOKKEEPING = [
  '**/_remote.repositories',
  '**/*.lastUpdated',
  '**/resolver-status.properties',
  '**/maven-metadata-local.xml',
]

export function parseList(input) {
  // Commas inside {...} belong to a brace glob such as **/*.{jar,pom}.
  return (input ?? '').split(/\n|,(?![^{]*\})/).map(s => s.trim()).filter(s => s.length > 0)
}

export function expandHome(p, home) {
  if (p === '~') return home
  return p.startsWith('~/') ? join(home, p.slice(2)) : p
}

/** Yields [full path, path relative to the walk's root with / separators] for each regular file. */
function* walk(dir, rel = '') {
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
    const childRel = rel ? `${rel}/${entry.name}` : entry.name
    if (entry.isDirectory()) yield* walk(full, childRel)
    else if (entry.isFile()) yield [full, childRel]
  }
}

/** Maps each matching file under the roots to [size in bytes, mtime in ms]. */
export function takeSnapshot(roots, include, exclude) {
  const snapshot = {}
  for (const root of roots) {
    for (const [full, rel] of walk(root)) {
      if (include.length > 0 && !include.some(g => matchesGlob(rel, g))) continue
      if (exclude.some(g => matchesGlob(rel, g))) continue
      const { size, mtimeMs } = lstatSync(full)
      snapshot[full] = [size, mtimeMs]
    }
  }
  return snapshot
}

export function totalBytes(snapshot) {
  return Object.values(snapshot).reduce((total, [size]) => total + size, 0)
}

/**
 * Maven Resolver's snapshot normalization copies a downloaded foo-1.0-<yyyyMMdd.HHmmss-N>.jar to
 * foo-1.0-SNAPSHOT.jar with the same size and mtime: one download, two files on disk.
 */
function isSnapshotCopy(file, after) {
  const name = basename(file)
  const own = after[file]
  if (!own || !name.includes('SNAPSHOT')) return false
  const escaped = name.split('SNAPSHOT').map(part => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const stamped = new RegExp(`^${escaped.join('\\d{8}\\.\\d{6}-\\d+')}$`)
  const dir = dirname(file)
  return readdirSync(dir).some(sibling => {
    const other = after[join(dir, sibling)]
    return stamped.test(sibling) && other?.[0] === own[0] && other[1] === own[1]
  })
}

/**
 * Where a file in a Maven local repository came from, per Maven Resolver's _remote.repositories:
 * 'remote' when downloaded, 'local' when installed by a build, null when the file isn't listed,
 * and 'copy' for a -SNAPSHOT copy of a timestamped download in `after`, which isn't a second download.
 * An artifact listed as both downloaded and installed counts as 'local', so a download is never overstated.
 */
export function mavenOrigin(file, after = {}) {
  if (isSnapshotCopy(file, after)) return 'copy'
  let content
  try {
    content = readFileSync(join(dirname(file), '_remote.repositories'), 'utf8')
  } catch {
    return null
  }
  let origin = null
  const prefix = `${basename(file)}>`
  for (const line of content.split('\n')) {
    if (!line.startsWith(prefix)) continue
    if (line.slice(prefix.length).trim() === '=') return 'local'
    origin = 'remote'
  }
  return origin
}

/**
 * Without an origin lookup, a restored file rewritten during the job counts as reused: size and mtime
 * alone can't tell a download from a build writing the same path. With one, files the job installed
 * and local copies are left out, and restored files downloaded again count as downloaded.
 */
export function compareSnapshots(before, after, origin = () => null) {
  const restoredBytes = totalBytes(before)
  const added = []
  let newFiles = 0
  let newBytes = 0
  let updatedFiles = 0
  let updatedBytes = 0
  let replacedBytes = 0
  let installedFiles = 0
  let installedBytes = 0
  for (const [file, [size, mtime]] of Object.entries(after)) {
    const then = before[file]
    if (then && then[0] === size && then[1] === mtime) continue
    const from = origin(file, after)
    if (from === 'copy') continue
    if (from === 'local') {
      installedFiles++
      installedBytes += size
    } else if (!then) {
      added.push({ file, size, updated: false })
      newFiles++
      newBytes += size
    } else if (from === 'remote') {
      added.push({ file, size, updated: true })
      updatedFiles++
      updatedBytes += size
      replacedBytes += then[0]
    }
  }
  added.sort((a, b) => b.size - a.size)
  const reusedBytes = restoredBytes - replacedBytes
  const total = reusedBytes + newBytes + updatedBytes
  return {
    restoredFiles: Object.keys(before).length,
    restoredBytes,
    newFiles,
    newBytes,
    updatedFiles,
    updatedBytes,
    installedFiles,
    installedBytes,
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

const LABELS = {
  restored: 'Restored from cache',
  downloaded: 'Downloaded',
  downloadedAgain: 'Downloaded again',
  served: 'Served from cache',
  installed: 'Installed by the job',
}
// Wide enough for every label, so values line up whichever optional rows are shown.
const LABEL_WIDTH = Math.max(...Object.values(LABELS).map(l => l.length)) + 2

export function renderNotice(stats) {
  const rows = [[LABELS.downloaded, `${formatBytes(stats.newBytes)} in ${stats.newFiles} new file(s)`]]
  if (stats.updatedFiles > 0) {
    rows.push([LABELS.downloadedAgain, `${formatBytes(stats.updatedBytes)} in ${stats.updatedFiles} file(s)`])
  }
  rows.push([LABELS.served, `${stats.reusedPercent.toFixed(1)}%`])
  if (stats.installedFiles > 0) {
    rows.push([LABELS.installed, `${formatBytes(stats.installedBytes)} (not counted)`])
  }
  return rows.map(([name, value]) => (name + ':').padEnd(LABEL_WIDTH) + value).join('\n')
}

export function renderSummary(label, stats, roots, top = 10) {
  const row = (name, files, bytes) => `| ${name} | ${files} | ${formatBytes(bytes)} |`
  const lines = [
    `### Cache stats: ${label}`,
    '',
    '| | Files | Size |',
    '| --- | ---: | ---: |',
    row(LABELS.restored, stats.restoredFiles, stats.restoredBytes),
    row(LABELS.downloaded, stats.newFiles, stats.newBytes),
  ]
  if (stats.updatedFiles > 0) lines.push(row(LABELS.downloadedAgain, stats.updatedFiles, stats.updatedBytes))
  if (stats.installedFiles > 0) {
    lines.push(row(`${LABELS.installed} (not counted)`, stats.installedFiles, stats.installedBytes))
  }
  lines.push('', `${LABELS.served}: **${stats.reusedPercent.toFixed(1)}%** of the bytes.`, '')
  if (stats.added.length > 0) {
    lines.push('#### Largest files downloaded', '', '| File | Size |', '| --- | ---: |')
    for (const { file, size, updated } of stats.added.slice(0, top)) {
      const name = `\`${displayPath(file, roots).replace(/\|/g, '\\|')}\`${updated ? ' (downloaded again)' : ''}`
      lines.push(`| ${name} | ${formatBytes(size)} |`)
    }
    lines.push('')
    const hidden = stats.added.length - top
    if (hidden > 0) lines.push(`${hidden} smaller file(s) not shown.`, '')
  }
  return lines.join('\n')
}

export function shouldReport(stats, reportAbove) {
  return stats.newBytes + stats.updatedBytes > reportAbove
}

const UNITS = { '': 1, b: 1, kib: 1024, mib: 1024 ** 2, gib: 1024 ** 3 }

function parseReportAbove(input) {
  const raw = (input ?? '').trim()
  if (raw === '') return 50 * UNITS.mib
  const match = /^(\d+(?:\.\d+)?)\s*([a-z]*)$/i.exec(raw)
  const unit = match?.[2].toLowerCase()
  if (!match || !Object.hasOwn(UNITS, unit)) {
    throw new Error(`report-above must be a size such as 50MiB (units B, KiB, MiB, GiB), got '${raw}'`)
  }
  return Math.round(Number(match[1]) * UNITS[unit])
}

export function escapeCommand(value, property = false) {
  const escaped = String(value).replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A')
  return property ? escaped.replace(/:/g, '%3A').replace(/,/g, '%2C') : escaped
}

export function readInputs(env, home) {
  // The runner keeps the hyphen when it maps the input name to INPUT_*.
  const mavenRepository = (env['INPUT_MAVEN-REPOSITORY'] ?? '').trim().toLowerCase() === 'true'
  const exclude = parseList(env.INPUT_EXCLUDE)
  return {
    roots: parseList(env.INPUT_PATH).map(p => expandHome(p, home)),
    include: parseList(env.INPUT_INCLUDE),
    exclude: mavenRepository ? [...exclude, ...MAVEN_BOOKKEEPING] : exclude,
    label: (env.INPUT_LABEL ?? '').trim() || 'cache',
    reportAbove: parseReportAbove(env['INPUT_REPORT-ABOVE']),
    mavenRepository,
  }
}
