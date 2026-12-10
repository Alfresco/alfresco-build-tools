import assert from 'node:assert/strict'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, it } from 'node:test'
import {
  compareSnapshots, escapeCommand, expandHome, formatBytes, mavenOrigin, parseList, readInputs, renderNotice,
  renderSummary, shouldReport, takeSnapshot, totalBytes,
} from './stats.mjs'

let root

/** Writes a file under root, either `size` bytes or the given string content. */
function file(rel, content) {
  const full = join(root, rel)
  mkdirSync(join(full, '..'), { recursive: true })
  writeFileSync(full, typeof content === 'string' ? content : 'x'.repeat(content))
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
      installedFiles: 0,
      installedBytes: 0,
      reusedPercent: 75,
      added: [{ file: '/c/n.jar', size: 100, updated: false }],
    })
  })

  it('counts a restored file rewritten during the job as reused when its origin is unknown', () => {
    const stats = compareSnapshots({ '/c/a.jar': [100, 1] }, { '/c/a.jar': [300, 2] })
    assert.equal(stats.reusedPercent, 100)
    assert.equal(stats.updatedFiles, 0)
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

  describe('with an origin lookup', () => {
    const origins = { '/c/own.war': 'local', '/c/dep.jar': 'remote', '/c/snap.jar': 'remote', '/c/mod.jar': 'local' }
    const origin = file => origins[file] ?? null
    const before = { '/c/kept.jar': [100, 1], '/c/snap.jar': [100, 1], '/c/mod.jar': [100, 1], '/c/meta.xml': [1, 1] }
    const after = {
      '/c/kept.jar': [100, 1],
      '/c/snap.jar': [120, 2],
      '/c/mod.jar': [150, 2],
      '/c/meta.xml': [2, 2],
      '/c/own.war': [500, 2],
      '/c/dep.jar': [40, 2],
      '/c/unlisted.sha1': [10, 2],
    }
    const stats = compareSnapshots(before, after, origin)

    it('leaves out new and rewritten files installed by the job', () => {
      assert.equal(stats.installedFiles, 2)
      assert.equal(stats.installedBytes, 650)
      assert.ok(!stats.added.some(a => a.file === '/c/own.war' || a.file === '/c/mod.jar'))
    })

    it('counts new downloaded or unlisted files as new', () => {
      assert.equal(stats.newFiles, 2)
      assert.equal(stats.newBytes, 50)
    })

    it('counts restored files downloaded again as updated, and only those', () => {
      assert.equal(stats.updatedFiles, 1)
      assert.equal(stats.updatedBytes, 120)
      assert.deepEqual(stats.added[0], { file: '/c/snap.jar', size: 120, updated: true })
    })

    it('stops counting a re-downloaded file as served from cache', () => {
      // served: kept.jar 100 + mod.jar 100 + meta.xml 1; downloaded: 50 new + 120 updated
      assert.equal(stats.reusedPercent, (201 / (201 + 170)) * 100)
    })
  })

  it('skips files the lookup reports as local copies of another file', () => {
    const after = { '/c/s/a-1.0-20261203.120000-1.jar': [30, 5], '/c/s/a-1.0-SNAPSHOT.jar': [30, 5] }
    const origin = file => (file.endsWith('-SNAPSHOT.jar') ? 'copy' : 'remote')
    const stats = compareSnapshots({}, after, origin)
    assert.equal(stats.newFiles, 1)
    assert.equal(stats.newBytes, 30)
    assert.equal(stats.installedFiles, 0)
  })

  it('passes the end-of-job snapshot to the lookup', () => {
    const after = { '/c/a.jar': [1, 1] }
    let seen
    compareSnapshots({}, after, (_, snapshot) => {
      seen = snapshot
      return null
    })
    assert.equal(seen, after)
  })
})

describe('mavenOrigin', () => {
  function remoteRepositories(dir, ...lines) {
    file(`${dir}/_remote.repositories`, ['#NOTE: internal file', '#Wed Dec 03', ...lines].join('\n'))
  }

  it('reads where each artifact came from', () => {
    remoteRepositories('org/a/1.0', 'a-1.0.jar>central=', 'a-1.0.pom>=')
    assert.equal(mavenOrigin(join(root, 'org/a/1.0/a-1.0.jar')), 'remote')
    assert.equal(mavenOrigin(join(root, 'org/a/1.0/a-1.0.pom')), 'local')
  })

  it('treats an artifact both downloaded and installed as installed', () => {
    remoteRepositories('org/a/1.0', 'a-1.0.jar>central=', 'a-1.0.jar>=')
    assert.equal(mavenOrigin(join(root, 'org/a/1.0/a-1.0.jar')), 'local')
  })

  it('returns null for unlisted files or folders without the file', () => {
    remoteRepositories('org/a/1.0', 'a-1.0.jar>central=')
    assert.equal(mavenOrigin(join(root, 'org/a/1.0/maven-metadata-central.xml')), null)
    assert.equal(mavenOrigin(join(root, 'org/b/1.0/b-1.0.jar')), null)
  })

  describe('snapshot normalization', () => {
    const dir = 'org/s/1.0-SNAPSHOT'
    const path = name => join(root, dir, name)

    // Maven Resolver copies a downloaded timestamped SNAPSHOT to its -SNAPSHOT name, keeping size and mtime.
    function download(copyMtime = 1) {
      remoteRepositories(dir, 's-1.0-20261203.120000-1.jar>nexus=', 's-1.0-SNAPSHOT.jar>nexus=')
      file(`${dir}/s-1.0-20261203.120000-1.jar`, 30)
      file(`${dir}/s-1.0-SNAPSHOT.jar`, 30)
      utimesSync(path('s-1.0-20261203.120000-1.jar'), 1, 1)
      utimesSync(path('s-1.0-SNAPSHOT.jar'), 1, copyMtime)
      return takeSnapshot([root], [], [])
    }

    it('reports the -SNAPSHOT copy of a timestamped download as a copy', () => {
      const after = download()
      assert.equal(mavenOrigin(path('s-1.0-SNAPSHOT.jar'), after), 'copy')
      assert.equal(mavenOrigin(path('s-1.0-20261203.120000-1.jar'), after), 'remote')
    })

    it('does not treat a -SNAPSHOT file as a copy when its mtime differs', () => {
      const after = download(2)
      assert.equal(mavenOrigin(path('s-1.0-SNAPSHOT.jar'), after), 'remote')
    })

    it('does not treat a locally installed -SNAPSHOT file as a copy', () => {
      remoteRepositories(dir, 's-1.0-SNAPSHOT.jar>=')
      file(`${dir}/s-1.0-SNAPSHOT.jar`, 30)
      assert.equal(mavenOrigin(path('s-1.0-SNAPSHOT.jar'), takeSnapshot([root], [], [])), 'local')
    })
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
    installedFiles: 0,
    installedBytes: 0,
    reusedPercent: 75,
    added: [{ file: '/home/u/.m2/repository/org/a/1.0/a-1.0.jar', size: 1024 ** 2, updated: false }],
  }

  it('renders a markdown table with the reuse ratio', () => {
    const md = renderSummary('maven', stats, ['/home/u/.m2/repository'])
    assert.match(md, /### Cache stats: maven/)
    assert.match(md, /\| Restored from cache \| 2 \| 3\.0 MiB \|/)
    assert.match(md, /\| Downloaded \| 1 \| 1\.0 MiB \|/)
    assert.match(md, /\*\*75\.0%\*\*/)
  })

  it('lists the largest added files relative to their root', () => {
    const md = renderSummary('maven', stats, ['/home/u/.m2/repository'])
    assert.match(md, /\| `org\/a\/1\.0\/a-1\.0\.jar` \| 1\.0 MiB \|/)
  })

  it('leaves out the updated and installed rows when there are none', () => {
    const md = renderSummary('maven', stats, ['/home/u/.m2/repository'])
    assert.doesNotMatch(md, /Downloaded again/)
    assert.doesNotMatch(md, /Installed by the job/)
  })

  it('shows re-downloaded and installed files, and marks re-downloads in the list', () => {
    const md = renderSummary('maven', {
      ...stats,
      updatedFiles: 1,
      updatedBytes: 2048,
      installedFiles: 3,
      installedBytes: 400 * 1024 ** 2,
      added: [...stats.added, { file: '/home/u/.m2/repository/org/b/b-SNAPSHOT.jar', size: 2048, updated: true }],
    }, ['/home/u/.m2/repository'])
    assert.match(md, /\| Downloaded again \| 1 \| 2\.0 KiB \|/)
    assert.match(md, /\| Installed by the job \(not counted\) \| 3 \| 400\.0 MiB \|/)
    assert.match(md, /\| `org\/b\/b-SNAPSHOT\.jar` \(downloaded again\) \| 2\.0 KiB \|/)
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
    assert.doesNotMatch(md, /Largest files downloaded/)
  })
})

describe('renderNotice', () => {
  const base = { newFiles: 2, newBytes: 1024, updatedFiles: 0, updatedBytes: 0, installedFiles: 0, installedBytes: 0 }

  it('lists the downloads and the share served from cache, one aligned row each', () => {
    assert.equal(renderNotice({ ...base, reusedPercent: 99.44 }), [
      'Downloaded:           1.0 KiB in 2 new file(s)',
      'Served from cache:    99.4%',
    ].join('\n'))
  })

  it('adds rows for files downloaded again and installed by the job when there are any', () => {
    assert.equal(renderNotice({
      ...base, updatedFiles: 1, updatedBytes: 512, installedFiles: 3, installedBytes: 2048, reusedPercent: 50,
    }), [
      'Downloaded:           1.0 KiB in 2 new file(s)',
      'Downloaded again:     512 B in 1 file(s)',
      'Served from cache:    50.0%',
      'Installed by the job: 2.0 KiB (not counted)',
    ].join('\n'))
  })
})

describe('totalBytes', () => {
  it('sums the sizes in a snapshot', () => {
    assert.equal(totalBytes({ '/c/a': [10, 1], '/c/b': [5, 2] }), 15)
    assert.equal(totalBytes({}), 0)
  })
})

describe('shouldReport', () => {
  const mib = 1024 ** 2
  const stats = (newBytes, updatedBytes = 0) => ({ newBytes, updatedBytes })

  it('reports only when the job downloaded more bytes than the threshold', () => {
    assert.equal(shouldReport(stats(400 * mib), 50 * mib), true)
    assert.equal(shouldReport(stats(2 * mib), 50 * mib), false)
    assert.equal(shouldReport(stats(50 * mib), 50 * mib), false)
    assert.equal(shouldReport(stats(1), 0), true)
    assert.equal(shouldReport(stats(0), 0), false)
  })

  it('counts files downloaded again toward the threshold', () => {
    assert.equal(shouldReport(stats(30 * mib, 30 * mib), 50 * mib), true)
  })
})

describe('readInputs', () => {
  const read = value => readInputs({ INPUT_PATH: '/c', 'INPUT_REPORT-ABOVE': value }, '/h').reportAbove

  it('defaults report-above to 50 MiB', () => {
    assert.equal(readInputs({ INPUT_PATH: '/c' }, '/h').reportAbove, 50 * 1024 ** 2)
    assert.equal(read(' '), 50 * 1024 ** 2)
  })

  it('reads report-above as a size with an optional binary unit', () => {
    assert.equal(read('0'), 0)
    assert.equal(read('512'), 512)
    assert.equal(read('512B'), 512)
    assert.equal(read('1.5 KiB'), 1536)
    assert.equal(read('100MiB'), 100 * 1024 ** 2)
    assert.equal(read('2gib'), 2 * 1024 ** 3)
  })

  it('turns maven-repository on only for true', () => {
    const maven = value => readInputs({ INPUT_PATH: '/c', 'INPUT_MAVEN-REPOSITORY': value }, '/h').mavenRepository
    assert.equal(readInputs({ INPUT_PATH: '/c' }, '/h').mavenRepository, false)
    assert.equal(maven('true'), true)
    assert.equal(maven(' TRUE '), true)
    assert.equal(maven('false'), false)
  })

  it('adds the Maven resolver bookkeeping files to exclude in maven-repository mode', () => {
    const exclude = maven => readInputs({
      INPUT_PATH: '/c', INPUT_EXCLUDE: 'org/own/**', 'INPUT_MAVEN-REPOSITORY': maven,
    }, '/h').exclude
    assert.deepEqual(exclude('false'), ['org/own/**'])
    assert.deepEqual(exclude('true'), [
      'org/own/**',
      '**/_remote.repositories',
      '**/*.lastUpdated',
      '**/resolver-status.properties',
      '**/maven-metadata-local.xml',
    ])
  })

  it('rejects a report-above that is not a size', () => {
    assert.throws(() => read('abc'), /report-above/)
    assert.throws(() => read('-1MiB'), /report-above/)
    assert.throws(() => read('50MB'), /report-above/)
  })
})

describe('escapeCommand', () => {
  it('escapes workflow command data and properties', () => {
    assert.equal(escapeCommand('75% done\nok'), '75%25 done%0Aok')
    assert.equal(escapeCommand('a: b, c', true), 'a%3A b%2C c')
  })
})
