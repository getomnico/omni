#!/usr/bin/env node
// Plays the desktop app's end of the device channel against a running Omni
// workspace, so the local file tools can be tried without the Electron app.
//
//   node scripts/fake-desktop-device.mjs --url http://localhost:3000 --folder ~/notes
//
// The first run signs in through the browser like the app does and saves the
// device token in ~/.config/omni/fake-device-token. Then it shares the folder
// and answers tool requests in it until stopped.
//
// Options:
//   --url <workspace URL>     default http://localhost:3000
//   --folder <path>           folder to share, default the current directory
//   --label <name>            label the workspace sees, default the folder name
//   --read-only               share the folder read-only
//   --mode answer|refuse|ignore
//                             refuse fails every request; ignore never answers,
//                             to test timeouts. Default answer.
//   --token-file <path>       where the device token is kept

import { createHash, randomBytes } from 'node:crypto'
import { mkdir, readFile, readdir, realpath, rename, stat, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { homedir } from 'node:os'
import path from 'node:path'
import { parseArgs } from 'node:util'

const MAX_CONTENT_BYTES = 256 * 1024
const MAX_FILE_BYTES = 10 * 1024 * 1024
const MAX_GLOB_RESULTS = 500
const MAX_GREP_LINES = 200
const SKIPPED_DIRS = new Set(['.git', 'node_modules'])

const { values: args } = parseArgs({
    options: {
        url: { type: 'string', default: 'http://localhost:3000' },
        folder: { type: 'string', default: process.cwd() },
        label: { type: 'string' },
        'read-only': { type: 'boolean', default: false },
        mode: { type: 'string', default: 'answer' },
        'token-file': {
            type: 'string',
            default: path.join(homedir(), '.config', 'omni', 'fake-device-token'),
        },
    },
})

if (!['answer', 'refuse', 'ignore'].includes(args.mode)) {
    throw new Error(`Unknown --mode ${args.mode}`)
}

const workspace = new URL(args.url).origin
const folder = await realpath(path.resolve(args.folder.replace(/^~(?=$|\/)/, homedir())))
const root = {
    root_id: createHash('sha256').update(folder).digest('hex').slice(0, 32),
    label: args.label ?? path.basename(folder),
    read_only: args['read-only'],
}

function log(message) {
    console.log(`${new Date().toISOString()} ${message}`)
}

function base64url(buffer) {
    return buffer.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function signIn() {
    const verifier = base64url(randomBytes(32))
    const challenge = base64url(createHash('sha256').update(verifier).digest())
    const state = base64url(randomBytes(16))

    const code = await new Promise((resolve, reject) => {
        const server = createServer((req, res) => {
            const url = new URL(req.url, 'http://127.0.0.1')
            if (url.pathname !== '/callback') {
                res.writeHead(404).end()
                return
            }
            res.writeHead(200, { 'content-type': 'text/plain' }).end(
                'Fake device signed in. You can close this tab.',
            )
            server.close()
            if (url.searchParams.get('state') !== state) {
                reject(new Error('State mismatch'))
            } else if (!url.searchParams.get('code')) {
                reject(new Error(`Sign-in failed: ${url.searchParams.get('error')}`))
            } else {
                resolve(url.searchParams.get('code'))
            }
        })
        server.listen(0, '127.0.0.1', () => {
            const { port } = server.address()
            const authorize = new URL('/desktop/authorize', workspace)
            authorize.search = new URLSearchParams({
                redirect_uri: `http://127.0.0.1:${port}/callback`,
                code_challenge: challenge,
                code_challenge_method: 'S256',
                state,
                device_name: 'Fake desktop device',
                platform: 'linux',
            }).toString()
            log(`Open this link in a browser signed in to the workspace:\n\n  ${authorize}\n`)
        })
    })

    const response = await fetch(new URL('/api/desktop/token', workspace), {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ code, code_verifier: verifier }),
    })
    if (!response.ok) throw new Error(`Token exchange failed: ${response.status}`)
    const { device_token: token } = await response.json()
    await mkdir(path.dirname(args['token-file']), { recursive: true })
    await writeFile(args['token-file'], token, { mode: 0o600 })
    log(`Saved the device token in ${args['token-file']}`)
    return token
}

async function loadToken() {
    try {
        return (await readFile(args['token-file'], 'utf8')).trim()
    } catch {
        return signIn()
    }
}

// ---- Tools -----------------------------------------------------------------

class Refusal extends Error {}

function toRelative(absolute) {
    return path.relative(folder, absolute).split(path.sep).join('/') || '.'
}

/** Resolves a path in the folder, refusing anything that leaves it, symlinks included. */
async function resolveInside(relative, { mustExist = true } = {}) {
    if (typeof relative !== 'string') throw new Refusal('path must be a string')
    if (path.isAbsolute(relative)) throw new Refusal('Paths must be relative to the folder.')
    const target = path.resolve(folder, relative)
    const existing = await nearestExisting(target)
    const real = path.join(await realpath(existing), path.relative(existing, target))
    if (real !== folder && !real.startsWith(folder + path.sep)) {
        throw new Refusal(`${relative} is outside the shared folder.`)
    }
    if (mustExist && existing !== target) throw new Refusal(`${relative} does not exist.`)
    const parts = toRelative(real).split('/')
    if (parts.some((part) => part === '.ssh' || part.startsWith('.env'))) {
        throw new Refusal(`${relative} is on the deny list.`)
    }
    return real
}

async function nearestExisting(dir) {
    for (;;) {
        try {
            await stat(dir)
            return dir
        } catch {
            dir = path.dirname(dir)
        }
    }
}

async function* walk(dir) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
        if (entry.isDirectory()) {
            if (!SKIPPED_DIRS.has(entry.name)) yield* walk(path.join(dir, entry.name))
        } else if (entry.isFile()) {
            yield path.join(dir, entry.name)
        }
    }
}

function isBinary(buffer) {
    return buffer.subarray(0, 8000).includes(0)
}

const tools = {
    async local_list_dir({ path: relative = '.' }) {
        const dir = await resolveInside(relative)
        const entries = await readdir(dir, { withFileTypes: true })
        return entries
            .map((entry) => (entry.isDirectory() ? `${entry.name}/` : entry.name))
            .sort()
            .join('\n')
    },

    async local_glob({ pattern, path: relative = '.' }) {
        const dir = await resolveInside(relative)
        const matches = []
        for await (const file of walk(dir)) {
            if (path.matchesGlob(path.relative(dir, file), pattern)) {
                matches.push(toRelative(file))
                if (matches.length === MAX_GLOB_RESULTS) break
            }
        }
        return matches.join('\n') || 'No files match.'
    },

    async local_grep({ pattern, path: relative = '.', glob, case_insensitive: ci = false }) {
        const regex = new RegExp(pattern, ci ? 'i' : '')
        const dir = await resolveInside(relative)
        const lines = []
        for await (const file of walk(dir)) {
            if (glob && !path.matchesGlob(path.basename(file), glob)) continue
            const buffer = await readFile(file)
            if (buffer.length > MAX_FILE_BYTES || isBinary(buffer)) continue
            const text = buffer.toString('utf8').split('\n')
            for (let i = 0; i < text.length && lines.length < MAX_GREP_LINES; i++) {
                if (regex.test(text[i])) lines.push(`${toRelative(file)}:${i + 1}: ${text[i]}`)
            }
            if (lines.length === MAX_GREP_LINES) break
        }
        return lines.join('\n') || 'No matches.'
    },

    async local_read_file({ path: relative, offset = 1, limit = 2000 }) {
        const file = await resolveInside(relative)
        if ((await stat(file)).size > MAX_FILE_BYTES) throw new Refusal('The file is over 10 MB.')
        const buffer = await readFile(file)
        if (isBinary(buffer)) return `${relative} is a binary file.`
        const lines = buffer.toString('utf8').split('\n')
        return lines
            .slice(offset - 1, offset - 1 + limit)
            .map((line, i) => `${offset + i}\t${line}`)
            .join('\n')
    },

    async local_edit_file({ path: relative, old_text: oldText, new_text: newText }) {
        const file = await resolveInside(relative)
        const text = await readFile(file, 'utf8')
        const count = text.split(oldText).length - 1
        if (count !== 1) throw new Refusal(`old_text occurs ${count} times in ${relative}, not once.`)
        await writeAtomically(file, text.replace(oldText, () => newText))
        return `Edited ${relative}.`
    },

    async local_write_file({ path: relative, content }) {
        const file = await resolveInside(relative, { mustExist: false })
        await mkdir(path.dirname(file), { recursive: true })
        await writeAtomically(file, content)
        return `Wrote ${relative}.`
    },
}

const EDIT_TOOLS = new Set(['local_edit_file', 'local_write_file'])

async function writeAtomically(file, content) {
    const temp = `${file}.${randomBytes(6).toString('hex')}.tmp`
    await writeFile(temp, content)
    await rename(temp, file)
}

function capped(content) {
    const buffer = Buffer.from(content, 'utf8')
    if (buffer.length <= MAX_CONTENT_BYTES) return content
    return `${buffer.subarray(0, MAX_CONTENT_BYTES).toString('utf8')}\n\n[Cut at 256 KB.]`
}

async function runTool(request) {
    if (request.root_id !== root.root_id) throw new Refusal('This folder is no longer shared.')
    const tool = tools[request.tool]
    if (!tool) throw new Refusal(`Unknown tool ${request.tool}.`)
    if (EDIT_TOOLS.has(request.tool)) {
        if (root.read_only) throw new Refusal('The folder is shared read-only.')
        if (!request.approval_id) throw new Refusal('Changes need an approval.')
    }
    return capped(await tool(request.input))
}

// ---- Channel ---------------------------------------------------------------

async function call(token, pathname, method, body) {
    return fetch(new URL(pathname, workspace), {
        method,
        headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
    })
}

async function answer(token, request) {
    log(`${request.tool} ${JSON.stringify(request.input).slice(0, 200)}`)
    if (args.mode === 'ignore') return
    let result
    if (args.mode === 'refuse') {
        result = { id: request.id, ok: false, content: null, error: 'The fake device refuses everything.' }
    } else {
        try {
            result = { id: request.id, ok: true, content: await runTool(request), error: null }
        } catch (err) {
            const error = err instanceof Refusal ? err.message : `The tool failed: ${err.message}`
            result = { id: request.id, ok: false, content: null, error }
        }
    }
    const response = await call(token, '/api/desktop/channel/results', 'POST', result)
    log(`  -> ${result.ok ? 'ok' : `refused: ${result.error}`} (${response.status})`)
}

/** Returns true to reconnect, false to stop. */
async function connect(token) {
    const response = await call(token, '/api/desktop/channel', 'GET')
    if (response.status === 401 || response.status === 403) {
        log('The device token was refused. Delete the token file to sign in again.')
        return false
    }
    if (!response.ok) throw new Error(`Channel failed: ${response.status}`)

    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ''
    for (;;) {
        const { value, done } = await reader.read()
        if (done) return true
        buffer += value
        let end
        while ((end = buffer.indexOf('\n\n')) >= 0) {
            const frame = buffer.slice(0, end)
            buffer = buffer.slice(end + 2)
            if (frame.startsWith(':')) continue
            const event = /^event: (.*)$/m.exec(frame)?.[1]
            const data = JSON.parse(/^data: (.*)$/m.exec(frame)?.[1] ?? 'null')
            if (event === 'ready') {
                const roots = await call(token, '/api/desktop/channel/roots', 'PUT', { roots: [root] })
                log(`Connected as device ${data.device_id}; sharing "${root.label}" (${roots.status})`)
            } else if (event === 'tool_request') {
                void answer(token, data).catch((err) => log(`Answer failed: ${err.message}`))
            } else if (event === 'close') {
                log(`Server closed the channel: ${data.reason}`)
                return data.reason !== 'revoked' && data.reason !== 'replaced'
            }
        }
    }
}

const token = await loadToken()
log(`Sharing ${folder} as "${root.label}"${root.read_only ? ' (read-only)' : ''}, mode ${args.mode}`)
let backoff = 1000
for (;;) {
    try {
        if (!(await connect(token))) break
        backoff = 1000
    } catch (err) {
        log(`Channel error: ${err.message}`)
    }
    log(`Reconnecting in ${backoff / 1000}s`)
    await new Promise((resolve) => setTimeout(resolve, backoff))
    backoff = Math.min(backoff * 2, 30_000)
}
