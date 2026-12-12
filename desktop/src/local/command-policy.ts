/**
 * Which commands may be "always allowed" in a folder, and whether a command matches a prefix the
 * user allowed. The workspace repeats these rules (services/ai/tools/local_command_policy.py) only
 * to skip its own approval card; the app decides for itself.
 */

/**
 * Characters that join, redirect or nest commands, or expand into something the user didn't read:
 * pipes, redirects, `&&`, `;`, `&`, subshells, backticks, variables, line breaks, and cmd.exe's
 * `%VAR%`, `^` and `!` expansions.
 */
const SHELL_SYNTAX = /[|&;<>()`$\\\n\r%^!]/;

/** Commands that run another command with more rights. */
const ELEVATORS = new Set(['sudo', 'doas', 'su', 'pkexec', 'runas', 'gsudo']);

/** Programs that run whatever their arguments say, so the program name alone allows anything. */
const LAUNCHERS = new Set([
    'sh',
    'bash',
    'zsh',
    'fish',
    'dash',
    'ksh',
    'csh',
    'tcsh',
    'cmd',
    'cmd.exe',
    'powershell',
    'powershell.exe',
    'pwsh',
    'python',
    'python3',
    'py',
    'node',
    'deno',
    'bun',
    'ruby',
    'perl',
    'php',
    'env',
    'xargs',
    'eval',
    'exec',
    'command',
    'nohup',
    'timeout',
    'time',
    'nice',
    'watch',
    'npx',
    'bunx',
    'pnpx',
    'start',
    'open',
    'xdg-open',
]);

const MAX_PREFIX_WORDS = 3;
export const MAX_PREFIX_CHARS = 200;

export function words(command: string): string[] {
    return command.trim().split(/\s+/).filter(Boolean);
}

/** The program name without its folder or quotes, in lower case: "/usr/bin/sudo" is "sudo". */
function baseName(word: string): string {
    return (word.split(/[\\/]/).pop() ?? word).replace(/["']/g, '').toLowerCase();
}

/** Why a command can never be always allowed, or null when it can. */
export function alwaysAllowRefusal(command: string): string | null {
    if (SHELL_SYNTAX.test(command)) return 'it uses pipes, redirects, several commands or shell expansions';
    if (words(command).some((word) => ELEVATORS.has(baseName(word)))) return 'it asks for administrator rights';
    if (words(command).length === 0) return 'it is empty';
    return null;
}

/**
 * The prefix to offer for "always allow", such as "npm test" for "npm test -- --watch": the leading
 * plain words, up to three. Null when nothing safe can be offered.
 */
export function suggestPrefix(command: string): string | null {
    if (alwaysAllowRefusal(command) !== null) return null;
    const prefix: string[] = [];
    for (const word of words(command)) {
        // Stop at options, paths, file names, assignments and quoted text.
        if (!/^[A-Za-z0-9_][A-Za-z0-9_+-]*(:[A-Za-z0-9_+-]+)*$/.test(word)) break;
        prefix.push(word);
        if (prefix.length === MAX_PREFIX_WORDS) break;
    }
    if (prefix.length === 0) return null;
    if (prefix.length === 1 && LAUNCHERS.has(baseName(prefix[0]))) return null;
    const text = prefix.join(' ');
    return text.length <= MAX_PREFIX_CHARS ? text : null;
}

/** Whether a stored prefix is one this app would offer for some command, so a tampered file can't widen it. */
export function isValidPrefix(prefix: string): boolean {
    return suggestPrefix(prefix) === prefix;
}

/** Whether the command starts with the prefix's words and has none of the refused shapes. */
export function matchesPrefix(command: string, prefix: string): boolean {
    if (alwaysAllowRefusal(command) !== null || !isValidPrefix(prefix)) return false;
    const have = words(command);
    const want = words(prefix);
    if (have.length < want.length) return false;
    return want.every((word, i) => have[i] === word);
}

export function matchingPrefix(command: string, prefixes: readonly string[]): string | null {
    return prefixes.find((prefix) => matchesPrefix(command, prefix)) ?? null;
}
