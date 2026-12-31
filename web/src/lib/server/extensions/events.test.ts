import { afterEach, describe, expect, it, vi } from 'vitest'
import type { OmniServerExtension } from './types'

const { extensions, log } = vi.hoisted(() => ({
    extensions: [] as OmniServerExtension[],
    log: { info: vi.fn(), error: vi.fn() },
}))

vi.mock('./registry', () => ({ serverExtensions: extensions }))
vi.mock('$lib/server/logger', () => ({ createLogger: () => log }))

const { AWAITED_LISTENER_TIMEOUT_MS, emitEvent, userActor } = await import('./events')
type LogoutEvent = import('./events').AuthLogoutEvent

const payload: LogoutEvent = {
    actor: userActor({ id: 'user-1', email: 'user@example.com' }),
    occurredAt: new Date('2026-01-01T00:00:00Z'),
    ip: '10.0.0.1',
    userAgent: 'test-agent',
    requestId: 'req-1',
    userId: 'user-1',
}

describe('emitEvent', () => {
    afterEach(() => {
        extensions.length = 0
        vi.clearAllMocks()
    })

    it('writes one info log line when no extension listens', () => {
        extensions.push({ id: 'unrelated', on: { 'auth.login': vi.fn() } })

        emitEvent('auth.logout', payload)

        expect(log.info).toHaveBeenCalledTimes(1)
        expect(log.info).toHaveBeenCalledWith('Event emitted', {
            event: 'auth.logout',
            ...payload,
        })
    })

    it('calls listeners after returning, with the payload', async () => {
        const listener = vi.fn()
        extensions.push({ id: 'ext', on: { 'auth.logout': listener } })

        emitEvent('auth.logout', payload)
        expect(listener).not.toHaveBeenCalled()

        await vi.waitFor(() => expect(listener).toHaveBeenCalledWith(payload))
        expect(log.info).not.toHaveBeenCalled()
    })

    it('logs a throwing or rejecting listener without throwing, and still runs the others', async () => {
        const failure = new Error('listener broke')
        const throwing = vi.fn(() => {
            throw failure
        })
        const rejecting = vi.fn(async () => {
            throw failure
        })
        const healthy = vi.fn()
        extensions.push(
            { id: 'throws', on: { 'auth.logout': throwing } },
            { id: 'rejects', on: { 'auth.logout': rejecting } },
            { id: 'healthy', on: { 'auth.logout': healthy } },
        )

        expect(() => emitEvent('auth.logout', payload)).not.toThrow()

        await vi.waitFor(() => expect(log.error).toHaveBeenCalledTimes(2))
        expect(log.error).toHaveBeenCalledWith('Event listener failed', failure, {
            event: 'auth.logout',
            extensionId: 'throws',
        })
        expect(log.error).toHaveBeenCalledWith('Event listener failed', failure, {
            event: 'auth.logout',
            extensionId: 'rejects',
        })
        expect(healthy).toHaveBeenCalledWith(payload)
    })

    it('waits for awaited listeners', async () => {
        let finish = () => {}
        const listener = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)))
        extensions.push({ id: 'ext', onAwaited: { 'auth.logout': listener } })
        let returned = false

        const emitting = emitEvent('auth.logout', payload).then(() => (returned = true))
        await vi.waitFor(() => expect(listener).toHaveBeenCalledWith(payload))
        expect(returned).toBe(false)

        finish()
        await emitting
        expect(returned).toBe(true)
        expect(log.info).not.toHaveBeenCalled()
    })

    it('gives up on an awaited listener that hangs, and logs one that throws', async () => {
        vi.useFakeTimers()
        const failure = new Error('listener broke')
        const healthy = vi.fn()
        extensions.push(
            { id: 'hangs', onAwaited: { 'auth.logout': () => new Promise<void>(() => {}) } },
            {
                id: 'throws',
                onAwaited: {
                    'auth.logout': () => {
                        throw failure
                    },
                },
            },
            { id: 'healthy', onAwaited: { 'auth.logout': healthy } },
        )

        const emitting = emitEvent('auth.logout', payload)
        await vi.advanceTimersByTimeAsync(AWAITED_LISTENER_TIMEOUT_MS)
        await expect(emitting).resolves.toBeUndefined()
        vi.useRealTimers()

        expect(healthy).toHaveBeenCalledWith(payload)
        expect(log.error).toHaveBeenCalledTimes(2)
        expect(log.error).toHaveBeenCalledWith('Event listener failed', failure, {
            event: 'auth.logout',
            extensionId: 'throws',
        })
    })

    it('names the API key on the actor only when one was used', () => {
        const user = { id: 'user-1', email: 'user@example.com' }

        expect(userActor(user)).not.toHaveProperty('apiKeyId')
        expect(userActor({ ...user, apiKeyId: 'key-1' })).toMatchObject({
            type: 'user',
            id: 'user-1',
            apiKeyId: 'key-1',
        })
    })
})
