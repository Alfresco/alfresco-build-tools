import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SCRIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'handle-feedback-comment.mjs');
const HEAD_SHA = '0123456789abcdef0123456789abcdef01234567';
const OPEN_UPDATE_PR = {
    COMMENTER: 'reviewer',
    COMMENTER_ROLE: 'write',
    COMMENT_ID: '42',
    PR_STATE: 'open',
    PR_HEAD_REF: 'chore/update-angular-22.0.0',
    PR_HEAD_SHA: HEAD_SHA,
    PR_HEAD_REPOSITORY: 'owner/repo',
    REPOSITORY: 'owner/repo'
};

function run(env) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'feedback-'));
    const replyFile = path.join(dir, 'reply.md');
    const outputFile = path.join(dir, 'output');
    fs.writeFileSync(outputFile, '');
    const verdict = execFileSync(process.execPath, [SCRIPT, replyFile], {
        env: { PATH: process.env.PATH, GITHUB_OUTPUT: outputFile, ...env },
        encoding: 'utf8'
    });
    return {
        verdict,
        reply: fs.existsSync(replyFile) ? fs.readFileSync(replyFile, 'utf8') : undefined,
        output: fs.readFileSync(outputFile, 'utf8')
    };
}

test('accepts an approval with targets and writes its scope', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular approve batch-001 E01:2 auto' });

    assert.equal(result.verdict, 'accepted');
    assert.equal(result.output, 'batch=batch-001\ntargets=E01:2 auto\n');
    assert.match(result.reply, /Approval received/);
    assert.match(result.reply, new RegExp(`sha=${HEAD_SHA} batch=batch-001 targets=E01:2,auto by=reviewer comment=42`));
});

test('replies to help without an approval', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular help' });

    assert.equal(result.verdict, 'info');
    assert.equal(result.output, '');
    assert.match(result.reply, /\| Command \| What it does \|/);
});

test('ignores a comment that only looks like a command', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular-foo approve batch-001' });

    assert.equal(result.verdict, 'ignored');
    assert.equal(result.reply, undefined);
    assert.equal(result.output, '');
});

test('rejects a commenter without write access', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENTER_ROLE: 'read', COMMENT_BODY: '/update-angular approve batch-001' });

    assert.equal(result.verdict, 'rejected');
    assert.match(result.reply, /Only people with write access/);
    assert.equal(result.output, '');
});

test('rejects a pull request from a fork', () => {
    const result = run({ ...OPEN_UPDATE_PR, PR_HEAD_REPOSITORY: 'fork/repo', COMMENT_BODY: '/update-angular approve batch-001' });

    assert.equal(result.verdict, 'rejected');
    assert.match(result.reply, /comes from a fork/);
});

test('rejects a branch not opened by the update workflow', () => {
    const result = run({ ...OPEN_UPDATE_PR, PR_HEAD_REF: 'feature/x', COMMENT_BODY: '/update-angular approve batch-001' });

    assert.equal(result.verdict, 'rejected');
    assert.match(result.reply, /chore\/update-angular-<version>/);
});

test('rejects an approval without a batch', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular approve' });

    assert.equal(result.verdict, 'rejected');
    assert.match(result.reply, /batch-001/);
});

test('rejects a target that is not a part of a triage comment', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular approve batch-001 ../secret' });

    assert.equal(result.verdict, 'rejected');
    assert.match(result.reply, /is not a part of a triage comment/);
    assert.equal(result.output, '');
});

test('does not run shell syntax from the comment', () => {
    const result = run({ ...OPEN_UPDATE_PR, COMMENT_BODY: '/update-angular approve batch-001 $(touch /tmp/pwned)' });

    assert.equal(result.verdict, 'rejected');
    assert.equal(result.output, '');
});
