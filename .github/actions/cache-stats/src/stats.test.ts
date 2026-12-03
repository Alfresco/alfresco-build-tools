import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { compareSnapshots, expandHome, formatBytes, parseList, renderSummary, takeSnapshot } from './stats'

let root: string

function file(rel: string, size: number): void {
  const full = join(root, rel)
  mkdirSync(join(full, '..'), { recursive: true })
  writeFileSync(full, 'x'.repeat(size))
}

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'cache-stats-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('parseList', () => {
  it('splits lines and commas, trimming blanks', () => {
    expect(parseList(' a/b \n\n c , d\n')).toEqual(['a/b', 'c', 'd'])
  })
})

describe('expandHome', () => {
  it('expands a leading tilde only', () => {
    expect(expandHome('~/.m2/repository', '/home/u')).toBe('/home/u/.m2/repository')
    expect(expandHome('~', '/home/u')).toBe('/home/u')
    expect(expandHome('/opt/~cache', '/home/u')).toBe('/opt/~cache')
  })
})

describe('takeSnapshot', () => {
  it('records the size of every file under the roots', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    expect(takeSnapshot([root], [], [])).toEqual({
      [join(root, 'org/a/a.jar')]: 10,
      [join(root, 'org/a/a.pom')]: 3,
    })
  })

  it('applies include and exclude globs relative to the root', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    file('org/a/_remote.repositories', 1)
    file('com/own/own.jar', 7)
    expect(Object.keys(takeSnapshot([root], ['**/*.jar', '**/*.pom'], ['com/own/**'])).sort()).toEqual([
      join(root, 'org/a/a.jar'),
      join(root, 'org/a/a.pom'),
    ])
  })

  it('treats a missing root as empty', () => {
    expect(takeSnapshot([join(root, 'missing')], [], [])).toEqual({})
  })

  it('does not follow symlinks', () => {
    file('real/a.jar', 5)
    symlinkSync(join(root, 'real'), join(root, 'link'))
    expect(Object.keys(takeSnapshot([root], [], []))).toEqual([join(root, 'real/a.jar')])
  })
})

describe('compareSnapshots', () => {
  it('counts files that were not there after the restore as new', () => {
    const before = { '/c/a.jar': 100, '/c/b.jar': 200 }
    const after = { '/c/a.jar': 100, '/c/b.jar': 200, '/c/n.jar': 100 }
    expect(compareSnapshots(before, after)).toEqual({
      restoredFiles: 2,
      restoredBytes: 300,
      newFiles: 1,
      newBytes: 100,
      reusedPercent: 75,
    })
  })

  it('reports 0% reuse on a cold cache and 100% when nothing was downloaded', () => {
    expect(compareSnapshots({}, { '/c/a.jar': 5 }).reusedPercent).toBe(0)
    expect(compareSnapshots({ '/c/a.jar': 5 }, { '/c/a.jar': 5 }).reusedPercent).toBe(100)
    expect(compareSnapshots({}, {}).reusedPercent).toBe(100)
  })
})

describe('formatBytes', () => {
  it('uses binary units with one decimal', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1536)).toBe('1.5 KiB')
    expect(formatBytes(5 * 1024 ** 3)).toBe('5.0 GiB')
  })
})

describe('renderSummary', () => {
  it('renders a markdown table with the reuse ratio', () => {
    const md = renderSummary('maven', {
      restoredFiles: 2, restoredBytes: 3 * 1024 ** 2, newFiles: 1, newBytes: 1024 ** 2, reusedPercent: 75,
    })
    expect(md).toContain('### Cache stats: maven')
    expect(md).toContain('| Restored from cache | 2 | 3.0 MiB |')
    expect(md).toContain('| Added during the job | 1 | 1.0 MiB |')
    expect(md).toContain('**75.0%**')
  })
})
