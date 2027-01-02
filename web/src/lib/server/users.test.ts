import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('$lib/server/db', () => ({ db: {} }))
vi.mock('$lib/server/auth', () => ({ invalidateUserSessions: vi.fn() }))
vi.mock('$lib/server/desktop', () => ({ revokeAllDesktopDevices: vi.fn() }))
vi.mock('$lib/server/db/users', () => ({
    userRepository: {
        create: vi.fn(),
        findById: vi.fn(),
        update: vi.fn(),
        updateUnlessLastAdmin: vi.fn(),
    },
}))
vi.mock('$lib/server/extensions/events', async (importOriginal) => ({
    ...(await importOriginal<typeof import('$lib/server/extensions/events')>()),
    emitEvent: vi.fn(),
}))

const { createUser, setUserActive, updateUserProfile, UserEmailTakenError, UserNotFoundError } =
    await import('./users')
const { emitEvent, systemActor, userActor } = await import('$lib/server/extensions/events')
const { invalidateUserSessions } = await import('$lib/server/auth')
const { revokeAllDesktopDevices } = await import('$lib/server/desktop')
const { userRepository } = await import('$lib/server/db/users')

const request = { ip: '10.0.0.1', userAgent: 'test-agent', requestId: 'req-1' }
const directoryActor = userActor({ id: 'admin-1', email: 'admin@example.com' })

const existing = {
    id: 'user-2',
    email: 'member@example.com',
    role: 'user',
    isActive: true,
}

describe('createUser', () => {
    afterEach(() => vi.clearAllMocks())

    it('lowercases the email, derives the domain and emits user.created with the given actor', async () => {
        vi.mocked(userRepository.create).mockImplementation(async (data) => data as never)

        const created = await createUser({
            email: 'New.Hire@Example.com',
            fullName: 'New Hire',
            role: 'viewer',
            method: 'admin',
            authMethod: 'password',
            passwordHash: 'hash',
            mustChangePassword: true,
            actor: directoryActor,
            request,
        })

        expect(userRepository.create).toHaveBeenCalledWith(
            expect.objectContaining({
                id: created.id,
                email: 'new.hire@example.com',
                fullName: 'New Hire',
                role: 'viewer',
                authMethod: 'password',
                domain: 'example.com',
                isActive: true,
                mustChangePassword: true,
            }),
        )
        expect(emitEvent).toHaveBeenCalledWith('user.created', {
            actor: directoryActor,
            occurredAt: expect.any(Date),
            ...request,
            userId: created.id,
            email: 'new.hire@example.com',
            role: 'viewer',
            method: 'admin',
        })
    })

    it('passes a system actor through to the event', async () => {
        vi.mocked(userRepository.create).mockImplementation(async (data) => data as never)
        const scim = systemActor({ id: 'scim-1', label: 'SCIM: Okta' })

        await createUser({
            email: 'scim@example.com',
            role: 'user',
            method: 'admin',
            actor: scim,
            request,
        })

        expect(emitEvent).toHaveBeenCalledWith(
            'user.created',
            expect.objectContaining({
                actor: { type: 'system', id: 'scim-1', email: null, label: 'SCIM: Okta' },
            }),
        )
    })

    it('makes the new user the actor when none is given', async () => {
        vi.mocked(userRepository.create).mockImplementation(async (data) => data as never)

        const created = await createUser({
            email: 'self@example.com',
            role: 'user',
            method: 'signup',
            request,
        })

        expect(emitEvent).toHaveBeenCalledWith(
            'user.created',
            expect.objectContaining({
                actor: { type: 'user', id: created.id, email: 'self@example.com' },
                method: 'signup',
            }),
        )
    })

    it('throws UserEmailTakenError and emits nothing when the email is in use', async () => {
        vi.mocked(userRepository.create).mockRejectedValue({ code: '23505' })

        await expect(
            createUser({ email: 'dup@example.com', role: 'user', method: 'admin', request }),
        ).rejects.toBeInstanceOf(UserEmailTakenError)
        expect(emitEvent).not.toHaveBeenCalled()
    })

    it('recognises a unique violation that Drizzle wrapped, with the code on the cause', async () => {
        vi.mocked(userRepository.create).mockRejectedValue(
            new Error('Failed query', { cause: { code: '23505' } }),
        )

        await expect(
            createUser({ email: 'dup@example.com', role: 'user', method: 'admin', request }),
        ).rejects.toBeInstanceOf(UserEmailTakenError)
        expect(emitEvent).not.toHaveBeenCalled()
    })

    it('rethrows other database errors', async () => {
        vi.mocked(userRepository.create).mockRejectedValue(new Error('connection lost'))

        await expect(
            createUser({ email: 'a@example.com', role: 'user', method: 'admin', request }),
        ).rejects.toThrow('connection lost')
        expect(emitEvent).not.toHaveBeenCalled()
    })
})

describe('updateUserProfile', () => {
    afterEach(() => vi.clearAllMocks())

    const named = { ...existing, fullName: 'Old Name' }

    it('updates the name and email, keeps the domain in step and emits user.profileChanged', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(named as never)
        vi.mocked(userRepository.update).mockResolvedValue({ ...named } as never)

        await updateUserProfile({
            userId: 'user-2',
            fullName: 'Member Two',
            email: 'Member@Other.com',
            actor: directoryActor,
            request,
        })

        expect(userRepository.update).toHaveBeenCalledWith('user-2', {
            fullName: 'Member Two',
            email: 'member@other.com',
            domain: 'other.com',
            updatedAt: expect.any(Date),
        })
        expect(emitEvent).toHaveBeenCalledWith('user.profileChanged', {
            actor: directoryActor,
            occurredAt: expect.any(Date),
            ...request,
            userId: 'user-2',
            previousEmail: 'member@example.com',
            email: 'member@other.com',
            changedFields: ['fullName', 'email'],
        })
    })

    it('lists only the fields that changed', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(named as never)
        vi.mocked(userRepository.update).mockResolvedValue({ ...named } as never)

        await updateUserProfile({
            userId: 'user-2',
            fullName: 'New Name',
            email: 'member@example.com',
            actor: directoryActor,
            request,
        })

        expect(userRepository.update).toHaveBeenCalledWith('user-2', {
            fullName: 'New Name',
            updatedAt: expect.any(Date),
        })
        expect(emitEvent).toHaveBeenCalledWith(
            'user.profileChanged',
            expect.objectContaining({
                previousEmail: 'member@example.com',
                email: 'member@example.com',
                changedFields: ['fullName'],
            }),
        )
    })

    it('writes nothing and emits nothing when nothing changed, so a resent request is safe', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(named as never)

        await updateUserProfile({
            userId: 'user-2',
            fullName: 'Old Name',
            email: 'MEMBER@example.com',
            actor: directoryActor,
            request,
        })
        await updateUserProfile({ userId: 'user-2', actor: directoryActor, request })

        expect(userRepository.update).not.toHaveBeenCalled()
        expect(emitEvent).not.toHaveBeenCalled()
    })

    it('throws UserNotFoundError for an unknown user', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(undefined as never)

        await expect(
            updateUserProfile({ userId: 'nope', fullName: 'x', actor: directoryActor, request }),
        ).rejects.toBeInstanceOf(UserNotFoundError)
        expect(userRepository.update).not.toHaveBeenCalled()
    })

    it('throws UserEmailTakenError and emits nothing when the email belongs to another user', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(named as never)
        vi.mocked(userRepository.update).mockRejectedValue({ code: '23505' })

        await expect(
            updateUserProfile({
                userId: 'user-2',
                email: 'taken@example.com',
                actor: directoryActor,
                request,
            }),
        ).rejects.toBeInstanceOf(UserEmailTakenError)
        expect(emitEvent).not.toHaveBeenCalled()
    })

    it('recognises a unique violation that Drizzle wrapped, with the code on the cause', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(named as never)
        vi.mocked(userRepository.update).mockRejectedValue(
            new Error('Failed query', { cause: { code: '23505' } }),
        )

        await expect(
            updateUserProfile({
                userId: 'user-2',
                email: 'taken@example.com',
                actor: directoryActor,
                request,
            }),
        ).rejects.toBeInstanceOf(UserEmailTakenError)
        expect(emitEvent).not.toHaveBeenCalled()
    })
})

describe('setUserActive', () => {
    afterEach(() => vi.clearAllMocks())

    it('deactivates the user, ends their sessions and emits user.activeChanged', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(existing as never)
        vi.mocked(userRepository.updateUnlessLastAdmin).mockResolvedValue({
            ...existing,
            isActive: false,
        } as never)

        await setUserActive({ userId: 'user-2', isActive: false, actor: directoryActor, request })

        expect(userRepository.updateUnlessLastAdmin).toHaveBeenCalledWith('user-2', {
            isActive: false,
        })
        expect(invalidateUserSessions).toHaveBeenCalledWith('user-2')
        expect(revokeAllDesktopDevices).toHaveBeenCalledWith('user-2')
        expect(emitEvent).toHaveBeenCalledWith('user.activeChanged', {
            actor: directoryActor,
            occurredAt: expect.any(Date),
            ...request,
            userId: 'user-2',
            email: 'member@example.com',
            isActive: false,
        })
    })

    it('reactivates without touching sessions', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue({
            ...existing,
            isActive: false,
        } as never)
        vi.mocked(userRepository.update).mockResolvedValue({ ...existing } as never)

        await setUserActive({ userId: 'user-2', isActive: true, actor: directoryActor, request })

        expect(invalidateUserSessions).not.toHaveBeenCalled()
        expect(revokeAllDesktopDevices).not.toHaveBeenCalled()
        expect(emitEvent).toHaveBeenCalledWith(
            'user.activeChanged',
            expect.objectContaining({ isActive: true }),
        )
    })

    it('does nothing when the user already has that state, so a resent request is safe', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(existing as never)

        await setUserActive({ userId: 'user-2', isActive: true, actor: directoryActor, request })

        expect(userRepository.update).not.toHaveBeenCalled()
        expect(invalidateUserSessions).not.toHaveBeenCalled()
        expect(emitEvent).not.toHaveBeenCalled()
    })

    it('throws UserNotFoundError for an unknown user', async () => {
        vi.mocked(userRepository.findById).mockResolvedValue(undefined as never)

        await expect(
            setUserActive({ userId: 'nope', isActive: false, actor: directoryActor, request }),
        ).rejects.toBeInstanceOf(UserNotFoundError)
    })
})
