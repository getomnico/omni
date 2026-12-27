#!/usr/bin/env node
// Checks web/src against the design system rules (docs/design/DESIGN-SYSTEM.md, 6.5).
//
// Existing violations are listed in design-allowlist.txt as `path:rule`, so only
// new ones fail. Each migration PR deletes the lines it fixes; once the list is
// empty this script and the list are removed.
//
// Usage: node scripts/check-design.mjs [--update-allowlist]
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const webDir = fileURLToPath(new URL('..', import.meta.url))
const srcDir = join(webDir, 'src')
const allowlistPath = join(webDir, 'scripts', 'design-allowlist.txt')

const PALETTE =
    'slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose'

const inUi = (path) => path.startsWith('src/lib/components/ui/')
const isSvelte = (path) => path.endsWith('.svelte')
const isSvelteOrTs = (path) => path.endsWith('.svelte') || path.endsWith('.ts')

/** @type {{ id: string, description: string, pattern: RegExp, applies: (path: string) => boolean }[]} */
const RULES = [
    {
        id: 'palette-class',
        description: 'palette colour class; use a semantic token',
        pattern: new RegExp(
            `\\b(text|bg|border|ring|fill|stroke|from|to|via|divide|outline|decoration)-(${PALETTE})-\\d{2,3}\\b`,
            'g',
        ),
        applies: isSvelteOrTs,
    },
    {
        id: 'black-white',
        description: 'bare black or white; use a token',
        pattern: /\b(text|bg|border)-(white|black)\b(?!\/)/g,
        applies: (p) => isSvelteOrTs(p) && !inUi(p),
    },
    {
        id: 'arbitrary-value',
        description: 'arbitrary px, rem or hex value; use the Tailwind scale',
        pattern: /-\[[^\]]*(px|rem|#[0-9a-fA-F]{3,8})[^\]]*\]/g,
        applies: (p) => isSvelteOrTs(p) && !inUi(p),
    },
    {
        id: 'inline-colour',
        description: 'hex or rgb colour in markup',
        pattern: /(style=|class=)[^>]*(#[0-9a-fA-F]{3,8}\b|rgb\()/g,
        applies: isSvelte,
    },
    {
        id: 'dark-variant',
        description: 'dark: override in feature code; make it a token',
        pattern: /\bdark:/g,
        applies: (p) => isSvelteOrTs(p) && !inUi(p),
    },
    {
        id: 'bold',
        description: 'font-bold or heavier; use font-semibold',
        pattern: /\bfont-(bold|extrabold|black)\b/g,
        applies: isSvelteOrTs,
    },
    {
        id: 'shadow-xs',
        description: 'controls are flat; remove shadow-xs',
        pattern: /\bshadow-xs\b/g,
        applies: isSvelteOrTs,
    },
    {
        id: 'transition-all',
        description: 'transition-all; name the property',
        pattern: /\btransition-all\b/g,
        applies: isSvelteOrTs,
    },
    {
        id: 'native-dialog',
        description: 'native confirm() or alert(); use ConfirmDialog or InlineAlert',
        pattern: /(?<![\w.])(window\.)?(confirm|alert)\(/g,
        applies: isSvelteOrTs,
    },
    {
        id: 'native-select',
        description: 'native <select>; use ui/select',
        pattern: /<select\b/g,
        applies: isSvelte,
    },
    {
        id: 'page-h1',
        description: 'page-local <h1>; use PageHeader',
        pattern: /<h1\b/g,
        applies: (p) =>
            isSvelte(p) &&
            ![
                'src/lib/components/app/page-header.svelte',
                'src/lib/components/app/auth-shell.svelte',
                'src/lib/components/app/error-page.svelte',
                'src/lib/components/markdown-message.svelte',
            ].includes(p),
    },
    {
        id: 'page-max-width',
        description: 'page-local max-width; use PageContainer',
        pattern: /\bmax-w-(xl|2xl|3xl|4xl|5xl|6xl|7xl|screen-\w+)\b/g,
        applies: (p) => isSvelte(p) && p.startsWith('src/routes/'),
    },
    {
        id: 'dashed-border',
        description: 'dashed border',
        pattern: /\bborder-dashed\b/g,
        applies: isSvelteOrTs,
    },
    {
        id: 'status-dot',
        description: 'status dot; use StatusBadge',
        pattern: /\b(size|h|w)-(1\.5|2|2\.5)\b[^"'`]*rounded-full[^"'`]*bg-/g,
        applies: (p) =>
            isSvelteOrTs(p) && p !== 'src/lib/components/chat-activity-indicator.svelte',
    },
    {
        id: 'button-cursor',
        description: '<button> without cursor-pointer',
        pattern: /<button\b(?![^>]*cursor-pointer)[^>]*>/g,
        applies: (p) => isSvelte(p) && !inUi(p),
    },
]

function walk(dir) {
    const files = []
    for (const name of readdirSync(dir)) {
        const full = join(dir, name)
        if (statSync(full).isDirectory()) {
            files.push(...walk(full))
        } else {
            files.push(full)
        }
    }
    return files
}

function lineOf(text, index) {
    return text.slice(0, index).split('\n').length
}

/** @returns {Map<string, { path: string, rule: string, line: number, match: string }[]>} */
function findViolations() {
    const violations = new Map()
    for (const full of walk(srcDir)) {
        const path = relative(webDir, full).split('\\').join('/')
        const applicable = RULES.filter((rule) => rule.applies(path))
        if (applicable.length === 0) continue
        const text = readFileSync(full, 'utf8')
        for (const rule of applicable) {
            for (const match of text.matchAll(rule.pattern)) {
                const key = `${path}:${rule.id}`
                const list = violations.get(key) ?? []
                list.push({
                    path,
                    rule: rule.id,
                    line: lineOf(text, match.index),
                    match: match[0].replace(/\s+/g, ' ').slice(0, 80),
                })
                violations.set(key, list)
            }
        }
    }
    return violations
}

function readAllowlist() {
    let text
    try {
        text = readFileSync(allowlistPath, 'utf8')
    } catch {
        return new Set()
    }
    return new Set(
        text
            .split('\n')
            .map((line) => line.trim())
            .filter((line) => line && !line.startsWith('#')),
    )
}

const violations = findViolations()

if (process.argv.includes('--update-allowlist')) {
    const header = [
        '# Existing design-system violations, as path:rule. Generated by',
        '# `node scripts/check-design.mjs --update-allowlist`. Delete lines as pages are',
        '# migrated; never add new ones by hand.',
    ]
    writeFileSync(allowlistPath, [...header, ...[...violations.keys()].sort(), ''].join('\n'))
    console.log(`Wrote ${violations.size} entries to scripts/design-allowlist.txt`)
    process.exit(0)
}

const allowlist = readAllowlist()
const descriptions = new Map(RULES.map((rule) => [rule.id, rule.description]))
let failures = 0

for (const [key, list] of [...violations.entries()].sort()) {
    if (allowlist.has(key)) continue
    for (const v of list) {
        failures++
        console.error(`${v.path}:${v.line}  ${v.rule}  ${descriptions.get(v.rule)}\n    ${v.match}`)
    }
}

const stale = [...allowlist].filter((key) => !violations.has(key))
if (stale.length > 0) {
    console.warn(`\n${stale.length} allowlist entries are fixed; delete them:`)
    for (const key of stale) console.warn(`    ${key}`)
}

if (failures > 0) {
    console.error(`\n${failures} design-system violation(s). See docs/design/DESIGN-SYSTEM.md 6.5.`)
    process.exit(1)
}
console.log('Design check passed.')
