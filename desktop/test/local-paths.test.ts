import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import {
    deniedReason,
    type Grant,
    isInside,
    resolveExisting,
    resolveForWrite,
    splitRelative,
    ToolError,
} from '../src/local/paths.ts';
import { GrantError, GrantStore } from '../src/local/grants.ts';

function fixture(): { base: string; root: string; outside: string; grant: Grant; cleanup: () => void } {
    const base = realpathSync(mkdtempSync(path.join(tmpdir(), 'omni-paths-')));
    const root = path.join(base, 'project');
    const outside = path.join(base, 'outside');
    mkdirSync(path.join(root, 'src'), { recursive: true });
    mkdirSync(outside);
    writeFileSync(path.join(root, 'src', 'a.txt'), 'hello');
    writeFileSync(path.join(outside, 'secret.txt'), 'secret');
    const grant: Grant = { rootId: 'r1', path: root, label: 'project', readOnly: false, allowEnvFiles: false };
    return { base, root, outside, grant, cleanup: () => rmSync(base, { recursive: true, force: true }) };
}

async function refused(promise: Promise<unknown>, pattern: RegExp): Promise<void> {
    await assert.rejects(promise, (err: unknown) => {
        assert.ok(err instanceof ToolError, `expected a ToolError, got ${String(err)}`);
        assert.match(err.message, pattern);
        return true;
    });
}

test('relative paths: . and .. inside the root are fine', () => {
    assert.deepEqual(splitRelative('.'), []);
    assert.deepEqual(splitRelative(''), []);
    assert.deepEqual(splitRelative('src/./a.txt'), ['src', 'a.txt']);
    assert.deepEqual(splitRelative('src/../src/a.txt'), ['src', 'a.txt']);
    assert.deepEqual(splitRelative('src\\nested\\b.txt'), ['src', 'nested', 'b.txt']);
});

test('relative paths: climbing above the root is refused', () => {
    assert.throws(() => splitRelative('..'), ToolError);
    assert.throws(() => splitRelative('../outside/secret.txt'), ToolError);
    assert.throws(() => splitRelative('src/../../outside'), ToolError);
    assert.throws(() => splitRelative('src\\..\\..\\outside'), ToolError);
});

test('absolute paths are refused in every style', () => {
    for (const raw of ['/etc/passwd', '\\Windows\\System32', 'C:\\Users\\me', 'c:/Users/me', 'C:relative', '\\\\server\\share\\x', '//server/share']) {
        assert.throws(() => splitRelative(raw), ToolError, raw);
    }
    assert.throws(() => splitRelative('a\0b'), ToolError);
});

test('isInside works for posix and win32 paths', () => {
    assert.ok(isInside('/home/me/project', '/home/me/project', path.posix));
    assert.ok(isInside('/home/me/project', '/home/me/project/src/a', path.posix));
    assert.ok(!isInside('/home/me/project', '/home/me/project-other', path.posix));
    assert.ok(!isInside('/home/me/project', '/home/me', path.posix));
    assert.ok(isInside('C:\\Users\\me\\project', 'C:\\Users\\me\\project\\src', path.win32));
    assert.ok(isInside('C:\\Users\\me\\project', 'c:\\users\\ME\\Project\\src', path.win32));
    assert.ok(!isInside('C:\\Users\\me\\project', 'C:\\Users\\me\\project2', path.win32));
    assert.ok(!isInside('C:\\Users\\me\\project', 'D:\\Users\\me\\project', path.win32));
});

test('deny list', () => {
    assert.match(deniedReason(['.ssh', 'id_ed25519'], false)!, /\.ssh/);
    assert.match(deniedReason(['home', '.SSH'], true)!, /\.ssh/);
    assert.match(deniedReason(['.aws', 'credentials'], true)!, /\.aws/);
    assert.match(deniedReason(['.gnupg'], true)!, /\.gnupg/);
    assert.match(deniedReason(['.kube', 'config'], true)!, /\.kube/);
    assert.match(deniedReason(['Library', 'Keychains', 'login.keychain-db'], true)!, /keychains/);
    assert.match(deniedReason(['AppData', 'Local', 'Google', 'Chrome', 'User Data'], true)!, /google\/chrome/);
    assert.match(deniedReason(['.mozilla', 'firefox'], true)!, /\.mozilla/);
    assert.match(deniedReason(['.config', 'gcloud', 'credentials.db'], true)!, /gcloud/);
    assert.match(deniedReason(['app', '.env'], false)!, /\.env/);
    assert.match(deniedReason(['app', '.env.local'], false)!, /\.env\.local/);
    assert.equal(deniedReason(['app', '.env'], true), null);
    assert.equal(deniedReason(['app', 'environment.ts'], false), null);
    assert.equal(deniedReason(['src', 'google', 'maps.ts'], false), null);
});

test('resolveExisting finds files inside the root', async () => {
    const f = fixture();
    try {
        const resolved = await resolveExisting(f.grant, 'src/a.txt');
        assert.equal(resolved.abs, path.join(f.root, 'src', 'a.txt'));
        assert.equal(resolved.display, 'src/a.txt');
        assert.equal((await resolveExisting(f.grant, '.')).abs, f.root);
        await refused(resolveExisting(f.grant, 'src/missing.txt'), /doesn't exist/);
    } finally {
        f.cleanup();
    }
});

test('symlinks that leave the root are refused', async () => {
    const f = fixture();
    try {
        symlinkSync(path.join(f.outside, 'secret.txt'), path.join(f.root, 'link.txt'));
        symlinkSync(f.outside, path.join(f.root, 'linkdir'));
        await refused(resolveExisting(f.grant, 'link.txt'), /outside the shared folder/);
        await refused(resolveExisting(f.grant, 'linkdir/secret.txt'), /outside the shared folder/);
        await refused(resolveForWrite(f.grant, 'linkdir/new.txt'), /outside the shared folder/);
        await refused(resolveForWrite(f.grant, 'link.txt'), /outside the shared folder/);
    } finally {
        f.cleanup();
    }
});

test('symlinks inside the root work, unless they reach a denied folder', async () => {
    const f = fixture();
    try {
        symlinkSync(path.join(f.root, 'src', 'a.txt'), path.join(f.root, 'alias.txt'));
        assert.equal((await resolveExisting(f.grant, 'alias.txt')).abs, path.join(f.root, 'src', 'a.txt'));

        mkdirSync(path.join(f.root, '.ssh'));
        writeFileSync(path.join(f.root, '.ssh', 'id_rsa'), 'key');
        symlinkSync(path.join(f.root, '.ssh', 'id_rsa'), path.join(f.root, 'innocent.txt'));
        await refused(resolveExisting(f.grant, '.ssh/id_rsa'), /\.ssh is never shared/);
        await refused(resolveExisting(f.grant, 'innocent.txt'), /\.ssh is never shared/);
        await refused(resolveForWrite(f.grant, '.ssh/authorized_keys'), /\.ssh is never shared/);
    } finally {
        f.cleanup();
    }
});

test('.env files are refused unless allowed for the root', async () => {
    const f = fixture();
    try {
        writeFileSync(path.join(f.root, '.env'), 'TOKEN=x');
        await refused(resolveExisting(f.grant, '.env'), /\.env/);
        await refused(resolveForWrite(f.grant, '.env.production'), /\.env/);
        const allowed = { ...f.grant, allowEnvFiles: true };
        assert.equal((await resolveExisting(allowed, '.env')).display, '.env');
    } finally {
        f.cleanup();
    }
});

test('resolveForWrite handles new files and folders', async () => {
    const f = fixture();
    try {
        const created = await resolveForWrite(f.grant, 'docs/new/notes.md');
        assert.equal(created.abs, path.join(f.root, 'docs', 'new', 'notes.md'));
        assert.equal(created.exists, false);
        assert.equal((await resolveForWrite(f.grant, 'src/a.txt')).exists, true);
        await refused(resolveForWrite(f.grant, '.'), /file path/);
    } finally {
        f.cleanup();
    }
});

test('a root that disappears is reported', async () => {
    const f = fixture();
    try {
        rmSync(f.root, { recursive: true });
        await refused(resolveExisting(f.grant, 'src/a.txt'), /isn't on this computer/);
    } finally {
        f.cleanup();
    }
});

test('grants: add, dedupe, label, remove, and refuse sensitive folders', () => {
    const f = fixture();
    try {
        const store = new GrantStore(path.join(f.base, 'folders.json'));
        let changes = 0;
        store.onChange(() => changes++);
        const first = store.add(f.root);
        assert.equal(first.label, 'project');
        assert.equal(first.path, f.root);
        assert.deepEqual(store.add(path.join(f.root, 'src', '..')), first);

        const other = path.join(f.outside, 'project');
        mkdirSync(other);
        assert.equal(store.add(other).label, 'project (2)');
        assert.deepEqual(
            store.announcement().map((r) => r.label),
            ['project', 'project (2)'],
        );

        mkdirSync(path.join(f.base, '.ssh'));
        assert.throws(() => store.add(path.join(f.base, '.ssh')), GrantError);
        assert.throws(() => store.add(path.join(f.root, 'src', 'a.txt')), GrantError);
        assert.throws(() => store.add(path.parse(f.root).root), GrantError);

        store.update(first.rootId, { readOnly: true });
        const reloaded = new GrantStore(path.join(f.base, 'folders.json'));
        assert.equal(reloaded.get(first.rootId)?.readOnly, true);

        store.remove(first.rootId);
        assert.equal(store.get(first.rootId), null);
        assert.equal(changes, 4);
    } finally {
        f.cleanup();
    }
});
