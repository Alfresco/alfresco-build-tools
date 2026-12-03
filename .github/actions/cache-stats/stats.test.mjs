import assert from 'node:assert/strict'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, it } from 'node:test'
import {
  compareSnapshots, escapeCommand, expandHome, formatBytes, parseList, readInputs, renderSummary, shouldReport,
  takeSnapshot,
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

  it('keeps commas inside glob braces', () => {
    assert.deepEqual(parseList('**/*.{jar,pom}, a/{b,c}/**\nd'), ['**/*.{jar,pom}', 'a/{b,c}/**', 'd'])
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
  it('records the size and modification time of every file under the roots', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    const jar = join(root, 'org/a/a.jar')
    const pom = join(root, 'org/a/a.pom')
    assert.deepEqual(takeSnapshot([root], [], []), {
      [jar]: [10, statSync(jar).mtimeMs],
      [pom]: [3, statSync(pom).mtimeMs],
    })
  })

  it('matches brace globs from a comma-separated input', () => {
    file('org/a/a.jar', 10)
    file('org/a/a.pom', 3)
    file('org/a/a.sha1', 1)
    const include = readInputs({ INPUT_PATH: root, INPUT_INCLUDE: '**/*.{jar,pom}' }, '/h').include
    assert.deepEqual(Object.keys(takeSnapshot([root], include, [])).sort(), [
      join(root, 'org/a/a.jar'),
      join(root, 'org/a/a.pom'),
    ])
  })

  it('fails on an unreadable directory instead of skipping it', { skip: process.getuid?.() === 0 }, () => {
    file('locked/a.jar', 5)
    chmodSync(join(root, 'locked'), 0)
    try {
      assert.throws(() => takeSnapshot([root], [], []), { code: 'EACCES' })
    } finally {
      chmodSync(join(root, 'locked'), 0o755)
    }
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
    const before = { '/c/a.jar': [100, 1], '/c/b.jar': [200, 1] }
    const after = { '/c/a.jar': [100, 1], '/c/b.jar': [200, 1], '/c/n.jar': [100, 2] }
    assert.deepEqual(compareSnapshots(before, after), {
      restoredFiles: 2,
      restoredBytes: 300,
      newFiles: 1,
      newBytes: 100,
      updatedFiles: 0,
      updatedBytes: 0,
      reusedPercent: 75,
      added: [{ file: '/c/n.jar', size: 100, updated: false }],
    })
  })

  it('counts restored files rewritten during the job as downloaded, not reused', () => {
    const before = { '/c/a.jar': [100, 1], '/c/s.jar': [100, 1], '/c/t.jar': [100, 1] }
    const after = { '/c/a.jar': [100, 1], '/c/s.jar': [300, 2], '/c/t.jar': [100, 5] }
    const stats = compareSnapshots(before, after)
    assert.equal(stats.updatedFiles, 2)
    assert.equal(stats.updatedBytes, 400)
    assert.equal(stats.reusedPercent, 20)
    assert.deepEqual(stats.added, [
      { file: '/c/s.jar', size: 300, updated: true },
      { file: '/c/t.jar', size: 100, updated: true },
    ])
  })

  it('still counts restored files deleted during the job as reused', () => {
    assert.equal(compareSnapshots({ '/c/a.jar': [100, 1] }, {}).reusedPercent, 100)
  })

  it('lists the added files largest first', () => {
    const after = { '/c/s.pom': [1, 1], '/c/l.jar': [300, 1], '/c/m.jar': [20, 1] }
    assert.deepEqual(compareSnapshots({}, after).added.map(a => a.file), ['/c/l.jar', '/c/m.jar', '/c/s.pom'])
  })

  it('reports 0% reuse on a cold cache and 100% when nothing was downloaded', () => {
    assert.equal(compareSnapshots({}, { '/c/a.jar': [5, 1] }).reusedPercent, 0)
    assert.equal(compareSnapshots({ '/c/a.jar': [5, 1] }, { '/c/a.jar': [5, 1] }).reusedPercent, 100)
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
  const stats = {
    restoredFiles: 2,
    restoredBytes: 3 * 1024 ** 2,
    newFiles: 1,
    newBytes: 1024 ** 2,
    updatedFiles: 0,
    updatedBytes: 0,
    reusedPercent: 75,
    added: [{ file: '/home/u/.m2/repository/org/a/1.0/a-1.0.jar', size: 1024 ** 2, updated: false }],
  }

  it('renders a markdown table with the reuse ratio', () => {
    const md = renderSummary('maven', stats, ['/home/u/.m2/repository'])
    assert.match(md, /### Cache stats: maven/)
    assert.match(md, /\| Restored from cache \| 2 \| 3\.0 MiB \|/)
    assert.match(md, /\| Added during the job \| 1 \| 1\.0 MiB \|/)
    assert.match(md, /\*\*75\.0%\*\*/)
  })

  it('lists the largest added files relative to their root', () => {
    const md = renderSummary('maven', stats, ['/home/u/.m2/repository'])
    assert.match(md, /\| `org\/a\/1\.0\/a-1\.0\.jar` \| 1\.0 MiB \|/)
  })

  it('shows files rewritten during the job and marks them in the list', () => {
    const md = renderSummary('maven', {
      ...stats,
      updatedFiles: 1,
      updatedBytes: 2048,
      added: [...stats.added, { file: '/home/u/.m2/repository/org/b/b-SNAPSHOT.jar', size: 2048, updated: true }],
    }, ['/home/u/.m2/repository'])
    assert.match(md, /\| Updated during the job \| 1 \| 2\.0 KiB \|/)
    assert.match(md, /\| `org\/b\/b-SNAPSHOT\.jar` \(updated\) \| 2\.0 KiB \|/)
  })

  it('caps the list and says how many files it left out', () => {
    const added = Array.from({ length: 12 }, (_, i) => ({ file: `/r/f${i}.jar`, size: 100 - i }))
    const md = renderSummary('maven', { ...stats, newFiles: 12, added }, ['/r'], 10)
    assert.match(md, /`f9\.jar`/)
    assert.doesNotMatch(md, /`f10\.jar`/)
    assert.match(md, /2 smaller file\(s\) not shown/)
  })

  it('omits the list when nothing was added', () => {
    const md = renderSummary('maven', { ...stats, newFiles: 0, newBytes: 0, added: [] }, ['/r'])
    assert.doesNotMatch(md, /Largest files added/)
  })
})

describe('shouldReport', () => {
  it('reports only when reuse is below the threshold', () => {
    assert.equal(shouldReport({ reusedPercent: 84.6 }, 95), true)
    assert.equal(shouldReport({ reusedPercent: 99.9 }, 95), false)
    assert.equal(shouldReport({ reusedPercent: 95 }, 95), false)
    assert.equal(shouldReport({ reusedPercent: 99.9 }, 100), true)
  })
})

describe('readInputs', () => {
  it('defaults report-below to 95', () => {
    assert.equal(readInputs({ INPUT_PATH: '/c' }, '/h').reportBelow, 95)
    assert.equal(readInputs({ INPUT_PATH: '/c', 'INPUT_REPORT-BELOW': ' ' }, '/h').reportBelow, 95)
  })

  it('reads report-below as a percentage', () => {
    assert.equal(readInputs({ INPUT_PATH: '/c', 'INPUT_REPORT-BELOW': '100' }, '/h').reportBelow, 100)
  })

  it('rejects a report-below outside 0-100', () => {
    assert.throws(() => readInputs({ INPUT_PATH: '/c', 'INPUT_REPORT-BELOW': 'abc' }, '/h'), /report-below/)
    assert.throws(() => readInputs({ INPUT_PATH: '/c', 'INPUT_REPORT-BELOW': '101' }, '/h'), /report-below/)
  })
})

describe('escapeCommand', () => {
  it('escapes workflow command data and properties', () => {
    assert.equal(escapeCommand('75% done\nok'), '75%25 done%0Aok')
    assert.equal(escapeCommand('a: b, c', true), 'a%3A b%2C c')
  })
})
