import { lstatSync, readdirSync } from 'fs'
import { join, matchesGlob, relative, sep } from 'path'

/** Absolute file path to size in bytes. */
export type Snapshot = Record<string, number>

export interface CacheStats {
  restoredFiles: number
  restoredBytes: number
  newFiles: number
  newBytes: number
  reusedPercent: number
}

export function parseList(input: string): string[] {
  return input.split(/[\n,]/).map(s => s.trim()).filter(s => s.length > 0)
}

export function expandHome(p: string, home: string): string {
  if (p === '~') return home
  return p.startsWith('~/') ? join(home, p.slice(2)) : p
}

function matchesAny(rel: string, globs: string[]): boolean {
  return globs.some(g => matchesGlob(rel, g))
}

function* walk(dir: string): Generator<string> {
  let entries
  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch {
    return
  }
  // Manual walk: readdirSync's own recursive mode follows symlinked directories.
  for (const entry of entries) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(full)
    else if (entry.isFile()) yield full
  }
}

export function takeSnapshot(roots: string[], include: string[], exclude: string[]): Snapshot {
  const snapshot: Snapshot = {}
  for (const root of roots) {
    for (const full of walk(root)) {
      const rel = relative(root, full).split(sep).join('/')
      if (include.length > 0 && !matchesAny(rel, include)) continue
      if (matchesAny(rel, exclude)) continue
      snapshot[full] = lstatSync(full).size
    }
  }
  return snapshot
}

export function compareSnapshots(before: Snapshot, after: Snapshot): CacheStats {
  let restoredBytes = 0
  for (const size of Object.values(before)) restoredBytes += size
  let newFiles = 0
  let newBytes = 0
  for (const [file, size] of Object.entries(after)) {
    if (!(file in before)) {
      newFiles++
      newBytes += size
    }
  }
  const total = restoredBytes + newBytes
  return {
    restoredFiles: Object.keys(before).length,
    restoredBytes,
    newFiles,
    newBytes,
    reusedPercent: total === 0 ? 100 : (restoredBytes / total) * 100,
  }
}

export function formatBytes(bytes: number): string {
  const units = ['KiB', 'MiB', 'GiB', 'TiB']
  if (bytes < 1024) return `${bytes} B`
  let value = bytes
  let unit = ''
  for (const u of units) {
    if (value < 1024) break
    value /= 1024
    unit = u
  }
  return `${value.toFixed(1)} ${unit}`
}

export function renderSummary(label: string, stats: CacheStats): string {
  return [
    `### Cache stats: ${label}`,
    '',
    '| | Files | Size |',
    '| --- | ---: | ---: |',
    `| Restored from cache | ${stats.restoredFiles} | ${formatBytes(stats.restoredBytes)} |`,
    `| Added during the job | ${stats.newFiles} | ${formatBytes(stats.newBytes)} |`,
    '',
    `Served from cache: **${stats.reusedPercent.toFixed(1)}%** of the bytes.`,
    '',
  ].join('\n')
}
