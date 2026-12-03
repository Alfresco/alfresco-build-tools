import assert from 'node:assert/strict'
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, it } from 'node:test'
import {
  compareSnapshots, escapeCommand, expandHome, formatBytes, parseList, renderSummary, takeSnapshot,
} from './stats.mjs'

let root

function file(rel, size) {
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
    assert.deepEqual(parseList(' a/b \n\n c , d\n'), ['a/b', 'c', 'd'])
    assert.deepEqual(parseList(undefined), [])
  })
})

describe('expandHome', () => {
  it('expands a leading tilde only', () => {
    assert.equal(expandHome('~/.m2/repository', '/home/u'), '/home/u/.m2/repository')
    assert.equal(expandHome('~', '/home/u'), '/home/u')
    assert.equal(expandHome('/opt/~cache', '/home/u'), '/opt/~cache')
  })
})

describe('takeSnapshot', () => {
  it('records the size of every file under the roots', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    assert.deepEqual(takeSnapshot([root], [], []), {
      [join(root, 'org/a/a.jar')]: 10,
      [join(root, 'org/a/a.pom')]: 3,
    })
  })

  it('applies include and exclude globs relative to the root', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    file('org/a/_remote.repositories', 1)
    file('com/own/own.jar', 7)
    assert.deepEqual(Object.keys(takeSnapshot([root], ['**/*.jar', '**/*.pom'], ['com/own/**'])).sort(), [
      join(root, 'org/a/a.jar'),
      join(root, 'org/a/a.pom'),
    ])
  })

  it('treats a missing root as empty', () => {
    assert.deepEqual(takeSnapshot([join(root, 'missing')], [], []), {})
  })

  it('does not follow symlinks', () => {
    file('real/a.jar', 5)
    symlinkSync(join(root, 'real'), join(root, 'link'))
    assert.deepEqual(Object.keys(takeSnapshot([root], [], [])), [join(root, 'real/a.jar')])
  })
})

describe('compareSnapshots', () => {
  it('counts files that were not there after the restore as new', () => {
    const before = { '/c/a.jar': 100, '/c/b.jar': 200 }
    const after = { '/c/a.jar': 100, '/c/b.jar': 200, '/c/n.jar': 100 }
    assert.deepEqual(compareSnapshots(before, after), {
      restoredFiles: 2,
      restoredBytes: 300,
      newFiles: 1,
      newBytes: 100,
      reusedPercent: 75,
    })
  })

  it('reports 0% reuse on a cold cache and 100% when nothing was downloaded', () => {
    assert.equal(compareSnapshots({}, { '/c/a.jar': 5 }).reusedPercent, 0)
    assert.equal(compareSnapshots({ '/c/a.jar': 5 }, { '/c/a.jar': 5 }).reusedPercent, 100)
    assert.equal(compareSnapshots({}, {}).reusedPercent, 100)
  })
})

describe('formatBytes', () => {
  it('uses binary units with one decimal', () => {
    assert.equal(formatBytes(512), '512 B')
    assert.equal(formatBytes(1536), '1.5 KiB')
    assert.equal(formatBytes(5 * 1024 ** 3), '5.0 GiB')
  })
})

describe('renderSummary', () => {
  it('renders a markdown table with the reuse ratio', () => {
    const md = renderSummary('maven', {
      restoredFiles: 2, restoredBytes: 3 * 1024 ** 2, newFiles: 1, newBytes: 1024 ** 2, reusedPercent: 75,
    })
    assert.match(md, /### Cache stats: maven/)
    assert.match(md, /\| Restored from cache \| 2 \| 3\.0 MiB \|/)
    assert.match(md, /\| Added during the job \| 1 \| 1\.0 MiB \|/)
    assert.match(md, /\*\*75\.0%\*\*/)
  })
})

describe('escapeCommand', () => {
  it('escapes workflow command data and properties', () => {
    assert.equal(escapeCommand('75% done\nok'), '75%25 done%0Aok')
    assert.equal(escapeCommand('a: b, c', true), 'a%3A b%2C c')
  })
})
