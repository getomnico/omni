import { getRedisClient } from '$lib/server/redis'
import { deviceRepository } from '$lib/server/db/devices'
import { createLogger } from '$lib/server/logger.js'

const logger = createLogger('desktop-channel')

// The AI service uses the same keys (services/ai/tools/local_tool_handler.py).
export const deviceChannelKey = (deviceId: string) => `desktop:device:${deviceId}:channel`
export const deviceConnectionKey = (deviceId: string) => `desktop:device:${deviceId}:connection`
export const deviceRootsKey = (deviceId: string) => `desktop:device:${deviceId}:roots`
export const requestDeviceKey = (requestId: string) => `desktop:request:${requestId}`
export const requestAnsweredKey = (requestId: string) => `desktop:request:${requestId}:answered`
export const requestResultKey = (requestId: string) => `desktop:result:${requestId}`

export const HEARTBEAT_INTERVAL_MS = 25_000
/** How long a device's roots and connection outlive its last heartbeat. */
export const PRESENCE_TTL_SECONDS = 90
const RESULT_TTL_SECONDS = 75
export const MAX_RESULT_BODY_BYTES = 512 * 1024
const MAX_ROOTS = 50
const MAX_ROOT_ID_LENGTH = 64
const MAX_ROOT_LABEL_LENGTH = 200
const MAX_COMMAND_PREFIX_LENGTH = 200

export interface DeviceRoot {
    rootId: string
    label: string
    readOnly: boolean
    /** Whether the user lets the assistant ask to run commands in this folder. */
    allowCommands: boolean
}

export interface ToolRequest {
    id: string
    chat_id: string
    tool: string
    root_id: string
    input: Record<string, unknown>
}

export type CommandDecisionKind = 'approved' | 'declined' | 'allowed_by_prefix'

/** How the desktop app decided about a command. The app asks the user; the workspace only records it. */
export interface CommandDecision {
    decision: CommandDecisionKind
    prefix: string | null
    decided_at: string
    exit_code: number | null
}

export interface ToolResultPayload {
    id: string
    ok: boolean
    content: string | null
    error: string | null
    command: CommandDecision | null
}

export type CloseReason = 'replaced' | 'revoked'

type ChannelMessage =
    | { type: 'tool_request'; request: ToolRequest }
    | { type: 'tool_cancel'; request_id: string }
    | { type: 'pick_folder'; request_id: string }
    | { type: 'close'; reason: CloseReason; except_connection_id: string | null }

type ChannelListener = (message: string) => void

let subscriber: ReturnType<Awaited<ReturnType<typeof getRedisClient>>['duplicate']> | null = null

async function getSubscriber() {
    if (!subscriber) {
        const client = (await getRedisClient()).duplicate()
        client.on('error', (err) => logger.error('Redis subscriber error', err))
        await client.connect()
        subscriber = client
    }
    return subscriber
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseChannelMessage(raw: string): ChannelMessage {
    const value: unknown = JSON.parse(raw)
    if (!isRecord(value)) throw new Error('Channel message is not an object')
    if (value.type === 'close') {
        const { reason, except_connection_id: except } = value
        if (
            (reason !== 'replaced' && reason !== 'revoked') ||
            !(except === null || typeof except === 'string')
        ) {
            throw new Error('Malformed close message')
        }
        return { type: 'close', reason, except_connection_id: except }
    }
    if (value.type === 'tool_cancel' || value.type === 'pick_folder') {
        if (typeof value.request_id !== 'string' || value.request_id.length === 0) {
            throw new Error(`Malformed ${value.type}`)
        }
        return { type: value.type, request_id: value.request_id }
    }
    if (value.type === 'tool_request' && isRecord(value.request)) {
        const r = value.request
        if (
            typeof r.id !== 'string' ||
            typeof r.chat_id !== 'string' ||
            typeof r.tool !== 'string' ||
            typeof r.root_id !== 'string' ||
            !isRecord(r.input)
        ) {
            throw new Error('Malformed tool request')
        }
        return {
            type: 'tool_request',
            request: {
                id: r.id,
                chat_id: r.chat_id,
                tool: r.tool,
                root_id: r.root_id,
                input: r.input,
            },
        }
    }
    throw new Error('Unknown channel message')
}

function sseEvent(event: string, data: unknown): string {
    return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

export async function publishClose(
    deviceId: string,
    reason: CloseReason,
    exceptConnectionId: string | null,
): Promise<void> {
    const message: ChannelMessage = {
        type: 'close',
        reason,
        except_connection_id: exceptConnectionId,
    }
    const redis = await getRedisClient()
    await redis.publish(deviceChannelKey(deviceId), JSON.stringify(message))
}

// Deletes the device's presence only if this connection still owns it, so a
// replaced stream closing late cannot take the new one offline.
const RELEASE_PRESENCE_SCRIPT = `
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('DEL', KEYS[1], KEYS[2])
    return 1
end
return 0
`

const REFRESH_PRESENCE_SCRIPT = `
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
    redis.call('EXPIRE', KEYS[2], ARGV[2])
    return 1
end
return 0
`

/**
 * Opens the device's event stream. Tool requests published for the device
 * are written to it as `tool_request` events. A newer stream for the same
 * device closes this one.
 */
export async function openDeviceChannel(
    deviceId: string,
    appInstance: string | null = null,
): Promise<Response> {
    const redis = await getRedisClient()
    const sub = await getSubscriber()
    // omni-ai reads the app's run from the part before the slash: a new one means the app
    // restarted, and nothing it was asked before will be answered.
    const connectionId =
        appInstance === null ? crypto.randomUUID() : `${appInstance}/${crypto.randomUUID()}`
    const channel = deviceChannelKey(deviceId)
    const encoder = new TextEncoder()

    let controller: ReadableStreamDefaultController<Uint8Array> | null = null
    let heartbeat: ReturnType<typeof setInterval> | null = null
    let closed = false

    const write = (chunk: string) => {
        if (closed || !controller) return
        try {
            controller.enqueue(encoder.encode(chunk))
        } catch {
            void cleanup()
        }
    }

    const cleanup = async () => {
        if (closed) return
        closed = true
        if (heartbeat) clearInterval(heartbeat)
        try {
            await sub.unsubscribe(channel, listener)
            await redis.eval(RELEASE_PRESENCE_SCRIPT, {
                keys: [deviceConnectionKey(deviceId), deviceRootsKey(deviceId)],
                arguments: [connectionId],
            })
        } catch (err) {
            logger.warn('Failed to release device channel', {
                deviceId,
                error: err instanceof Error ? err.message : String(err),
            })
        }
    }

    const closeWith = (reason: CloseReason) => {
        write(sseEvent('close', { reason }))
        const c = controller
        void cleanup().then(() => {
            try {
                c?.close()
            } catch {
                // Already closed by the client.
            }
        })
    }

    const listener: ChannelListener = (raw) => {
        let message: ChannelMessage
        try {
            message = parseChannelMessage(raw)
        } catch (err) {
            logger.warn('Dropped malformed channel message', {
                deviceId,
                error: err instanceof Error ? err.message : String(err),
            })
            return
        }
        if (message.type === 'tool_request') {
            write(sseEvent('tool_request', message.request))
        } else if (message.type === 'tool_cancel') {
            write(sseEvent('tool_cancel', { id: message.request_id }))
        } else if (message.type === 'pick_folder') {
            write(sseEvent('pick_folder', { id: message.request_id }))
        } else if (message.except_connection_id !== connectionId) {
            closeWith(message.reason)
        }
    }

    const stream = new ReadableStream<Uint8Array>({
        async start(c) {
            controller = c
            await sub.subscribe(channel, listener)
            await redis.setEx(deviceConnectionKey(deviceId), PRESENCE_TTL_SECONDS, connectionId)
            await publishClose(deviceId, 'replaced', connectionId)
            write(sseEvent('ready', { device_id: deviceId }))

            heartbeat = setInterval(async () => {
                write(': ping\n\n')
                try {
                    if (await deviceRepository.isRevoked(deviceId)) {
                        closeWith('revoked')
                        return
                    }
                    await redis.eval(REFRESH_PRESENCE_SCRIPT, {
                        keys: [deviceConnectionKey(deviceId), deviceRootsKey(deviceId)],
                        arguments: [connectionId, String(PRESENCE_TTL_SECONDS)],
                    })
                } catch (err) {
                    logger.warn('Device channel heartbeat failed', {
                        deviceId,
                        error: err instanceof Error ? err.message : String(err),
                    })
                }
            }, HEARTBEAT_INTERVAL_MS)
        },
        async cancel() {
            await cleanup()
        },
    })

    return new Response(stream, {
        headers: {
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache, no-transform',
            Connection: 'keep-alive',
            // Stops nginx-style proxies from buffering the stream.
            'X-Accel-Buffering': 'no',
        },
    })
}

export type ParsedRoots = { ok: true; roots: DeviceRoot[] } | { ok: false; error: string }

export function parseRoots(body: unknown): ParsedRoots {
    if (!isRecord(body) || !Array.isArray(body.roots)) {
        return { ok: false, error: 'Body must be {"roots": [...]}' }
    }
    if (body.roots.length > MAX_ROOTS) {
        return { ok: false, error: `At most ${MAX_ROOTS} roots are allowed` }
    }
    const roots: DeviceRoot[] = []
    const seen = new Set<string>()
    for (const entry of body.roots) {
        if (!isRecord(entry)) return { ok: false, error: 'Each root must be an object' }
        const { root_id: rootId, label, read_only: readOnly, allow_commands: allowCommands } = entry
        if (
            typeof rootId !== 'string' ||
            rootId.length === 0 ||
            rootId.length > MAX_ROOT_ID_LENGTH
        ) {
            return { ok: false, error: 'Each root needs a root_id of 1 to 64 characters' }
        }
        if (
            typeof label !== 'string' ||
            label.trim().length === 0 ||
            label.length > MAX_ROOT_LABEL_LENGTH
        ) {
            return { ok: false, error: 'Each root needs a label of 1 to 200 characters' }
        }
        if (typeof readOnly !== 'boolean') {
            return { ok: false, error: 'Each root needs a boolean read_only' }
        }
        if (typeof allowCommands !== 'boolean') {
            return { ok: false, error: 'Each root needs a boolean allow_commands' }
        }
        if (seen.has(rootId)) return { ok: false, error: `Duplicate root_id ${rootId}` }
        seen.add(rootId)
        roots.push({
            rootId,
            label: label.trim(),
            readOnly,
            // Commands are never offered on a read-only folder, whatever the device says.
            allowCommands: allowCommands && !readOnly,
        })
    }
    return { ok: true, roots }
}

export async function setDeviceRoots(deviceId: string, roots: DeviceRoot[]): Promise<void> {
    const redis = await getRedisClient()
    const stored = roots.map((root) => ({
        root_id: root.rootId,
        label: root.label,
        read_only: root.readOnly,
        allow_commands: root.allowCommands,
    }))
    await redis.setEx(deviceRootsKey(deviceId), PRESENCE_TTL_SECONDS, JSON.stringify(stored))
}

export async function isDeviceConnected(deviceId: string): Promise<boolean> {
    const redis = await getRedisClient()
    return (await redis.get(deviceConnectionKey(deviceId))) !== null
}

/** The roots a connected device shares, or null when it isn't connected. */
export async function getDeviceRoots(deviceId: string): Promise<DeviceRoot[] | null> {
    const redis = await getRedisClient()
    const [connection, raw] = await Promise.all([
        redis.get(deviceConnectionKey(deviceId)),
        redis.get(deviceRootsKey(deviceId)),
    ])
    if (!connection) return null
    if (!raw) return []
    const parsed = parseRoots({ roots: JSON.parse(raw) })
    if (!parsed.ok) throw new Error(`Stored roots for device ${deviceId} are malformed`)
    return parsed.roots
}

export type ParsedResult = { ok: true; result: ToolResultPayload } | { ok: false; error: string }

const COMMAND_DECISIONS: readonly CommandDecisionKind[] = [
    'approved',
    'declined',
    'allowed_by_prefix',
]

function parseCommandDecision(raw: unknown): CommandDecision | null | undefined {
    if (raw === null || raw === undefined) return null
    if (!isRecord(raw)) return undefined
    const { decision, prefix, decided_at: decidedAt, exit_code: exitCode } = raw
    if (!COMMAND_DECISIONS.includes(decision as CommandDecisionKind)) return undefined
    const validPrefix =
        prefix === null ||
        (typeof prefix === 'string' &&
            prefix.length > 0 &&
            prefix.length <= MAX_COMMAND_PREFIX_LENGTH)
    if (!validPrefix || (decision === 'allowed_by_prefix') !== (prefix !== null)) return undefined
    if (typeof decidedAt !== 'string' || Number.isNaN(Date.parse(decidedAt))) return undefined
    if (!(exitCode === null || Number.isInteger(exitCode))) return undefined
    return {
        decision: decision as CommandDecisionKind,
        prefix: prefix as string | null,
        decided_at: new Date(decidedAt).toISOString(),
        exit_code: exitCode as number | null,
    }
}

export function parseToolResult(body: unknown): ParsedResult {
    if (!isRecord(body)) return { ok: false, error: 'Body must be an object' }
    const { id, ok, content, error } = body
    const command = parseCommandDecision(body.command)
    if (command === undefined) {
        return { ok: false, error: 'command must be null or a valid command decision' }
    }
    if (typeof id !== 'string' || id.length === 0) return { ok: false, error: 'id is required' }
    if (typeof ok !== 'boolean') return { ok: false, error: 'ok must be a boolean' }
    if (!(content === null || content === undefined || typeof content === 'string')) {
        return { ok: false, error: 'content must be a string or null' }
    }
    if (!(error === null || error === undefined || typeof error === 'string')) {
        return { ok: false, error: 'error must be a string or null' }
    }
    if (!ok && (typeof error !== 'string' || error.length === 0)) {
        return { ok: false, error: 'A failed result needs an error' }
    }
    return {
        ok: true,
        result: { id, ok, content: content ?? null, error: error ?? null, command },
    }
}

// Accepts a result only from the device the request was sent to, and only once.
const SUBMIT_RESULT_SCRIPT = `
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
    return 0
end
if not redis.call('SET', KEYS[2], '1', 'NX', 'EX', ARGV[3]) then
    return -1
end
redis.call('RPUSH', KEYS[3], ARGV[2])
redis.call('EXPIRE', KEYS[3], ARGV[3])
return 1
`

export type SubmitOutcome = 'accepted' | 'unknown' | 'already_answered'

export async function submitToolResult(
    deviceId: string,
    result: ToolResultPayload,
): Promise<SubmitOutcome> {
    const redis = await getRedisClient()
    const outcome = await redis.eval(SUBMIT_RESULT_SCRIPT, {
        keys: [
            requestDeviceKey(result.id),
            requestAnsweredKey(result.id),
            requestResultKey(result.id),
        ],
        arguments: [deviceId, JSON.stringify(result), String(RESULT_TTL_SECONDS)],
    })
    if (outcome === 1) return 'accepted'
    if (outcome === -1) return 'already_answered'
    return 'unknown'
}

/** Long enough for the app's notice about sharing plus the folder picker. */
const PICK_FOLDER_TIMEOUT_MS = 10 * 60 * 1000
const PICK_FOLDER_POLL_MS = 250

export interface PickedFolder {
    root_id: string
    label: string
    read_only: boolean
}

export type PickFolderOutcome =
    | { ok: true; folder: PickedFolder | null }
    | { ok: false; status: 409 | 502 | 504; error: string }

function parsePickedFolder(content: string | null): PickedFolder | null {
    const value: unknown = content === null ? null : JSON.parse(content)
    if (value === null) return null
    if (
        !isRecord(value) ||
        typeof value.root_id !== 'string' ||
        typeof value.label !== 'string' ||
        typeof value.read_only !== 'boolean'
    ) {
        throw new Error('Malformed picked folder')
    }
    return { root_id: value.root_id, label: value.label, read_only: value.read_only }
}

/**
 * Asks the desktop app on the device to show its folder picker, and waits for the answer.
 * The workspace page can't reach the app directly; it goes through the device channel like
 * the assistant's tools do.
 */
export async function requestPickFolder(
    deviceId: string,
    signal: AbortSignal,
): Promise<PickFolderOutcome> {
    const redis = await getRedisClient()
    if (!(await redis.get(deviceConnectionKey(deviceId)))) {
        return { ok: false, status: 409, error: 'The desktop app on this device is not connected' }
    }
    const requestId = crypto.randomUUID()
    const ttlSeconds = Math.ceil(PICK_FOLDER_TIMEOUT_MS / 1000) + 60
    await redis.setEx(requestDeviceKey(requestId), ttlSeconds, deviceId)
    const message: ChannelMessage = { type: 'pick_folder', request_id: requestId }
    await redis.publish(deviceChannelKey(deviceId), JSON.stringify(message))

    const deadline = Date.now() + PICK_FOLDER_TIMEOUT_MS
    try {
        while (Date.now() < deadline && !signal.aborted) {
            const raw = await redis.lPop(requestResultKey(requestId))
            if (raw !== null) {
                const parsed = parseToolResult(JSON.parse(raw))
                if (!parsed.ok || !parsed.result.ok) {
                    return { ok: false, status: 502, error: "The app couldn't share a folder" }
                }
                return { ok: true, folder: parsePickedFolder(parsed.result.content) }
            }
            await new Promise((resolve) => setTimeout(resolve, PICK_FOLDER_POLL_MS))
        }
        return { ok: false, status: 504, error: 'No folder was chosen in time' }
    } finally {
        await redis.del(requestDeviceKey(requestId))
    }
}
