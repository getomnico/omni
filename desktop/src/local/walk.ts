import ignore, { type Ignore } from 'ignore';
import { readdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { deniedReason, type Grant, isInside, realpathNative } from './paths.ts';

const ALWAYS_SKIPPED_DIRS = new Set(['node_modules', '.git']);

export interface WalkedFile {
    abs: string;
    /** Below the root, with "/" separators. */
    rel: string;
}

export interface WalkLimits {
    /** Stop after looking at this many files. */
    maxFiles: number;
}

export interface WalkState {
    /** Set when the walk stopped at maxFiles before seeing everything. */
    truncated: boolean;
}

interface IgnoreRules {
    /** The folder holding the .gitignore, below the root, with "/" separators; "" for the root. */
    base: string;
    rules: Ignore;
}

async function readIgnore(dirAbs: string, base: string): Promise<IgnoreRules | null> {
    let text: string;
    try {
        text = await readFile(path.join(dirAbs, '.gitignore'), 'utf8');
    } catch {
        return null;
    }
    return { base, rules: ignore().add(text) };
}

function ignored(rules: IgnoreRules[], rel: string, isDir: boolean): boolean {
    for (const { base, rules: ig } of rules) {
        const below = base === '' ? rel : rel.slice(base.length + 1);
        if (ig.ignores(isDir ? `${below}/` : below)) return true;
    }
    return false;
}

/**
 * Yields the files below start, in a stable order. Follows .gitignore files from the root down and
 * skips node_modules, .git and anything on the deny list. Symlinked files are included when they
 * point inside the root; symlinked folders are not entered.
 */
export async function* walkFiles(
    grant: Grant,
    root: string,
    start: string,
    limits: WalkLimits,
    state: WalkState,
): AsyncGenerator<WalkedFile> {
    const startRel = path.relative(root, start).split(path.sep).filter(Boolean).join('/');
    // Rules from the root down to start apply too.
    const inherited: IgnoreRules[] = [];
    const startParts = startRel === '' ? [] : startRel.split('/');
    for (let i = 0; i < startParts.length; i++) {
        const base = startParts.slice(0, i).join('/');
        const found = await readIgnore(path.join(root, ...startParts.slice(0, i)), base);
        if (found) inherited.push(found);
    }

    const stack: { abs: string; rel: string; rules: IgnoreRules[] }[] = [
        { abs: start, rel: startRel, rules: inherited },
    ];
    let seen = 0;
    while (stack.length > 0) {
        const dir = stack.pop()!;
        const own = await readIgnore(dir.abs, dir.rel);
        const rules = own ? [...dir.rules, own] : dir.rules;
        let entries;
        try {
            entries = await readdir(dir.abs, { withFileTypes: true });
        } catch {
            continue;
        }
        entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
        const subdirs: { abs: string; rel: string; rules: IgnoreRules[] }[] = [];
        for (const entry of entries) {
            const rel = dir.rel === '' ? entry.name : `${dir.rel}/${entry.name}`;
            const abs = path.join(dir.abs, entry.name);
            if (deniedReason(rel.split('/'), grant.allowEnvFiles) !== null) continue;
            if (entry.isDirectory()) {
                if (ALWAYS_SKIPPED_DIRS.has(entry.name) || ignored(rules, rel, true)) continue;
                subdirs.push({ abs, rel, rules });
                continue;
            }
            if (ignored(rules, rel, false)) continue;
            if (entry.isSymbolicLink()) {
                let real: string;
                try {
                    real = await realpathNative(abs);
                    if (!isInside(root, real) || !(await stat(real)).isFile()) continue;
                } catch {
                    continue;
                }
                const below = path.relative(root, real).split(path.sep);
                if (deniedReason(below, grant.allowEnvFiles) !== null) continue;
            } else if (!entry.isFile()) {
                continue;
            }
            if (++seen > limits.maxFiles) {
                state.truncated = true;
                return;
            }
            yield { abs, rel };
        }
        // Reversed so the stack visits folders in name order.
        for (let i = subdirs.length - 1; i >= 0; i--) stack.push(subdirs[i]);
    }
}
