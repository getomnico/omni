import { afterEach, describe, expect, it, vi } from 'vitest'

const admin = { id: 'admin-1', email: 'admin@example.com', role: 'admin' }

vi.mock('$lib/server/authHelpers', () => ({
    requireAdmin: vi.fn(() => ({ user: admin, session: {} })),
}))
vi.mock('$lib/server/db', () => ({ db: {} }))
vi.mock('$lib/server/auth', () => ({ invalidateUserSessions: vi.fn() }))
vi.mock('$lib/server/desktop', () => ({ revokeAllDesktopDevices: vi.fn() }))
vi.mock('$lib/server/db/users', () => ({
    AdminRequiredError: class extends Error {},
    userRepository: {
        emailExists: vi.fn(async () => false),
        create: vi.fn(),
        findById: vi.fn(),
        update: vi.fn(),
        updateUnlessLastAdmin: vi.fn(),
    },
}))
vi.mock('$lib/server/password-utils', () => ({
    hashPassword: vi.fn(async () => 'hash'),
    generateSecurePassword: () => 'generated-password',
}))
vi.mock('$lib/server/config', () => ({ app: { publicUrl: 'https://omni.example.com' } }))
vi.mock('$lib/server/delete-user', () => ({ deleteUser: vi.fn() }))
vi.mock('$lib/server/email/factory', () => ({ getEmailProvider: vi.fn(async () => null) }))
vi.mock('$lib/server/invites', () => ({ sendInvite: vi.fn(async () => 'no_email') }))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { actions } = await import('./+page.server')
const { emitEvent } = await import('$lib/server/extensions/events')
const { userRepository } = await import('$lib/server/db/users')
const { sendInvite } = await import('$lib/server/invites')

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

    it('emits user.roleChanged also when the new email cannot be saved', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue({ ...target, role: 'admin' } as never)
        vi.mocked(userRepository.update).mockRejectedValueOnce(new Error('database down'))

        const result = await actions.updateUser(
            makeEvent({ userId: 'user-2', email: 'new@example.com', role: 'user' }),
        )

        expect(result).toMatchObject({ status: 500 })
        expect(emitEvent).toHaveBeenCalledWith(
            'user.roleChanged',
            expect.objectContaining({ previousRole: 'admin', role: 'user' }),
        )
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

describe('adding users', () => {
    afterEach(() => vi.clearAllMocks())

    it('emails an invite and keeps the temporary password off screen', async () => {
        vi.mocked(sendInvite).mockResolvedValueOnce('sent')

        const result = await actions.createUser(makeEvent({ email: 'new@example.com' }))

        expect(result).toEqual({
            success: true,
            action: 'createUser',
            email: 'new@example.com',
            invited: true,
        })
        expect(sendInvite).toHaveBeenCalledWith(
            undefined,
            'https://omni.example.com',
            'admin@example.com',
        )
    })

    it('shows the temporary password when email is not set up', async () => {
        const result = await actions.createUser(makeEvent({ email: 'new@example.com' }))

        expect(result).toMatchObject({
            invited: false,
            inviteFailed: false,
            password: 'generated-password',
        })
    })

    it('shows the temporary password when the invite email fails', async () => {
        vi.mocked(sendInvite).mockResolvedValueOnce('failed')

        const result = await actions.createUser(makeEvent({ email: 'new@example.com' }))

        expect(result).toMatchObject({ inviteFailed: true, password: 'generated-password' })
    })

    it('resends an invite only to people who never signed in', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue({
            ...target,
            lastActiveAt: new Date(),
        } as never)
        const signedIn = await actions.resendInvite(makeEvent({ userId: 'user-2' }))
        expect(signedIn).toMatchObject({ status: 400 })
        expect(sendInvite).not.toHaveBeenCalled()

        vi.mocked(userRepository.findById).mockResolvedValue({
            ...target,
            lastActiveAt: null,
        } as never)
        vi.mocked(sendInvite).mockResolvedValueOnce('sent')
        const pending = await actions.resendInvite(makeEvent({ userId: 'user-2' }))
        expect(pending).toEqual({ success: true, action: 'resendInvite' })
    })
})
