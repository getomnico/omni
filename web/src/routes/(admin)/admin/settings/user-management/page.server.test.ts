import { afterEach, describe, expect, it, vi } from 'vitest'

const admin = { id: 'admin-1', email: 'admin@example.com', role: 'admin' }

vi.mock('$lib/server/authHelpers', () => ({
    requireAdmin: vi.fn(() => ({ user: admin, session: {} })),
}))
vi.mock('$lib/server/db', () => ({ db: {} }))
vi.mock('$lib/server/auth', () => ({ invalidateUserSessions: vi.fn() }))
vi.mock('$lib/server/db/users', () => ({
    userRepository: {
        emailExists: vi.fn(async () => false),
        create: vi.fn(),
        findById: vi.fn(),
        update: vi.fn(),
    },
}))
vi.mock('$lib/server/password-utils', () => ({
    hashPassword: vi.fn(async () => 'hash'),
    generateSecurePassword: () => 'generated-password',
}))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { actions } = await import('./+page.server')
const { emitEvent } = await import('$lib/server/extensions/events')
const { userRepository } = await import('$lib/server/db/users')

type ActionEvent = Parameters<typeof actions.createUser>[0]

function makeEvent(fields: Record<string, string>): ActionEvent {
    const body = new FormData()
    for (const [key, value] of Object.entries(fields)) body.set(key, value)
    return {
        request: new Request('http://localhost/admin/settings/user-management', {
            method: 'POST',
            body,
            headers: { 'user-agent': 'test-agent' },
        }),
        locals: { user: admin, requestId: 'req-1' },
        getClientAddress: () => '10.0.0.1',
    } as unknown as ActionEvent
}

const context = {
    actor: { type: 'user', id: 'admin-1', email: 'admin@example.com' },
    occurredAt: expect.any(Date),
    ip: '10.0.0.1',
    userAgent: 'test-agent',
    requestId: 'req-1',
}

const target = {
    id: 'user-2',
    email: 'member@example.com',
    role: 'user',
    isActive: true,
}

describe('user management events', () => {
    afterEach(() => vi.clearAllMocks())

    it('emits user.created with the admin as actor and no password', async () => {
        const result = await actions.createUser(
            makeEvent({ email: 'New@Example.com', role: 'viewer' }),
        )

        expect(result).toMatchObject({ success: true })
        expect(emitEvent).toHaveBeenCalledWith('user.created', {
            ...context,
            userId: expect.any(String),
            email: 'new@example.com',
            role: 'viewer',
            method: 'admin',
        })
        expect(JSON.stringify(vi.mocked(emitEvent).mock.calls)).not.toContain('generated-password')
    })

    it('emits user.roleChanged only when the role changes', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(target as never)

        await actions.updateUser(
            makeEvent({ userId: 'user-2', email: 'member@example.com', role: 'user' }),
        )
        expect(emitEvent).not.toHaveBeenCalled()

        await actions.updateUser(
            makeEvent({ userId: 'user-2', email: 'member@example.com', role: 'admin' }),
        )
        expect(emitEvent).toHaveBeenCalledWith('user.roleChanged', {
            ...context,
            userId: 'user-2',
            email: 'member@example.com',
            previousRole: 'user',
            role: 'admin',
        })
    })

    it('emits user.activeChanged when a user is deactivated', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(target as never)

        await actions.toggleActive(makeEvent({ userId: 'user-2' }))

        expect(emitEvent).toHaveBeenCalledWith('user.activeChanged', {
            ...context,
            userId: 'user-2',
            email: 'member@example.com',
            isActive: false,
        })
    })
})
