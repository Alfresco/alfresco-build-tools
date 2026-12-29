import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'triage-failures.mjs');
const HEAD_SHA = '0123456789abcdef0123456789abcdef01234567';

function triage(...extraArguments) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'triage-'));
    const [validation, logs, out] = ['validation', 'logs', 'out'].map((name) => path.join(dir, name));
    [validation, logs, out].forEach((folder) => fs.mkdirSync(folder));
    const status = execFileSync(process.execPath, [SCRIPT, validation, logs, out, '', HEAD_SHA, ...extraArguments], {
        cwd: dir,
        env: { PATH: process.env.PATH },
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe']
    });
    return { status, out, dir };
}

test('completes with an empty matrix when nothing failed', () => {
    const { status, out } = triage();

    assert.equal(status, 'completed');
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(out, 'matrix.json'), 'utf8')), []);
    assert.ok(fs.existsSync(path.join(out, 'triage-report.md')));
});

test('reads a custom configuration file', () => {
    const config = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'triage-config-')), 'config.json');
    const bundled = JSON.parse(fs.readFileSync(path.join(path.dirname(SCRIPT), 'triage-config.json'), 'utf8'));
    fs.writeFileSync(config, JSON.stringify({ ...bundled, localSelectorPrefixes: ['zzz-'] }));

    assert.equal(triage(config).status, 'completed');
});

test('fails when the configuration file does not exist', () => {
    assert.throws(() => triage('/does/not/exist.json'));
});
