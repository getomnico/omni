import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import type { Grant } from '../src/local/paths.ts';
import { capContent, parseToolRequest, RESULT_CAP_BYTES, type ToolRequest } from '../src/local/protocol.ts';
import { execute, MAX_FILE_BYTES } from '../src/local/tools.ts';

interface Fixture {
    root: string;
    grant: Grant;
    grants: Map<string, Grant>;
    run: (tool: string, input: Record<string, unknown>, approvalId?: string | null) => ReturnType<typeof execute>;
    cleanup: () => void;
}

function fixture(): Fixture {
    const base = realpathSync(mkdtempSync(path.join(tmpdir(), 'omni-tools-')));
    const root = path.join(base, 'project');
    const files: Record<string, string> = {
        '.gitignore': 'dist/\n*.log\n',
        'README.md': '# Project\nSee src.\n',
        'src/main.ts': 'export function main() {\n    return 42;\n}\n',
        'src/util.ts': 'export const answer = 42;\nexport const name = "util";\n',
        'src/nested/.gitignore': 'generated.ts\n',
        'src/nested/generated.ts': 'const answer = 42;\n',
        'src/nested/deep.ts': 'export const deep = true;\n',
        'dist/bundle.js': 'const answer = 42;\n',
        'debug.log': 'answer 42\n',
        'node_modules/lib/index.js': 'const answer = 42;\n',
        '.git/config': 'answer = 42\n',
        '.env': 'SECRET=42\n',
        '.ssh/id_rsa': 'answer 42\n',
    };
    for (const [rel, content] of Object.entries(files)) {
        mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
        writeFileSync(path.join(root, rel), content);
    }
    writeFileSync(path.join(root, 'image.png'), Buffer.from([0x89, 0x50, 0x4e, 0x47, 0, 0, 0, 0x0d, 42]));
    const grant: Grant = { rootId: 'root-1', path: root, label: 'project', readOnly: false, allowEnvFiles: false };
    const grants = new Map([[grant.rootId, grant]]);
    let n = 0;
    const run = (tool: string, input: Record<string, unknown>, approvalId: string | null = null) =>
        execute(
            parseToolRequest({ id: `req-${++n}`, chat_id: 'chat', root_id: grant.rootId, tool, input, approval_id: approvalId }),
            (id) => grants.get(id) ?? null,
        );
    return { root, grant, grants, run, cleanup: () => rmSync(base, { recursive: true, force: true }) };
}

function lines(content: string | null): string[] {
    assert.notEqual(content, null);
    return content!.split('\n');
}

test('requests are parsed into concrete calls', () => {
    const request = parseToolRequest({
        id: 'a',
        chat_id: 'c',
        root_id: 'r',
        tool: 'local_grep',
        input: { pattern: 'x', case_insensitive: true },
        approval_id: null,
    });
    assert.deepEqual(request, {
        id: 'a',
        chatId: 'c',
        rootId: 'r',
        approvalId: null,
        tool: 'local_grep',
        input: { pattern: 'x', path: '.', glob: null, caseInsensitive: true },
    } satisfies ToolRequest);
    assert.throws(() => parseToolRequest({ id: 'a', chat_id: 'c', root_id: 'r', tool: 'rm_rf', input: {} }), /Unknown tool/);
    assert.throws(() => parseToolRequest({ id: 'a', chat_id: 'c', root_id: 'r', tool: 'local_read_file', input: { path: 'x', limit: 0 } }), /limit/);
    assert.throws(() => parseToolRequest({ chat_id: 'c' }), /no id/);
});

test('list_dir lists entries and hides denied ones', async () => {
    const f = fixture();
    try {
        const result = await f.run('local_list_dir', {});
        assert.ok(result.ok, result.error ?? '');
        const out = lines(result.content);
        assert.ok(out.includes('src/'));
        assert.ok(out.some((l) => l.startsWith('README.md  ')));
        assert.ok(!out.some((l) => l.startsWith('.ssh')));
        assert.ok(!out.some((l) => l.startsWith('.env')));
        assert.ok(out.some((l) => /2 entries aren't shared/.test(l)));

        const sub = await f.run('local_list_dir', { path: 'src/nested' });
        assert.deepEqual(lines(sub.content).map((l) => l.split(' ')[0]), ['.gitignore', 'deep.ts', 'generated.ts']);
        assert.match((await f.run('local_list_dir', { path: 'README.md' })).error!, /not a folder/);
    } finally {
        f.cleanup();
    }
});

test('glob respects .gitignore and skips node_modules, .git and denied files', async () => {
    const f = fixture();
    try {
        const all = await f.run('local_glob', { pattern: '**/*' });
        assert.deepEqual(lines(all.content), [
            '.gitignore',
            'README.md',
            'image.png',
            'src/main.ts',
            'src/util.ts',
            'src/nested/.gitignore',
            'src/nested/deep.ts',
        ]);
        assert.deepEqual(lines((await f.run('local_glob', { pattern: '*.ts' })).content), [
            'src/main.ts',
            'src/util.ts',
            'src/nested/deep.ts',
        ]);
        assert.deepEqual(lines((await f.run('local_glob', { pattern: '*.ts', path: 'src/nested' })).content), [
            'src/nested/deep.ts',
        ]);
        assert.match((await f.run('local_glob', { pattern: '*.rs' })).content!, /No files match/);
    } finally {
        f.cleanup();
    }
});

test('grep finds lines, skips ignored and binary files, and handles hostile patterns', async () => {
    const f = fixture();
    try {
        const result = await f.run('local_grep', { pattern: '42' });
        assert.deepEqual(lines(result.content), ['src/main.ts:2:     return 42;', 'src/util.ts:1: export const answer = 42;']);

        const filtered = await f.run('local_grep', { pattern: 'EXPORT', case_insensitive: true, glob: 'src/nested/*' });
        assert.deepEqual(lines(filtered.content), ['src/nested/deep.ts:1: export const deep = true;']);

        // Exponential in a backtracking engine; linear in RE2.
        writeFileSync(path.join(f.root, 'src', 'aaa.txt'), 'a'.repeat(5000));
        const started = Date.now();
        const hostile = await f.run('local_grep', { pattern: '(a+)+b' });
        assert.ok(hostile.ok);
        assert.ok(Date.now() - started < 5000);

        assert.match((await f.run('local_grep', { pattern: '(' })).error!, /Invalid pattern/);
    } finally {
        f.cleanup();
    }
});

test('read_file numbers lines, pages with offset and limit, and refuses big files', async () => {
    const f = fixture();
    try {
        assert.deepEqual(lines((await f.run('local_read_file', { path: 'src/main.ts' })).content), [
            '1\texport function main() {',
            '2\t    return 42;',
            '3\t}',
        ]);
        assert.deepEqual(lines((await f.run('local_read_file', { path: 'src/main.ts', offset: 2, limit: 1 })).content), [
            '2\t    return 42;',
            '[Lines 2 to 2 of 3. Use offset to read more.]',
        ]);
        assert.match((await f.run('local_read_file', { path: 'image.png' })).content!, /binary file/);
        assert.match((await f.run('local_read_file', { path: 'src' })).error!, /is a folder/);
        assert.match((await f.run('local_read_file', { path: '../project/.ssh/id_rsa' })).error!, /outside|never shared/);
        assert.match((await f.run('local_read_file', { path: '.env' })).error!, /\.env/);

        writeFileSync(path.join(f.root, 'big.txt'), Buffer.alloc(MAX_FILE_BYTES + 1, 'a'));
        assert.match((await f.run('local_read_file', { path: 'big.txt' })).error!, /10 MB/);
    } finally {
        f.cleanup();
    }
});

test('edit_file replaces text that occurs exactly once', async () => {
    const f = fixture();
    try {
        const file = path.join(f.root, 'src', 'util.ts');
        const ok = await f.run('local_edit_file', { path: 'src/util.ts', old_text: '"util"', new_text: '"tools"' }, 'appr-1');
        assert.ok(ok.ok, ok.error ?? '');
        assert.equal(readFileSync(file, 'utf8'), 'export const answer = 42;\nexport const name = "tools";\n');

        const missing = await f.run('local_edit_file', { path: 'src/util.ts', old_text: 'nope', new_text: 'x' }, 'appr-2');
        assert.match(missing.error!, /wasn't found/);
        const twice = await f.run('local_edit_file', { path: 'src/util.ts', old_text: 'export', new_text: 'x' }, 'appr-3');
        assert.match(twice.error!, /occurs 2 times/);
        assert.equal(readFileSync(file, 'utf8'), 'export const answer = 42;\nexport const name = "tools";\n');
        // No temp files left behind.
        assert.deepEqual(readdirSync(path.join(f.root, 'src')).filter((n) => n.includes('omni-')), []);
    } finally {
        f.cleanup();
    }
});

test('edits need an approval id and a root that is not read-only', async () => {
    const f = fixture();
    try {
        const noApproval = await f.run('local_edit_file', { path: 'src/util.ts', old_text: '42', new_text: '43' });
        assert.match(noApproval.error!, /approval/);
        f.grants.set(f.grant.rootId, { ...f.grant, readOnly: true });
        const readOnly = await f.run('local_write_file', { path: 'new.txt', content: 'x' }, 'appr-1');
        assert.match(readOnly.error!, /read-only/);
        assert.ok(!statSync(path.join(f.root, 'src')).isFile());
    } finally {
        f.cleanup();
    }
});

test('write_file creates folders and keeps the mode of a replaced file', async () => {
    const f = fixture();
    try {
        const created = await f.run('local_write_file', { path: 'docs/new/notes.md', content: 'hi\n' }, 'appr-1');
        assert.ok(created.ok, created.error ?? '');
        assert.match(created.content!, /Created docs\/new\/notes.md/);
        assert.equal(readFileSync(path.join(f.root, 'docs', 'new', 'notes.md'), 'utf8'), 'hi\n');

        if (process.platform !== 'win32') {
            const script = path.join(f.root, 'run.sh');
            writeFileSync(script, 'echo 1\n', { mode: 0o755 });
            const replaced = await f.run('local_write_file', { path: 'run.sh', content: 'echo 2\n' }, 'appr-2');
            assert.match(replaced.content!, /Replaced run.sh/);
            assert.equal(statSync(script).mode & 0o777, 0o755);
        }
        assert.match((await f.run('local_write_file', { path: 'src', content: 'x' }, 'appr-3')).error!, /is a folder/);
        assert.match((await f.run('local_write_file', { path: '/tmp/x', content: 'x' }, 'appr-4')).error!, /absolute/);
    } finally {
        f.cleanup();
    }
});

test('a folder removed mid-request is refused', async () => {
    const f = fixture();
    try {
        let calls = 0;
        // Present for the first lookup, gone by the time the result would be sent.
        const result = await execute(
            parseToolRequest({ id: 'x', chat_id: 'c', root_id: f.grant.rootId, tool: 'local_read_file', input: { path: 'README.md' } }),
            () => (++calls === 1 ? f.grant : null),
        );
        assert.equal(result.ok, false);
        assert.equal(result.content, null);
        assert.match(result.error!, /no longer shared/);

        const unknown = await execute(
            parseToolRequest({ id: 'y', chat_id: 'c', root_id: 'gone', tool: 'local_list_dir', input: {} }),
            () => null,
        );
        assert.match(unknown.error!, /no longer shared/);
    } finally {
        f.cleanup();
    }
});

test('results are capped at 256 KB on a character boundary', () => {
    const small = 'hello';
    assert.equal(capContent(small), small);
    const big = 'é'.repeat(RESULT_CAP_BYTES);
    const capped = capContent(big);
    assert.ok(Buffer.byteLength(capped, 'utf8') <= RESULT_CAP_BYTES);
    assert.match(capped, /Result cut at 256 KB/);
    assert.ok(!capped.includes('�'));
});
